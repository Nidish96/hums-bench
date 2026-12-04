"""Test summary report: statistics over a time window and an HTML document.

``summarize`` turns the trend history (indicator and model values recorded during the
test), the event log and the project configuration into plain data; ``build_html``
renders it. Plot images are produced by the GUI layer and passed in as PNG bytes, so this
module has no Qt dependency and can be unit-tested.
"""
from __future__ import annotations

import base64
import html
import math
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

from .config import ProjectState
from .machinery import bearing_orders, gear_info
from .status import Severity, evaluate_threshold

SEV_COLORS = {Severity.UNKNOWN: "#8a96a6", Severity.NORMAL: "#1e9e57", Severity.WARNING: "#d98a0b",
              Severity.ALARM: "#e03131", Severity.FAULT: "#7c4dff"}


@dataclass
class SeriesStats:
    key: str
    label: str
    unit: str
    kind: str                          # indicator | model
    type_name: str
    channels: List[str]
    warn: Optional[float]
    alarm: Optional[float]
    direction: str
    n: int = 0
    first: float = float("nan")
    last: float = float("nan")
    vmin: float = float("nan")
    vmax: float = float("nan")
    mean: float = float("nan")
    frac_warn: float = 0.0             # fraction of test time in WARNING
    frac_alarm: float = 0.0
    worst: Severity = Severity.UNKNOWN
    final: Severity = Severity.UNKNOWN
    first_exceed_t: Optional[float] = None
    peak_t: Optional[float] = None
    usage: bool = False
    final_label: Optional[str] = None  # classifier label at the end of the test
    message: str = ""
    show_on_overview: bool = True


@dataclass
class SubSummary:
    id: str
    name: str
    kind: str
    worst: Severity
    final: Severity
    series: List[SeriesStats] = field(default_factory=list)


@dataclass
class ReportData:
    title: str
    project: ProjectState
    t0: float
    t1: float
    meta: Dict[str, str]
    subs: List[SubSummary]
    events: List[dict]
    worst: Severity
    final: Severity
    n_alarm_events: int
    n_warn_events: int

    @property
    def duration(self) -> float:
        return max(self.t1 - self.t0, 0.0)


def _stats(t: np.ndarray, v: np.ndarray, st: SeriesStats) -> SeriesStats:
    m = np.isfinite(v) & np.isfinite(t)
    t, v = t[m], v[m]
    st.n = len(v)
    if not len(v):
        return st
    st.first, st.last = float(v[0]), float(v[-1])
    st.vmin, st.vmax, st.mean = float(v.min()), float(v.max()), float(v.mean())
    sev = np.array([int(evaluate_threshold(float(x), st.warn, st.alarm, st.direction)) for x in v])
    dt = np.diff(t)
    if len(dt):
        dt = np.append(dt, np.median(dt))
    else:
        dt = np.ones(1)
    dt = np.clip(dt, 0, 10 * (np.median(dt) or 1))       # ignore gaps (stopped / seek)
    total = dt.sum() or 1.0
    st.frac_warn = float(dt[sev == Severity.WARNING].sum() / total)
    st.frac_alarm = float(dt[sev == Severity.ALARM].sum() / total)
    st.worst = Severity(int(sev.max()))
    st.final = Severity(int(sev[-1]))
    bad = np.nonzero(sev >= Severity.WARNING)[0]
    st.first_exceed_t = float(t[bad[0]]) if len(bad) else None
    i_peak = int(np.argmax(v) if st.direction != "low" else np.argmin(v))
    st.peak_t = float(t[i_peak])
    return st


