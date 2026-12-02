"""Analysis engine: evaluates every indicator and model of every subcomponent.

:class:`Evaluator` is pure Python (no Qt) so it can also be used for offline batch
processing or unit tests. :class:`EngineWorker` wraps it in a QThread with a timer for
live operation.
"""
from __future__ import annotations

import collections
import time
import traceback
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal, Slot

from . import registry
from .config import IndicatorConfig, ModelConfig, ProjectState, SubcomponentConfig
from .datahub import DataHub
from .status import Severity, evaluate_threshold


@dataclass
class IndicatorResult:
    id: str
    label: str
    value: Optional[float]
    unit: str
    severity: Severity
    message: str = ""
    state: Optional[dict] = None


@dataclass
class ModelResult:
    id: str
    label: str
    kind: str
    value: Optional[float]
    unit: str
    severity: Severity
    output: object = None            # hums.models.base.ModelOutput
    message: str = ""
    fresh: bool = False              # True when predict() ran this cycle


@dataclass
class SubResult:
    id: str
    name: str
    severity: Severity
    t: float
    indicators: List[IndicatorResult] = field(default_factory=list)
    models: List[ModelResult] = field(default_factory=list)


class _ModelRuntime:
    def __init__(self, cfg: ModelConfig):
        self.cfg = cfg
        self.instance = None
        self.error: Optional[str] = None
        self.last_run = -1e18
        self.last: Optional[ModelResult] = None
        cls = registry.MODELS.get(cfg.type_id)
        if cls is None:
            self.error = f"Model type '{cfg.type_id}' not found (plug-in missing?)"
            return
        try:
            self.instance = cls(**cfg.params)
        except Exception as exc:
            self.error = f"init failed: {exc}"


