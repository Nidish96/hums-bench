"""Core tests (no GUI): run with `pytest -q`."""
import time
from pathlib import Path

import numpy as np
import pytest

from hums.core import registry
from hums.core.config import IndicatorConfig, ProjectState, SubcomponentConfig
from hums.core.datahub import DataHub, RingBuffer
from hums.core.defaults import demo_project
from hums.core.engine import Evaluator, batch_process
from hums.core.status import Severity, evaluate_threshold
from hums.indicators.base import IndicatorContext

registry.load_builtins()
ROOT = Path(__file__).resolve().parents[1]


def ctx(x, fs, rpm=None, channels=("a",)):
    data = {c: np.asarray(x) for c in channels}
    return IndicatorContext(data=data, fs={c: fs for c in channels}, units={c: "g" for c in channels},
                            channels=list(channels), t=1.0, dt=1.0, rpm=rpm)


def test_project_roundtrip(tmp_path):
    p = demo_project()
    f = tmp_path / "p.hums.json"
    p.save(f)
    q = ProjectState.load(f)
    assert q.to_json() == p.to_json()


def test_loader_tolerates_unknown_and_missing_keys():
    p = ProjectState.from_dict({"name": "x", "future_key": 1, "subcomponents": [{"name": "S", "bogus": 2}]})
    assert p.name == "x" and p.subcomponents[0].name == "S" and p.subcomponents[0].plot.time_span_s > 0


def test_rename_channel_propagates():
    p = demo_project()
    p.rename_channel("EGT_1", "EGT_A")
    assert all("EGT_1" not in i.channels for s in p.subcomponents for i in s.indicators)


def test_ringbuffer_wraps():
    rb = RingBuffer(16)
    rb.extend(np.arange(10))
    rb.extend(np.arange(10, 20))
    assert np.array_equal(rb.last(5), np.arange(15, 20))
    assert len(rb) == 16


def test_thresholds():
    assert evaluate_threshold(5, 3, 6, "high") == Severity.WARNING
    assert evaluate_threshold(7, 3, 6, "high") == Severity.ALARM
    assert evaluate_threshold(1, 3, 2, "low") == Severity.ALARM
    assert evaluate_threshold(float("nan"), 3, 6, "high") == Severity.UNKNOWN


def test_rms_and_crest_of_sine():
    fs = 10000
    t = np.arange(fs) / fs
    x = 2 * np.sin(2 * np.pi * 50 * t)
    assert registry.INDICATORS["rms"]().compute(ctx(x, fs)) == pytest.approx(2 / np.sqrt(2), rel=1e-3)
    assert registry.INDICATORS["crest_factor"]().compute(ctx(x, fs)) == pytest.approx(np.sqrt(2), rel=1e-2)


def test_order_amplitude():
    fs, rpm = 10240, 6000
    t = np.arange(fs) / fs
    x = 0.7 * np.sin(2 * np.pi * rpm / 60 * t) + 0.2 * np.sin(2 * np.pi * 2 * rpm / 60 * t)
    a1 = registry.INDICATORS["order_amplitude"](order=1).compute(ctx(x, fs, rpm))
    a2 = registry.INDICATORS["order_amplitude"](order=2).compute(ctx(x, fs, rpm))
    assert a1 == pytest.approx(0.7, rel=0.05) and a2 == pytest.approx(0.2, rel=0.08)


def test_velocity_rms_iso():
    fs, f = 10240, 100.0
    t = np.arange(2 * fs) / fs
    v_peak = 0.005                                      # 5 mm/s peak
    a = v_peak * 2 * np.pi * f * np.cos(2 * np.pi * f * t) / 9.80665   # in g
    v = registry.INDICATORS["velocity_rms"]().compute(ctx(a, fs))
    assert v == pytest.approx(5 / np.sqrt(2), rel=0.03)