def summarize(project: ProjectState, trends, events: List[dict], t0: float, t1: float,
              meta: Optional[Dict[str, str]] = None, last_results: Optional[dict] = None,
              title: str = "") -> ReportData:
    from . import registry
    subs = []
    for s in project.subcomponents:
        series = []
        for ic in s.indicators:
            if not ic.enabled:
                continue
            cls = registry.INDICATORS.get(ic.type_id)
            t, v = trends.get(s.id, ic.id)
            sel = (t >= t0) & (t <= t1) if len(t) else np.zeros(0, bool)
            st = SeriesStats(ic.id, ic.label, "", "indicator", cls.name if cls else ic.type_id, list(ic.channels),
                             ic.warn, ic.alarm, ic.direction, usage=(getattr(cls, "category", "") == "Usage"),
                             show_on_overview=ic.show_on_overview)
            series.append(_stats(t[sel], v[sel], st))
        for mc in s.models:
            if not mc.enabled:
                continue
            cls = registry.MODELS.get(mc.type_id)
            t, v = trends.get(s.id, "model:" + mc.id)
            sel = (t >= t0) & (t <= t1) if len(t) else np.zeros(0, bool)
            st = SeriesStats("model:" + mc.id, mc.label, getattr(cls, "unit", "") if cls else "", "model",
                             cls.name if cls else mc.type_id, list(mc.channels) + list(mc.features),
                             mc.warn, mc.alarm, mc.direction, show_on_overview=mc.show_on_overview)
            series.append(_stats(t[sel], v[sel], st))
        # units and final model labels from the last live results
        lr = (last_results or {}).get(s.id)
        if lr is not None:
            units = {x.id: x.unit for x in lr.indicators}
            for x in lr.models:
                units["model:" + x.id] = x.unit
            for st in series:
                st.unit = units.get(st.key, st.unit) or st.unit
            for x in lr.models:
                st = next((q for q in series if q.key == "model:" + x.id), None)
                if st is not None:
                    out = x.output
                    st.final_label = getattr(out, "label", None) if out is not None else None
                    st.message = x.message or ""
                    if x.severity != Severity.UNKNOWN and st.n == 0:
                        st.final = st.worst = x.severity
        sevs = [q.worst for q in series if q.worst != Severity.UNKNOWN]
        fin = [q.final for q in series if q.final != Severity.UNKNOWN]
        subs.append(SubSummary(s.id, s.name, s.kind, Severity.worst(sevs) if sevs else Severity.UNKNOWN,
                               Severity.worst(fin) if fin else Severity.UNKNOWN, series))
    evs = [e for e in events if t0 <= e.get("t", 0) <= t1]
    worst = Severity.worst([x.worst for x in subs if x.worst != Severity.UNKNOWN]) if subs else Severity.UNKNOWN
    final = Severity.worst([x.final for x in subs if x.final != Severity.UNKNOWN]) if subs else Severity.UNKNOWN
    return ReportData(title or f"{project.name} – test report", project, t0, t1, dict(meta or {}), subs, evs,
                      worst, final,
                      sum(1 for e in evs if e.get("severity") == Severity.ALARM),
                      sum(1 for e in evs if e.get("severity") == Severity.WARNING))


# =============================================================================== HTML
def _f(v, digits=4):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "–"
    a = abs(v)
    if a >= 1e4:
        return f"{v:,.0f}"
    if a >= 100:
        return f"{v:.1f}"
    if a >= 10:
        return f"{v:.1f}"
    if a >= 1:
        return f"{v:.2f}"
    if a == 0:
        return "0"
    if a >= 1e-4:
        return f"{v:.3g}"         # e.g. 0.00354 – plain digits (scientific notation wraps in PDF tables)
    return f"{v:.1e}"


def _ts(t, date=True):
    if t is None:
        return "–"
    return time.strftime("%Y-%m-%d %H:%M:%S" if date else "%H:%M:%S", time.localtime(t))


def _dur(s):
    s = int(round(s))
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{h} h {m:02d} min {sec:02d} s" if h else (f"{m} min {sec:02d} s" if m else f"{sec} s")


def _chip(sev: Severity, text: str = "") -> str:
    c = SEV_COLORS[sev]
    return (f"<span style='color:{c}; font-weight:bold; font-size:8pt; white-space:nowrap;'>"
            f"{html.escape((text or sev.label).upper())}</span>")


def _img(src: str, width: int) -> str:
    return f"<img src='{src}' width='{width}'>"