class Evaluator:
    HISTORY = 5000   # feature samples kept per indicator for models

    def __init__(self, hub: DataHub):
        self.hub = hub
        self.project: Optional[ProjectState] = None
        self._ind: Dict[str, object] = {}       # indicator id -> instance
        self._ind_sig: Dict[str, tuple] = {}
        self._mdl: Dict[str, _ModelRuntime] = {}
        self._mdl_sig: Dict[str, tuple] = {}
        self._hist: Dict[str, Dict[str, collections.deque]] = {}  # sub id -> label -> deque[(t,v)]
        self._last_t: Optional[float] = None

    # ------------------------------------------------------------------ configuration
    def set_project(self, project: ProjectState) -> None:
        self.project = project
        keep_i, keep_m = set(), set()
        for s in project.subcomponents:
            self._hist.setdefault(s.id, {})
            for ic in s.indicators:
                sig = (ic.type_id, repr(sorted((k, v) for k, v in ic.params.items() if k != "__state__")))
                keep_i.add(ic.id)
                if self._ind_sig.get(ic.id) != sig:
                    cls = registry.INDICATORS.get(ic.type_id)
                    inst = None
                    if cls is not None:
                        try:
                            inst = cls(**ic.params)
                            if "__state__" in ic.params:
                                inst.set_state(ic.params["__state__"])
                        except Exception:
                            inst = None
                    self._ind[ic.id] = inst
                    self._ind_sig[ic.id] = sig
            for mc in s.models:
                sig = (mc.type_id, repr(sorted(mc.params.items())))
                keep_m.add(mc.id)
                if self._mdl_sig.get(mc.id) != sig:
                    old = self._mdl.pop(mc.id, None)
                    if old and old.instance:
                        try:
                            old.instance.unload()
                        except Exception:
                            pass
                    self._mdl[mc.id] = _ModelRuntime(mc)
                    self._mdl_sig[mc.id] = sig
                else:
                    self._mdl[mc.id].cfg = mc
        for k in list(self._ind):
            if k not in keep_i:
                self._ind.pop(k)
                self._ind_sig.pop(k, None)
        for k in list(self._mdl):
            if k not in keep_m:
                rt = self._mdl.pop(k)
                self._mdl_sig.pop(k, None)
                if rt.instance:
                    try:
                        rt.instance.unload()
                    except Exception:
                        pass

    def reset_history(self) -> None:
        for h in self._hist.values():
            h.clear()
        self._last_t = None
        for rt in self._mdl.values():
            rt.last_run = -1e18
            rt.last = None

    def shutdown(self) -> None:
        for rt in self._mdl.values():
            if rt.instance:
                try:
                    rt.instance.unload()
                except Exception:
                    pass

    # ------------------------------------------------------------------ evaluation
    def evaluate(self, t_now: Optional[float] = None) -> Dict[str, SubResult]:
        if self.project is None:
            return {}
        t_now = self.hub.latest_time() if t_now is None else t_now
        if t_now <= 0:
            return {}
        dt = 0.0 if self._last_t is None else max(t_now - self._last_t, 0.0)
        self._last_t = t_now
        out = {}
        for s in self.project.subcomponents:
            out[s.id] = self._eval_sub(s, t_now, dt)
        return out

    def _rpm(self, s: SubcomponentConfig) -> Optional[float]:
        if s.speed_channel and self.hub.has(s.speed_channel):
            w = self.hub.window(s.speed_channel, 1.0)
            w = w[np.isfinite(w)]
            if len(w):
                return float(np.mean(w))
        return s.nominal_rpm or None

    def _eval_sub(self, s: SubcomponentConfig, t, dt) -> SubResult:
        rpm = self._rpm(s)
        units = {c.name: c.units for c in self.project.channels}
        res = SubResult(s.id, s.name, Severity.UNKNOWN, t)
        hist = self._hist.setdefault(s.id, {})
        for ic in s.indicators:
            if not ic.enabled:
                continue
            r = self._eval_indicator(ic, t, dt, rpm, units, s)
            res.indicators.append(r)
            dq = hist.setdefault(ic.label, collections.deque(maxlen=self.HISTORY))
            dq.append((t, r.value if r.value is not None else np.nan))
        for mc in s.models:
            if not mc.enabled:
                continue
            res.models.append(self._eval_model(s, mc, t, rpm, hist))
        sev = [r.severity for r in res.indicators] + [m.severity for m in res.models]
        res.severity = Severity.worst([x for x in sev if x != Severity.UNKNOWN]) if any(
            x != Severity.UNKNOWN for x in sev) else Severity.UNKNOWN
        return res

    def _eval_indicator(self, ic: IndicatorConfig, t, dt, rpm, units, sub=None) -> IndicatorResult:
        inst = self._ind.get(ic.id)
        if inst is None:
            return IndicatorResult(ic.id, ic.label, None, "", Severity.FAULT,
                                   f"Indicator type '{ic.type_id}' unavailable")
        unit = ""
        try:
            unit = inst.result_unit(units, ic.channels)
        except Exception:
            pass
        if not ic.channels or len(ic.channels) < inst.min_channels:
            return IndicatorResult(ic.id, ic.label, None, unit, Severity.UNKNOWN,
                                   f"needs ≥{inst.min_channels} channel(s)")
        data, fs = {}, {}
        for c in ic.channels:
            if not self.hub.has(c):
                return IndicatorResult(ic.id, ic.label, None, unit, Severity.UNKNOWN, f"no data for {c}")
            w = self.hub.window(c, ic.window_s)
            if len(w) < max(4, 0.5 * ic.window_s * self.hub.fs(c)):
                return IndicatorResult(ic.id, ic.label, None, unit, Severity.UNKNOWN, "buffering…")
            data[c], fs[c] = w, self.hub.fs(c)
        from hums.indicators.base import IndicatorContext
        ctx = IndicatorContext(data=data, fs=fs, units=units, channels=list(ic.channels), t=t,
                               dt=dt, rpm=rpm, extra={"sub": sub})
        try:
            v = inst.compute(ctx)
            v = None if v is None else float(v)
        except Exception as exc:
            return IndicatorResult(ic.id, ic.label, None, unit, Severity.FAULT,
                                   f"{type(exc).__name__}: {exc}")
        sev = evaluate_threshold(v, ic.warn, ic.alarm, ic.direction)
        st = inst.get_state() or None
        return IndicatorResult(ic.id, ic.label, v, unit, sev, state=st)

    def _eval_model(self, s, mc: ModelConfig, t, rpm, hist) -> ModelResult:
        rt = self._mdl.get(mc.id)
        cls = registry.MODELS.get(mc.type_id)
        kind = getattr(cls, "kind", "regressor")
        if rt is None or rt.instance is None:
            return ModelResult(mc.id, mc.label, kind, None, "", Severity.FAULT,
                               message=(rt.error if rt else "not initialised"))
        if t - rt.last_run < mc.update_s and rt.last is not None:
            last = rt.last
            last.fresh = False
            return last
        rt.last_run = t
        from hums.models.base import ModelInputs
        try:
            if not rt.instance.loaded:
                rt.instance.load()
                rt.instance.loaded = True
            raw, fs = {}, {}
            for c in mc.channels:
                if self.hub.has(c):
                    raw[c] = self.hub.window(c, mc.window_s)
                    fs[c] = self.hub.fs(c)
            feats, ftimes = {}, np.empty(0)
            for lab in mc.features:
                dq = hist.get(lab)
                if dq:
                    arr = np.array(list(dq)[-mc.history_len:])
                    feats[lab] = arr[:, 1]
                    if len(arr) > len(ftimes):
                        ftimes = arr[:, 0]
                else:
                    feats[lab] = np.empty(0)
            out = rt.instance.predict(ModelInputs(raw, fs, feats, ftimes, t, rpm))
        except Exception as exc:
            rt.error = traceback.format_exc(limit=2)
            r = ModelResult(mc.id, mc.label, kind, None, "", Severity.FAULT,
                            message=f"{type(exc).__name__}: {exc}", fresh=True)
            rt.last = r
            return r
        if out.severity is not None:
            sev = out.severity
        elif out.value is not None:
            sev = evaluate_threshold(out.value, mc.warn, mc.alarm, mc.direction)
        else:
            sev = Severity.UNKNOWN
        r = ModelResult(mc.id, mc.label, kind, out.value, out.unit or getattr(cls, "unit", ""),
                        sev, output=out, message=out.message, fresh=True)
        rt.last = r
        return r


