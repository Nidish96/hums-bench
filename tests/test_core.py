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


# ----------------------------------------------------------------------------- bearings & gears
def test_bearing_orders_cwru_6205():
    from hums.core.config import BearingConfig
    from hums.core.machinery import bearing_orders
    o = bearing_orders(BearingConfig(n_balls=9, ball_d=7.94, pitch_d=39.04))
    # published CWRU drive-end multiples: BPFO 3.5848, BPFI 5.4152, BSF 2.357, FTF 0.39828
    assert o["BPFO"] == pytest.approx(3.5848, abs=2e-3)
    assert o["BPFI"] == pytest.approx(5.4152, abs=2e-3)
    assert o["BSF"] == pytest.approx(2.357, abs=5e-3)
    assert o["FTF"] == pytest.approx(0.3983, abs=1e-3)
    o2 = bearing_orders(BearingConfig(n_balls=9, ball_d=7.94, pitch_d=39.04, bpfo=3.6))
    assert o2["BPFO"] == 3.6                                      # catalogue override wins


def test_gear_info_and_hunting_tooth():
    from hums.core.config import GearStageConfig
    from hums.core.machinery import gear_info
    gi = gear_info(GearStageConfig(z_in=23, z_out=67), 25.0)
    assert gi["GMF"] == pytest.approx(575.0)
    assert gi["f_out"] == pytest.approx(25 * 23 / 67)
    assert gi["f_HT"] == pytest.approx(575.0 / (23 * 67))
    assert gear_info(GearStageConfig(z_in=20, z_out=60), 25.0)["assembly_phases"] == 20


def test_characteristic_frequencies_two_stage():
    from hums.core.config import GearStageConfig, SubcomponentConfig
    from hums.core.machinery import characteristic_frequencies
    s = SubcomponentConfig(gears=[GearStageConfig(name="S1", z_in=20, z_out=50),
                                  GearStageConfig(name="S2", z_in=15, z_out=45, shaft_ratio=20 / 50)])
    cf = {(c.component, c.label): c.hz for c in characteristic_frequencies(s, 1500)}
    assert cf[("Gear S1", "GMF")] == pytest.approx(500.0)
    assert cf[("Gear S2", "GMF")] == pytest.approx(15 * 25 * 0.4)


def _gear_ctx(x, fs, rpm, sub):
    c = ctx(x, fs, rpm)
    c.extra = {"sub": sub}
    return c


def test_gear_indicators_detect_tooth_crack():
    from hums.core.config import GearStageConfig, SubcomponentConfig
    fs, rpm, z = 10240, 1500, 23
    sub = SubcomponentConfig(gears=[GearStageConfig(name="S1", z_in=z, z_out=67)])
    t = np.arange(2 * fs) / fs
    f1 = rpm / 60
    rng = np.random.default_rng(3)
    mesh = np.sin(2 * np.pi * z * f1 * t) + 0.4 * np.sin(4 * np.pi * z * f1 * t)
    healthy = 0.4 * mesh + 0.03 * rng.standard_normal(len(t))
    rev = (f1 * t) % 1.0
    pulse = np.exp(-(np.minimum(rev, 1 - rev) / 0.05) ** 2)
    cracked = 0.4 * (1 + 2.5 * pulse) * mesh + 0.03 * rng.standard_normal(len(t))
    ser = registry.INDICATORS["gear_ser"](gear="S1")
    rk = registry.INDICATORS["gear_residual_kurtosis"](gear="S1")
    gm = registry.INDICATORS["gear_mesh_amplitude"](gear="S1")
    assert gm.compute(_gear_ctx(healthy, fs, rpm, sub)) == pytest.approx(0.4, rel=0.1)
    s_h = ser.compute(_gear_ctx(healthy, fs, rpm, sub))
    s_c = ser.compute(_gear_ctx(cracked, fs, rpm, sub))
    assert s_h < 0.2 and s_c > 0.5 and s_c > 5 * s_h
    assert rk.compute(_gear_ctx(cracked, fs, rpm, sub)) > rk.compute(_gear_ctx(healthy, fs, rpm, sub))
    assert rk.compute(_gear_ctx(healthy, fs, rpm, sub)) == pytest.approx(3.0, abs=0.5)