def build_html(d: ReportData, images: Optional[Dict[str, bytes]] = None, embed: bool = True,
               include: Optional[Dict[str, bool]] = None, logo_src: Optional[str] = None) -> str:
    """images: key -> PNG bytes ("asset", "sub:<id>", "trend:<sub id>:<key>").
    embed=True → data: URLs (stand-alone .html); embed=False → "img:<key>" resource names
    (for QTextDocument / PDF, where the caller registers the resources)."""
    images = images or {}
    inc = {"trends": True, "events": True, "config": True, "pictures": True, "all_indicators": True}
    inc.update(include or {})
    e = html.escape

    def src(key):
        if key not in images:
            return None
        return f"data:image/png;base64,{base64.b64encode(images[key]).decode()}" if embed else f"img:{key}"

    p = d.project
    H = []
    H.append("""<html><head><meta charset='utf-8'><style>
body { font-family: 'Inter', 'Segoe UI', Arial, sans-serif; color: #18212c; font-size: 10pt; }
h1 { font-size: 20pt; margin: 0; } h2 { font-size: 14pt; color: #1f7a55; border-bottom: 1px solid #d6dce4; margin-top: 18px; }
h3 { font-size: 12pt; margin-bottom: 4px; }
table.t { border-collapse: collapse; width: 100%; } table.t th { background: #eef1f5; color: #5b6779; text-align: left; padding: 4px; font-size: 9pt; }
table.t td { padding: 3px 4px; border-bottom: 1px solid #e7ebf1; font-size: 9pt; }
.muted { color: #5b6779; } .num { text-align: right; }
</style></head><body>""")
    # ---------------- title block
    H.append("<table width='100%'><tr><td>")
    H.append(f"<h1>{e(d.title)}</h1><div class='muted'>{e(p.description or '')}</div>")
    H.append("</td><td align='right' valign='top'>")
    if logo_src:
        H.append(f"<img src='{logo_src}' height='64' width='64'>")
    else:
        H.append("<span style='color:#8c1d18; font-weight:bold; font-size:12pt'>IIT MADRAS</span>")
    H.append("</td></tr></table>")
    meta_rows = [("Asset", p.name), ("Test start", _ts(d.t0)), ("Test end", _ts(d.t1)),
                 ("Duration", _dur(d.duration))] + [(k, v) for k, v in d.meta.items() if v and not k.startswith("_")]
    H.append("<table class='t' style='margin-top:8px'>")
    for i in range(0, len(meta_rows), 2):
        H.append("<tr>" + "".join(f"<td class='muted' width='15%'>{e(k)}</td><td width='35%'><b>{e(str(v))}</b></td>"
                                  for k, v in meta_rows[i:i + 2]) + "</tr>")
    H.append("</table>")

    # ---------------- executive summary
    H.append("<h2>1. Summary</h2>")
    H.append(f"<p>Overall condition at end of test: {_chip(d.final)} &nbsp;&nbsp; Worst during test: {_chip(d.worst)}"
             f" &nbsp;&nbsp; Alarm events: <b>{d.n_alarm_events}</b> &nbsp; Warning events: <b>{d.n_warn_events}</b></p>")
    H.append("<table class='t'><tr><th width='17%'>Subcomponent</th><th width='13%'>End of test</th>"
             "<th width='13%'>Worst</th><th width='57%'>Findings</th></tr>")
    for s in d.subs:
        bad = sorted([q for q in s.series if q.worst >= Severity.WARNING and q.worst != Severity.FAULT],
                     key=lambda q: (-int(q.worst), -(q.frac_alarm + q.frac_warn)))
        if bad:
            find = "; ".join(f"{e(q.label)} reached {q.worst.label.lower()} (peak {_f(q.vmax if q.direction != 'low' else q.vmin)} "
                             f"{e(q.unit)} at {_ts(q.peak_t, False)}, {100 * (q.frac_warn + q.frac_alarm):.0f}% of time above warning)"
                             for q in bad[:3])
        elif s.worst == Severity.NORMAL:
            find = "All monitored indicators within limits."
        else:
            find = "No data recorded in this window."
        H.append(f"<tr><td><b>{e(s.name)}</b></td><td>{_chip(s.final)}</td><td>{_chip(s.worst)}</td><td>{find}</td></tr>")
    H.append("</table>")
    if inc["pictures"] and src("asset"):
        H.append(f"<p align='center'>{_img(src('asset'), 600)}</p>")

    # ---------------- usage
    usage = [(s, q) for s in d.subs for q in s.series if q.usage and q.n]
    if usage:
        H.append("<h2>2. Usage during the test</h2><table class='t'><tr><th>Subcomponent</th><th>Counter</th>"
                 "<th class='num'>At start</th><th class='num'>At end</th><th class='num'>During test</th></tr>")
        for s, q in usage:
            H.append(f"<tr><td>{e(s.name)}</td><td>{e(q.label)}</td><td class='num'>{_f(q.first)} {e(q.unit)}</td>"
                     f"<td class='num'>{_f(q.last)} {e(q.unit)}</td><td class='num'><b>{_f(q.last - q.first)} {e(q.unit)}</b></td></tr>")
        H.append("</table>")

    # ---------------- per subcomponent
    sec = 3 if usage else 2
    H.append(f"<h2>{sec}. Subcomponent details</h2>")
    for s in d.subs:
        H.append(f"<h3>{e(s.name)} &nbsp; {_chip(s.final)}</h3>")
        sub_cfg = p.subcomponent(s.id)
        if inc["pictures"] and src(f"sub:{s.id}"):
            H.append(f"<p>{_img(src(f'sub:{s.id}'), 480)}</p>")
        rows = [q for q in s.series if q.kind == "indicator" and not q.usage and (inc["all_indicators"] or q.show_on_overview)]
        if rows:
            H.append("<table class='t'><tr><th width='33%'>Indicator</th><th class='num' width='20%'>Range</th>"
                     "<th class='num' width='13%'>End</th><th class='num' width='13%'>Warn / alarm</th>"
                     "<th class='num' width='9%'>Time over warn</th><th width='12%'>Worst</th></tr>")
            for q in rows:
                if q.warn is None and q.alarm is None and q.direction != "none":
                    th = "baseline"
                elif q.direction == "none":
                    th = "–"
                else:
                    th = f"{_f(q.warn)} / {_f(q.alarm)}"
                tw = f"{100 * (q.frac_warn + q.frac_alarm):.0f}%" if q.n else "–"
                chans = ", ".join(q.channels[:3]) + (" …" if len(q.channels) > 3 else "")
                unit = f" [{e(q.unit)}]" if q.unit else ""
                low = " · lower is worse" if q.direction == "low" else ""
                rng = f"{_f(q.vmin)} – {_f(q.vmax)}" if q.n else "–"
                H.append(f"<tr><td><b>{e(q.label)}</b>{unit}<br><span class='muted' style='font-size:7.5pt'>"
                         f"{e(chans)} · {e(q.type_name)}{low}</span></td>"
                         f"<td class='num'>{rng}</td><td class='num'><b>{_f(q.last)}</b></td>"
                         f"<td class='num'>{th}</td><td class='num'>{tw}</td>"
                         f"<td>{_chip(q.worst) if q.n else '<span class=muted>no data</span>'}</td></tr>")
            H.append("</table>")
        models = [q for q in s.series if q.kind == "model"]
        if models:
            H.append("<p><b>Models</b></p><table class='t'><tr><th width='16%'>Model</th><th width='22%'>Type</th>"
                     "<th class='num' width='9%'>Min</th><th class='num' width='9%'>Max</th><th width='14%'>End of test</th>"
                     "<th width='13%'>Status</th><th width='17%'>Note</th></tr>")
            for q in models:
                end = e(q.final_label) if q.final_label else f"{_f(q.last)} {e(q.unit)}"
                H.append(f"<tr><td><b>{e(q.label)}</b></td><td>{e(q.type_name)}</td><td class='num'>{_f(q.vmin)}</td>"
                         f"<td class='num'>{_f(q.vmax)}</td><td><b>{end}</b></td><td>{_chip(q.final)}</td>"
                         f"<td class='muted'>{e(q.message)}</td></tr>")
            H.append("</table>")
        if inc["trends"]:
            imgs = [k for k in images if k.startswith(f"trend:{s.id}:")]
            if imgs:
                H.append("<table width='100%'>")
                for i in range(0, len(imgs), 2):
                    H.append("<tr>" + "".join(f"<td width='50%'>{_img(src(k), 290)}</td>" for k in imgs[i:i + 2]) + "</tr>")
                H.append("</table>")
        if sub_cfg and (sub_cfg.bearings or sub_cfg.gears):
            ref = p.reference_rpm(sub_cfg, 3000.0)
            bits = []
            for b in sub_cfg.bearings:
                o = bearing_orders(b)
                bits.append(f"{e(b.name)} ({e(b.designation or 'custom')}): BPFO {o.get('BPFO', 0):.3f}×, "
                            f"BPFI {o.get('BPFI', 0):.3f}×, BSF {o.get('BSF', 0):.3f}×, FTF {o.get('FTF', 0):.3f}× (shaft ratio {b.shaft_ratio:g})")
            for g in sub_cfg.gears:
                gi = gear_info(g, ref / 60.0)
                bits.append(f"{e(g.name)}: {g.z_in}/{g.z_out} teeth, GMF {gi['GMF']:.1f} Hz at {ref:.0f} rpm")
            H.append("<p class='muted'><i>Kinematics:</i> " + " · ".join(bits) + "</p>")

    # ---------------- events
    if inc["events"]:
        sec += 1
        H.append(f"<h2>{sec}. Events</h2>")
        if d.events:
            H.append("<table class='t'><tr><th>Time</th><th>Subcomponent</th><th>Source</th><th>State</th>"
                     "<th class='num'>Value</th><th>Message</th></tr>")
            for ev in sorted(d.events, key=lambda x: x["t"]):
                sev = ev["severity"]
                state = "cleared → normal" if sev == Severity.NORMAL else sev.label
                H.append(f"<tr><td>{_ts(ev['t'])}</td><td>{e(ev.get('sub', ''))}</td><td>{e(ev.get('source', ''))}</td>"
                         f"<td style='color:{SEV_COLORS[sev]}'><b>{e(state)}</b></td>"
                         f"<td class='num'>{_f(ev.get('value'))} {e(ev.get('unit', '') or '')}</td>"
                         f"<td class='muted'>{e(ev.get('message', '') or '')}</td></tr>")
            H.append("</table>")
        else:
            H.append("<p class='muted'>No warning or alarm events during the test.</p>")

    # ---------------- notes / conclusions
    if d.meta.get("_notes") or d.meta.get("_conclusions"):
        sec += 1
        H.append(f"<h2>{sec}. Notes and conclusions</h2>")
        if d.meta.get("_notes"):
            H.append("<p><b>Test notes</b><br>" + e(d.meta["_notes"]).replace("\n", "<br>") + "</p>")
        if d.meta.get("_conclusions"):
            H.append("<p><b>Conclusions / recommendations</b><br>" + e(d.meta["_conclusions"]).replace("\n", "<br>") + "</p>")

    # ---------------- configuration appendix
    if inc["config"]:
        sec += 1
        H.append(f"<h2 style='page-break-before: always'>{sec}. Appendix – measurement configuration</h2>")
        backend = {"simulated": "Simulator", "nidaqmx": "NI-DAQmx"}.get(p.hardware.backend, p.hardware.backend)
        H.append(f"<p>Acquisition backend: <b>{e(backend)}</b></p><table class='t'><tr><th>Task group</th>"
                 "<th class='num'>Sample rate</th><th>Channels</th></tr>")
        for g in p.hardware.groups:
            H.append(f"<tr><td>{e(g.name)}</td><td class='num'>{g.sample_rate:g} S/s</td>"
                     f"<td>{e(', '.join(c.name for c in p.channels_in_group(g.id)))}</td></tr>")
        H.append("</table><p></p><table class='t'><tr><th>Channel</th><th>Physical</th><th>Type</th><th>Units</th>"
                 "<th>Sensitivity / scaling</th><th>Description</th></tr>")
        for c in p.channels:
            if not c.enabled:
                continue
            sens = f"{c.sensitivity:g} mV/unit" if c.kind in ("accelerometer", "iepe") else ""
            if c.scale != 1 or c.offset != 0:
                sens += f" ×{c.scale:g} {c.offset:+g}"
            H.append(f"<tr><td>{e(c.name)}</td><td>{e(c.physical_channel)}</td><td>{e(c.kind)}</td><td>{e(c.units)}</td>"
                     f"<td>{e(sens)}</td><td class='muted'>{e(c.description)}</td></tr>")
        H.append("</table>")
    H.append(f"<p class='muted' style='margin-top:20px'>Generated by HUMS Bench on {_ts(time.time())}.</p>")
    H.append("</body></html>")
    return "".join(H)