# =============================================================================== Qt worker
class EngineWorker(QObject):
    results = Signal(object)          # Dict[str, SubResult]
    timing = Signal(float)            # ms per evaluation

    def __init__(self, hub: DataHub):
        super().__init__()
        self.evaluator = Evaluator(hub)
        self._timer: Optional[QTimer] = None
        self._interval = 500
        self._paused_t = None

    @Slot()
    def start(self):
        self._timer = QTimer()
        self._timer.timeout.connect(self._tick)
        self._timer.start(self._interval)

    @Slot(object)
    def set_project(self, project):
        self.evaluator.set_project(project)
        self._interval = int(max(project.eval_interval_s, 0.05) * 1000)
        if self._timer:
            self._timer.setInterval(self._interval)

    @Slot(object)
    def rebuild(self, project):
        """Re-instantiate every indicator/model (after plug-in reload or project load)."""
        self.evaluator._ind_sig.clear()
        self.evaluator._mdl_sig.clear()
        self.set_project(project)

    @Slot()
    def reset(self):
        self.evaluator.reset_history()
        self._paused_t = None

    @Slot()
    def stop(self):
        if self._timer:
            self._timer.stop()
            self._timer.deleteLater()
            self._timer = None
        self.evaluator.shutdown()

    def _tick(self):
        t = self.evaluator.hub.latest_time()
        if t <= 0 or t == self._paused_t:     # no new data (stopped / paused playback)
            return
        self._paused_t = t
        t0 = time.perf_counter()
        try:
            r = self.evaluator.evaluate(t)
        except Exception:
            traceback.print_exc()
            return
        self.timing.emit((time.perf_counter() - t0) * 1000)
        if r:
            self.results.emit(r)


def batch_process(project: ProjectState, log, step_s: float, progress=None, cancelled=None):
    """Run every indicator/model over a whole log file (offline). Returns a list of
    result dicts in time order. ``progress(fraction)`` and ``cancelled() -> bool`` are
    optional callbacks."""
    hub = DataHub()
    buf = max([ic.window_s for s in project.subcomponents for ic in s.indicators] +
              [mc.window_s for s in project.subcomponents for mc in s.models] + [2.0]) + 1.0
    hub.configure([(g["id"], g["name"], g["fs"], g["channels"], buf) for g in log.groups.values()])
    ev = Evaluator(hub)
    ev.set_project(project)
    for gid, g in log.groups.items():
        hub.set_t0(gid, g["t0"], 0)
    nxt = {gid: 0 for gid in log.groups}
    out = []
    # start as soon as there is ~1 s of data; long-window indicators report 'buffering' until full
    t = log.t_start + min(max(step_s, 1.0), log.duration)
    while t <= log.t_end + 1e-9:
        for gid in log.groups:
            i1 = log.index_at(gid, t)
            i0 = max(nxt[gid], i1 - int(buf * log.groups[gid]["fs"]))
            if i0 != nxt[gid]:
                hub.set_t0(gid, log.groups[gid]["t0"], i0)
            if i1 > i0:
                hub.push(gid, log.read(gid, i0, i1))
            nxt[gid] = i1
        out.append(ev.evaluate(t))
        if progress:
            progress((t - log.t_start) / max(log.duration, 1e-9))
        if cancelled and cancelled():
            break
        t += step_s
    ev.shutdown()
    return out