def test_bearing_indicator_uses_kinematics_ratio():
    from hums.core.config import BearingConfig, SubcomponentConfig
    fs, rpm = 10240, 1500
    ratio = 23 / 67
    b = BearingConfig(name="Out", n_balls=8, ball_d=6.75, pitch_d=28.5, shaft_ratio=ratio)
    sub = SubcomponentConfig(bearings=[b])
    from hums.core.machinery import bearing_orders
    f0 = bearing_orders(b)["BPFO"] * rpm / 60 * ratio
    t = np.arange(2 * fs) / fs
    tt = (t * f0) % 1.0 / f0
    rng = np.random.default_rng(1)
    x = 0.03 * rng.standard_normal(len(t)) + np.exp(-tt / 5e-4) * np.sin(2 * np.pi * 3000 * tt)
    ind = registry.INDICATORS["bearing_defect"](bearing="Out", defect="BPFO")
    wrong = registry.INDICATORS["bearing_defect"](bearing="Out", defect="BPFI")
    c = _gear_ctx(x, fs, rpm, sub)
    assert ind.compute(c) > 5 * wrong.compute(c)


def test_recommendations_and_templates():
    from hums.core.defaults import TEMPLATES
    from hums.core.recommend import suggest_indicators
    for name, fn in TEMPLATES.items():
        if fn is None:
            continue
        p = fn()
        for s in p.subcomponents:
            labels = [i.label for i in s.indicators]
            assert len(labels) == len(set(labels)), (name, s.name)
            for i in s.indicators:
                assert i.type_id in registry.INDICATORS
                assert all(p.channel(c) for c in i.channels), (s.name, i.label)
    rig = TEMPLATES["Gearbox test rig (demo)"]()
    gbx = next(s for s in rig.subcomponents if s.kind == "gearbox")
    types = {i.type_id for i in gbx.indicators}
    assert {"gear_ser", "gear_residual_kurtosis", "bearing_defect"} <= types
    # usage counters only once per project
    assert sum(i.type_id == "operating_hours" for s in rig.subcomponents for i in s.indicators) == 1


def test_next_physical_channel():
    from hums.core.recommend import next_physical
    assert next_physical([], []) == "cDAQ1Mod1/ai0"
    assert next_physical(["cDAQ1Mod1/ai0", "cDAQ1Mod1/ai1"], []) == "cDAQ1Mod1/ai2"
    assert next_physical([], [], "cDAQ1Mod3/ai") == "cDAQ1Mod3/ai0"
    assert next_physical(["Dev1/ai0"], ["Dev1/ai0", "Dev1/ai1"], "Dev1/ai") == "Dev1/ai1"


# ----------------------------------------------------------------------------- report
def test_report_summary_statistics_and_html():
    from hums.core.report import build_html, summarize
    from hums.core.trends import TrendStore
    p = demo_project()
    sub = p.subcomponents[0]
    ic = sub.indicators[0]                    # Brg1 velocity, warn 5.5 / alarm 9.0
    tr = TrendStore()
    t0 = 1.7e9
    for k in range(100):                      # 50 s normal (3), 30 s warning (6), 20 s alarm (10)
        v = 3.0 if k < 50 else (6.0 if k < 80 else 10.0)
        tr.add(sub.id, ic.id, t0 + k, v)
    oh = next(i for s in p.subcomponents for i in s.indicators if i.type_id == "operating_hours")
    lube = next(s for s in p.subcomponents if any(i.id == oh.id for i in s.indicators))
    for k in range(100):
        tr.add(lube.id, oh.id, t0 + k, 10.0 + k / 3600)
    events = [dict(t=t0 + 50, sub_id=sub.id, sub=sub.name, source=ic.label, severity=Severity.WARNING, value=6.0,
                   unit="mm/s", message=""),
              dict(t=t0 + 80, sub_id=sub.id, sub=sub.name, source=ic.label, severity=Severity.ALARM, value=10.0,
                   unit="mm/s", message=""),
              dict(t=t0 - 100, sub_id=sub.id, sub=sub.name, source=ic.label, severity=Severity.ALARM, value=1,
                   unit="", message="outside window")]
    d = summarize(p, tr, events, t0, t0 + 99, meta={"Test ID": "T-1", "_notes": "note"})
    st = next(q for q in d.subs[0].series if q.key == ic.id)
    assert st.vmax == 10 and st.vmin == 3 and st.last == 10
    assert st.frac_warn == pytest.approx(0.30, abs=0.02) and st.frac_alarm == pytest.approx(0.20, abs=0.02)
    assert st.worst == Severity.ALARM and st.first_exceed_t == t0 + 50
    assert d.n_alarm_events == 1 and d.n_warn_events == 1            # event outside the window excluded
    assert d.worst == Severity.ALARM
    usage = next(q for s in d.subs for q in s.series if q.key == oh.id)
    assert usage.usage and usage.last - usage.first == pytest.approx(99 / 3600)
    html_doc = build_html(d, images={"trend:x:y": b"\x89PNG"}, embed=True)
    assert "T-1" in html_doc and "Brg1 velocity" in html_doc and "Usage during the test" in html_doc
    assert "note" in html_doc and "outside window" not in html_doc


