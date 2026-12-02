"""Rule-based suggestions: sensor presets for quick channel creation and a recommended
indicator set for a subcomponent, derived from its type, its sensors and its bearings
and gears. Used by the setup wizard and by the *Suggest indicators* button.

Default thresholds are generic starting points (noted in each reason). Where no general
limit exists the indicator is created without thresholds; run the machine in a known-good
state and use *Baseline thresholds* in the subcomponent tab to derive them.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from .config import ChannelConfig, IndicatorConfig, ProjectState, SubcomponentConfig
from .machinery import gear_info

# ----------------------------------------------------------------------------- sensor presets
SENSOR_PRESETS = {
    "Accelerometer 100 mV/g (IEPE)": dict(
        kind="accelerometer", sensor_class="vibration", units="g", sensitivity=100.0, min_val=-50, max_val=50,
        excitation_current=0.004, speed="fast", sim=dict(profile="vibration", level=0.3, noise=0.03)),
    "Accelerometer 10 mV/g (IEPE, high-g)": dict(
        kind="accelerometer", sensor_class="vibration", units="g", sensitivity=10.0, min_val=-500, max_val=500,
        excitation_current=0.004, speed="fast", sim=dict(profile="vibration", level=0.3, noise=0.05)),
    "Dynamic pressure, IEPE (100 mV/psi)": dict(
        kind="iepe", sensor_class="pressure", units="psi", sensitivity=100.0, min_val=-5, max_val=5,
        excitation_current=0.004, speed="fast",
        sim=dict(profile="dynamic_pressure", level=0.1, noise=0.03)),
    "Pressure transmitter 4–20 mA (0–10 bar)": dict(
        kind="current", sensor_class="pressure", units="bar", min_val=0.004, max_val=0.02,
        scale=625.0, offset=-2.5, speed="medium", sim=dict(profile="pressure", level=5.0, noise=0.01)),
    "Thermocouple type K": dict(
        kind="thermocouple", sensor_class="temperature", units="°C", tc_type="K", min_val=0, max_val=1000,
        speed="slow", sim=dict(profile="temperature", level=80.0, noise=0.3)),
    "RTD Pt100 (3-wire)": dict(
        kind="rtd", sensor_class="temperature", units="°C", rtd_type="PT_3851", rtd_wires=3,
        excitation_current=0.001, min_val=0, max_val=200, speed="slow",
        sim=dict(profile="temperature", level=60.0, noise=0.2)),
    "Speed / tacho (0–10 V → rpm)": dict(
        kind="voltage", sensor_class="speed", units="rpm", min_val=0, max_val=10, scale=1500.0,
        speed="medium", sim=dict(profile="speed", noise=2.0)),
    "Voltage ±10 V (generic)": dict(
        kind="voltage", sensor_class="other", units="V", min_val=-10, max_val=10, speed="medium",
        sim=dict(profile="other", level=0.0, noise=0.01)),
}


def apply_preset(ch: ChannelConfig, preset: str) -> ChannelConfig:
    p = dict(SENSOR_PRESETS[preset])
    p.pop("speed", None)
    for k, v in p.items():
        setattr(ch, k, dict(v) if isinstance(v, dict) else v)
    return ch


def preferred_group(project: ProjectState, preset: str) -> str:
    """Fastest group for dynamic sensors, slowest for thermal, middle for process."""
    import math
    groups = project.hardware.groups
    if not groups:
        return ""
    target = {"fast": 25600.0, "medium": 200.0, "slow": 10.0}[SENSOR_PRESETS[preset]["speed"]]
    # closest sample rate on a log scale; ties → the faster group (never under-sample)
    return min(groups, key=lambda g: (abs(math.log10(max(g.sample_rate, 1e-3) / target)), -g.sample_rate)).id


def next_physical(existing: List[str], discovered: List[str], prefix: str = "cDAQ1Mod1/ai") -> str:
    """Next unused physical channel: the first unused discovered channel starting with
    ``prefix``'s device (if devices were discovered), otherwise ``prefix`` + lowest free index."""
    dev = prefix.split("/")[0]
    for d in [d for d in discovered if d.startswith(dev)] + list(discovered):
        if d not in existing:
            return d
    i = 0
    while f"{prefix}{i}" in existing:
        i += 1
    return f"{prefix}{i}"


def module_prefix(project: ProjectState, group_id: str) -> str:
    """Default physical-channel prefix for a task group: one cDAQ module per group,
    or the module already used by that group's channels."""
    used = [c.physical_channel for c in project.channels if c.group_id == group_id and "/" in c.physical_channel]
    if used:
        m = re.match(r"(.*?/[a-z]+)\d+$", used[-1])
        if m:
            return m.group(1)
    ids = [g.id for g in project.hardware.groups]
    k = ids.index(group_id) + 1 if group_id in ids else 1
    return f"cDAQ1Mod{k}/ai"