def test_bearing_defect_detects_impacts():
    fs, rpm = 10240, 9000
    t = np.arange(fs) / fs
    rng = np.random.default_rng(0)
    healthy = 0.05 * rng.standard_normal(fs)
    ind = registry.INDICATORS["bearing_defect"]()
    bpfo = ind.defect_order() * rpm / 60
    tt = (t * bpfo) % 1.0 / bpfo
    faulty = healthy + 2 * np.exp(-tt / 5e-4) * np.sin(2 * np.pi * 3000 * tt)
    assert ind.compute(ctx(faulty, fs, rpm)) > 10 * ind.compute(ctx(healthy, fs, rpm))


def test_temperature_spread_and_expression():
    c = ctx(None, 10, channels=("t1", "t2", "t3"))
    c.data = {"t1": np.full(10, 500.0), "t2": np.full(10, 520.0), "t3": np.full(10, 505.0)}
    assert registry.INDICATORS["temperature_spread"]().compute(c) == pytest.approx(20)
    e = registry.INDICATORS["expression"](expr="np.mean(x1) - np.mean(x0)")
    assert e.compute(c) == pytest.approx(20)


def test_usage_counters_accumulate():
    oh = registry.INDICATORS["operating_hours"](threshold=1000)
    c = ctx(np.full(100, 9000.0), 100)
    c.dt = 3600.0
    oh.compute(c)
    assert oh.compute(c) == pytest.approx(2.0)
    cc = registry.INDICATORS["cycle_count"](low=500, high=5000)
    sig = np.concatenate([np.zeros(50), np.full(50, 9000), np.zeros(50), np.full(50, 9000)])
    c2 = ctx(sig, 100)
    c2.dt = 2.0
    assert cc.compute(c2) == 2


def _hub_with_demo(seconds=3.0):
    from hums.core.acquisition import SimulatedBackend
    p = demo_project()
    hub = DataHub()
    hub.configure([(g.id, g.name, g.sample_rate, [c.name for c in p.channels_in_group(g.id)], g.buffer_s)
                   for g in p.hardware.groups])
    be = SimulatedBackend(p, hub)
    be.start()
    time.sleep(seconds)
    be.stop()
    return p, hub


def test_evaluator_on_simulator_healthy():
    p, hub = _hub_with_demo()
    ev = Evaluator(hub)
    ev.set_project(p)
    res = ev.evaluate()
    comp = next(r for r in res.values() if r.name == "Compressor")
    vals = {i.label: i for i in comp.indicators}
    assert vals["Pressure ratio"].value == pytest.approx(12.4, rel=0.03)
    assert all(i.severity in (Severity.NORMAL, Severity.UNKNOWN) for r in res.values() for i in r.indicators)


def test_model_error_is_contained():
    p, hub = _hub_with_demo(1.5)
    p.subcomponents[0].models[0].type_id = "does_not_exist"
    ev = Evaluator(hub)
    ev.set_project(p)
    r = ev.evaluate()[p.subcomponents[0].id]
    assert r.models[0].severity == Severity.FAULT


def test_logger_and_batch(tmp_path):
    from hums.core.acquisition import SimulatedBackend
    from hums.core.logger import DataLogger, LogFile
    p = demo_project()
    p.logging.directory = str(tmp_path)
    hub = DataHub()
    hub.configure([(g.id, g.name, g.sample_rate, [c.name for c in p.channels_in_group(g.id)], g.buffer_s)
                   for g in p.hardware.groups])
    lg = DataLogger(p, hub)
    path = lg.start()
    be = SimulatedBackend(p, hub)
    be.start()
    time.sleep(3.0)
    be.stop()
    lg.stop()
    log = LogFile(path)
    assert log.duration == pytest.approx(3.0, abs=0.6)
    assert set(log.channels()) == {c.name for c in p.channels}
    assert log.project().name == p.name
    out = batch_process(p, log, step_s=0.5)
    assert len(out) >= 4
    log.close()


def test_example_plugins_register():
    errs = registry.load_plugins([str(ROOT / "plugins")])
    assert not errs, errs
    assert "example_lstm_rul" in registry.MODELS and "example_onnx_classifier" in registry.MODELS