# ----------------------------------------------------------------------------- acquisition settings
def test_reference_rpm_ignores_simulator_speed_on_real_hardware():
    p = demo_project()
    s = SubcomponentConfig(name="X")
    p.hardware.backend = "simulated"
    p.hardware.sim_rpm = 1234
    assert p.reference_rpm(s) == 1234
    p.hardware.backend = "nidaqmx"
    assert p.reference_rpm(s) == 0 and p.reference_rpm(s, 3000) == 3000
    s.nominal_rpm = 1500
    assert p.reference_rpm(s) == 1500


def test_preferred_group_by_rate():
    from hums.core.config import HardwareConfig, TaskGroupConfig
    from hums.core.recommend import preferred_group
    p = ProjectState(hardware=HardwareConfig(groups=[TaskGroupConfig(name=n, sample_rate=r) for n, r in
                                                     (("dyn", 25600), ("proc", 100), ("th", 10))]))
    pick = lambda preset: p.group(preferred_group(p, preset)).name
    assert pick("Accelerometer 100 mV/g (IEPE)") == "dyn"
    assert pick("Pressure transmitter 4–20 mA (0–10 bar)") == "proc"
    assert pick("Thermocouple type K") == "th"


def test_group_rate_correction_in_hub():
    hub = DataHub()
    hub.configure([("g", "G", 10000.0, ["a"], 5.0)])
    hub.set_group_fs("g", 10240.0)
    assert hub.fs("a") == 10240.0


def test_suggestions_without_speed_on_real_hardware():
    from hums.core.recommend import suggest_indicators
    p = demo_project()
    p.hardware.backend = "nidaqmx"
    lube = next(s for s in p.subcomponents if s.kind == "lube")
    lube.indicators = []
    for s in p.subcomponents:
        s.indicators = [i for i in s.indicators if i.type_id != "operating_hours"]
    sugg = {c.type_id: c for c, _ in suggest_indicators(p, lube)}
    assert sugg["operating_hours"].params["threshold"] == 300.0      # 10 % of the 3000 rpm fallback


# ------------------------------------------------------------------ test-data import
def _test_signals(fs=10240.0, sec=3.0, f1=50.0):
    t = np.arange(int(fs * sec)) / fs
    acc = 0.5 * np.sin(2 * np.pi * f1 * t) + 0.01 * np.random.default_rng(0).standard_normal(len(t))
    tach = 5.0 * ((t * f1) % 1.0 < 0.1)                  # once-per-rev pulse train
    mic = 2.0 * np.sin(2 * np.pi * 220 * t)
    return t, acc, tach, mic


def test_import_csv_roles_rate_and_tacho(tmp_path):
    from hums.core import testdata as tdm
    t, acc, tach, mic = _test_signals()
    f = tmp_path / "run.csv"
    np.savetxt(f, np.column_stack([t, acc, tach, mic]), delimiter=",",
               header="Time [s],Acc DE [g],Tacho,Mic1 [Pa]", comments="")
    td = tdm.load_test_data(f)
    assert [c.role for c in td.channels] == ["accelerometer", "tacho_pulse", "microphone"]
    assert [c.units for c in td.channels] == ["g", "V", "Pa"]
    assert td.channels[0].fs == pytest.approx(10240.0) and not td.fs_guessed
    assert np.median(td.rpm()) == pytest.approx(3000.0, rel=0.01)
    fr, a = tdm.spectrum(td.channels[0].values(), 10240.0, 8192)
    assert fr[np.argmax(a)] == pytest.approx(50.0, abs=1.5)
    assert a.max() == pytest.approx(0.5, rel=0.05)       # window-corrected peak amplitude