# ----------------------------------------------------------------------------- indicators
Suggestion = Tuple[IndicatorConfig, str]   # (config, why)


def _short(name: str) -> str:
    return name.replace("_ACC", "").replace("_", " ")


def suggest_indicators(project: ProjectState, sub: SubcomponentConfig,
                       skip_usage: Optional[bool] = None) -> List[Suggestion]:
    """skip_usage: True/False to force; None = skip if another subcomponent already counts usage."""
    out: List[Suggestion] = []
    labels = {i.label for i in sub.indicators}

    def add(cfg: IndicatorConfig, why: str):
        base, k = cfg.label, 2
        while cfg.label in labels:
            cfg.label = f"{base} ({k})"
            k += 1
        labels.add(cfg.label)
        out.append((cfg, why))

    chans = [project.channel(c) for c in sub.channels if project.channel(c)]

    def fs_of(c: ChannelConfig) -> float:
        g = project.group(c.group_id)
        return g.sample_rate if g else 0.0

    has_speed = bool(sub.speed_channel or sub.nominal_rpm)
    rpm = project.reference_rpm(sub)          # 0 if unknown (real hardware, no nominal speed set)
    rpm_u = rpm or 3000.0                       # usage-counter thresholds need some reference
    vib = [c for c in chans if c.sensor_class == "vibration"]
    prs = [c for c in chans if c.sensor_class == "pressure"]
    tmp = [c for c in chans if c.sensor_class == "temperature"]
    spd = [c for c in chans if c.sensor_class == "speed"]
    dyn_p = [c for c in prs if fs_of(c) >= 1000]
    stat_p = [c for c in prs if fs_of(c) < 1000]

    # ---- vibration: overall levels on every accelerometer
    for n, c in enumerate(vib):
        s = _short(c.name)
        add(IndicatorConfig(type_id="velocity_rms", label=f"{s} velocity", channels=[c.name], warn=4.5, alarm=7.1),
            "Overall vibration severity. Thresholds = ISO 20816-3 zone B/C and C/D boundaries for "
            "medium machines on flexible supports – adjust to your machine class.")
        add(IndicatorConfig(type_id="kurtosis", label=f"{s} kurtosis", channels=[c.name],
                            params={"f_lo": 0.2 * fs_of(c), "f_hi": 0.44 * fs_of(c)}, warn=4.0, alarm=6.0,
                            show_on_overview=False),
            "Impulsiveness in the high-frequency band; ≈3 for a healthy machine, >4 suggests impacts.")
        if has_speed and n == 0:
            add(IndicatorConfig(type_id="order_amplitude", label=f"{s} 1X", channels=[c.name], params={"order": 1.0},
                                show_on_overview=False),
                "1× shaft speed – unbalance. No universal limit: set from baseline.")
            add(IndicatorConfig(type_id="order_amplitude", label=f"{s} 2X", channels=[c.name], params={"order": 2.0},
                                show_on_overview=False),
                "2× shaft speed – misalignment / looseness. Set from baseline.")

    acc = vib[0] if vib else None
    # ---- bearings
    if acc is not None:
        if sub.bearings:
            add(IndicatorConfig(type_id="envelope_rms", label=f"{_short(acc.name)} envelope", channels=[acc.name],
                                show_on_overview=False),
                "Overall bearing condition (acceleration enveloping). Set thresholds from baseline.")
        for b in sub.bearings:
            near = next((c for c in vib if b.location and b.location.lower() in c.name.lower()), acc)
            for defect in ("BPFO", "BPFI"):
                add(IndicatorConfig(type_id="bearing_defect", label=f"{b.name} {defect}", channels=[near.name],
                                    params={"bearing": b.name, "defect": defect},
                                    show_on_overview=defect == "BPFO"),
                    f"Envelope amplitude at the {defect} of {b.name} "
                    f"({'outer race' if defect == 'BPFO' else 'inner race' if defect == 'BPFI' else 'rolling element'}). "
                    "Set thresholds from baseline (typically ×3 warning, ×6 alarm).")
    # ---- gears
    if acc is not None:
        for g in sub.gears:
            gi = gear_info(g, rpm / 60.0) if rpm else None
            ok = gi is None or gi["GMF"] < fs_of(acc) / 2
            note = "" if ok else f" ⚠ GMF {gi['GMF']:.0f} Hz is above Nyquist – raise the sample rate."
            add(IndicatorConfig(type_id="gear_mesh_amplitude", label=f"{g.name} GMF", channels=[acc.name],
                                params={"gear": g.name, "harmonic": 1}),
                "Gear-mesh amplitude: wear, misalignment, load. Set from baseline." + note)
            add(IndicatorConfig(type_id="gear_ser", label=f"{g.name} SER (pinion)", channels=[acc.name],
                                params={"gear": g.name, "shaft": "input", "n_sidebands": 3}, warn=1.0, alarm=2.0),
                "Sideband energy ratio around GMF at input-shaft spacing: local pinion tooth damage. "
                "Healthy meshes are usually well below 1." + note)
            add(IndicatorConfig(type_id="gear_ser", label=f"{g.name} SER (wheel)", channels=[acc.name],
                                params={"gear": g.name, "shaft": "output", "n_sidebands": 3}, warn=1.0, alarm=2.0,
                                show_on_overview=False),
                "Same, at output-shaft spacing: damage on the driven wheel." + note)
            add(IndicatorConfig(type_id="gear_residual_kurtosis", label=f"{g.name} residual kurtosis",
                                channels=[acc.name], params={"gear": g.name}, warn=4.0, alarm=6.0),
                "Kurtosis after removing mesh and shaft components: localised tooth defects (≈3 healthy)." + note)
            add(IndicatorConfig(type_id="gear_fm0", label=f"{g.name} FM0", channels=[acc.name],
                                params={"gear": g.name}, show_on_overview=False),
                "Peak-to-peak vs. mesh harmonics: heavy wear / broken tooth. Set from baseline." + note)

    # ---- pressure
    for c in dyn_p:
        add(IndicatorConfig(type_id="combustion_dynamics" if sub.kind in ("combustor", "turbine", "generic") else "band_energy",
                            label=f"{_short(c.name)} dynamics", channels=[c.name],
                            params={"lo": 50.0, "hi": 500.0} if sub.kind != "pump" else {"lo": 50.0, "hi": 2000.0}),
            "Pressure pulsation amplitude in the acoustic band (combustion instability / pump pulsation). "
            "Set from baseline or OEM limit.")
    if sub.kind == "compressor" and len(stat_p) >= 2:
        add(IndicatorConfig(type_id="pressure_ratio", label="Pressure ratio", channels=[stat_p[0].name, stat_p[1].name],
                            direction="low", window_s=2.0),
            "Outlet / inlet pressure: drops with fouling or blade damage at constant speed. Set low limits from "
            "the design point (first channel = inlet).")
    for c in stat_p:
        add(IndicatorConfig(type_id="statistic", label=f"{_short(c.name)} mean", channels=[c.name], window_s=2.0,
                            direction="low" if "LUBE" in c.name.upper() or "OIL" in c.name.upper() else "high",
                            show_on_overview=len(stat_p) <= 2),
            "Static pressure level – set limits from the OEM operating envelope.")
        if sub.kind == "compressor":
            add(IndicatorConfig(type_id="pressure_fluctuation", label=f"{_short(c.name)} fluctuation",
                                channels=[c.name], window_s=4.0, warn=2.0, alarm=5.0, show_on_overview=False),
                "Low-frequency pressure oscillation (% of mean): rotating stall / surge precursor.")
    # ---- temperature
    if len(tmp) >= 3 and sub.kind in ("combustor", "turbine"):
        add(IndicatorConfig(type_id="temperature_spread", label="Temperature spread", channels=[c.name for c in tmp],
                            window_s=5.0, warn=30.0, alarm=50.0),
            "Spread across thermocouples (EGT pattern): blocked nozzle, liner crack. Typical OEM limits 30–50 °C.")
        add(IndicatorConfig(type_id="temperature_deviation", label="Temperature max deviation",
                            channels=[c.name for c in tmp], window_s=5.0, warn=18.0, alarm=30.0, show_on_overview=False),
            "Largest single-channel deviation from the average: isolates one burner/can.")
    for c in tmp[:4]:
        add(IndicatorConfig(type_id="statistic", label=f"{_short(c.name)} temp", channels=[c.name], window_s=5.0,
                            show_on_overview=len(tmp) <= 2),
            "Temperature level – set limits from OEM data (e.g. bearing metal ≤ 95/105 °C).")
        add(IndicatorConfig(type_id="rate_of_change", label=f"{_short(c.name)} rate", channels=[c.name],
                            window_s=30.0, warn=5.0, alarm=10.0, show_on_overview=False),
            "Fast temperature rise (°C/min) – lubrication or cooling failure.")
    # ---- usage
    already = skip_usage if skip_usage is not None else any(
        i.type_id == "operating_hours" for s2 in project.subcomponents if s2.id != sub.id for i in s2.indicators)
    for c in ([] if already else spd[:1]):
        add(IndicatorConfig(type_id="operating_hours", label="Operating hours", channels=[c.name],
                            params={"threshold": max(0.1 * rpm_u, 100.0)}, direction="none"),
            "Usage: running hours (speed above 10 % of nominal" + ("" if rpm else "; nominal unknown – 3000 rpm assumed, "
            "edit the threshold") + "). Persisted in the project.")
        add(IndicatorConfig(type_id="cycle_count", label="Start cycles", channels=[c.name],
                            params={"low": 0.05 * rpm_u, "high": 0.5 * rpm_u}, direction="none"),
            "Usage: start/stop cycles (low-cycle-fatigue counting).")
    return out