def test_import_csv_without_time_uses_preamble_rate(tmp_path):
    from hums.core import testdata as tdm
    _, acc, _, mic = _test_signals()
    f = tmp_path / "b.txt"
    np.savetxt(f, np.column_stack([acc, mic]), delimiter=";", header="Sample rate: 10.24k\nacc1;mic", comments="")
    td = tdm.load_test_data(f)
    assert [c.fs for c in td.channels] == [10240.0, 10240.0] and not td.fs_guessed
    assert [c.role for c in td.channels] == ["accelerometer", "microphone"]


def test_import_mat_tdms_npz_and_hums_log_roundtrip(tmp_path):
    import scipy.io as sio
    from hums.core import testdata as tdm
    _, acc, tach, _ = _test_signals()
    sio.savemat(tmp_path / "c.mat", {"X097_DE_time": acc[:, None], "X097RPM": 1796})   # CWRU layout
    td = tdm.load_test_data(tmp_path / "c.mat")
    assert td.fs_guessed and {c.role for c in td.channels} == {"accelerometer", "tacho_rpm"}
    sio.savemat(tmp_path / "d.mat", {"vib": acc, "fs": 10240.0})
    assert tdm.load_test_data(tmp_path / "d.mat").channels[0].fs == 10240.0
    np.savez(tmp_path / "e.npz", acc=acc, fs=10240.0)
    assert tdm.load_test_data(tmp_path / "e.npz").channels[0].role == "accelerometer"
    nptdms = pytest.importorskip("nptdms")
    with nptdms.TdmsWriter(str(tmp_path / "f.tdms")) as w:
        w.write_segment([nptdms.ChannelObject("G", "Accel X", acc, properties={"wf_increment": 1 / 10240.0,
                                                                                  "unit_string": "g"}),
                         nptdms.ChannelObject("G", "Keyphasor", tach, properties={"wf_increment": 1 / 10240.0}),
                         nptdms.ChannelObject("S", "Temp1", np.full(30, 80.0), properties={"wf_increment": 0.1})])
    td = tdm.load_test_data(tmp_path / "f.tdms")
    assert [(c.role, c.fs) for c in td.channels] == [("accelerometer", 10240.0), ("tacho_pulse", 10240.0),
                                                     ("temperature", 10.0)]
    log = tdm.ImportedLog(td)
    assert len(log.groups) == 2 and log.duration == pytest.approx(3.0)
    # pulse tacho is replayed as rpm
    g = next(g for g in log.groups.values() if "Keyphasor" in g["channels"])
    assert np.median(log.read(g["id"], 0, g["n"])[g["channels"].index("Keyphasor")]) == pytest.approx(3000, rel=0.01)
    tdm.save_hums_log(td, tmp_path / "f.h5")
    back = tdm.load_test_data(tmp_path / "f.h5")
    assert [c.name for c in back.channels] == ["Accel X", "Keyphasor", "Temp1"]
    assert back.channels[1].units == "rpm"


def test_imported_data_replays_through_project_and_batch(tmp_path):
    """Simulator capture → CSV → import → auto-map → batch analysis, like a recorded log."""
    from hums.core import testdata as tdm
    p, hub = _hub_with_demo(3.0)
    td = tdm.capture_hub(hub, p)
    assert {c.role for c in td.channels} >= {"accelerometer", "tacho_rpm", "microphone", "temperature"}
    files = tdm.save_csv(td, tmp_path / "cap.csv")
    fast = next(f for f in files if "10240" in f.name)
    td2 = tdm.load_test_data(fast)
    for c in td2.channels:                 # forget the names: map by sensor type only
        c.name = "col_" + c.name
    n = tdm.auto_map(td2, p)
    assert n == len(td2.channels)
    td2.const_rpm = 9000.0
    speed = sorted({s.speed_channel for s in p.subcomponents if s.speed_channel})
    log = tdm.ImportedLog(td2, speed)
    assert set(speed) <= set(log.channels())
    out = batch_process(p, log, step_s=0.5)
    gb = next(s for s in p.subcomponents if s.name == "Gearbox")
    vals = [i for i in out[-1][gb.id].indicators]
    assert all(i.severity != Severity.FAULT for i in vals), [(i.label, i.message) for i in vals]
