"""Factory for the demo project: a single-shaft industrial gas turbine
(compressor → combustor → turbine, plus lube system / usage counters).

Everything here can be rebuilt from the GUI; this is just a sensible starting point
that exercises every feature with the simulator.
"""
from __future__ import annotations

from .config import (BearingConfig, ChannelConfig, GearStageConfig, HardwareConfig, IndicatorConfig,
                     ModelConfig, PlotConfig, ProjectState, SubcomponentConfig, TaskGroupConfig)


def _ch(name, grp, phys, kind, cls, units, sim, **kw):
    return ChannelConfig(name=name, group_id=grp.id, physical_channel=phys, kind=kind,
                         sensor_class=cls, units=units, sim=sim, **kw)


def demo_project() -> ProjectState:
    dyn = TaskGroupConfig(name="Dynamic (NI 9234)", sample_rate=10240.0, read_block_s=0.1, buffer_s=20.0)
    proc = TaskGroupConfig(name="Process (NI 9203/9215)", sample_rate=100.0, read_block_s=0.1, buffer_s=120.0)
    th = TaskGroupConfig(name="Thermal (NI 9213)", sample_rate=10.0, read_block_s=0.2, buffer_s=300.0)
    accel = dict(min_val=-50, max_val=50, sensitivity=100.0)
    tc = dict(min_val=0, max_val=1000, tc_type="K")
    ma = dict(min_val=0.004, max_val=0.02)

    chans = [
        _ch("CMP_BRG1_ACC_X", dyn, "cDAQ1Mod1/ai0", "accelerometer", "vibration", "g",
            dict(profile="vibration", level=0.5, noise=0.04, fault="imbalance"), **accel),
        _ch("CMP_BRG1_ACC_Y", dyn, "cDAQ1Mod1/ai1", "accelerometer", "vibration", "g",
            dict(profile="vibration", level=0.45, noise=0.04, fault="imbalance", phase=1.57), **accel),
        _ch("TRB_BRG2_ACC_X", dyn, "cDAQ1Mod1/ai2", "accelerometer", "vibration", "g",
            dict(profile="vibration", level=0.4, noise=0.04, fault="bearing", resonance=3000), **accel),
        _ch("TRB_BRG2_ACC_Y", dyn, "cDAQ1Mod1/ai3", "accelerometer", "vibration", "g",
            dict(profile="vibration", level=0.38, noise=0.04, fault="bearing", phase=1.2, resonance=3200), **accel),
        _ch("GBX_ACC", dyn, "cDAQ1Mod2/ai1", "accelerometer", "vibration", "g",
            dict(profile="vibration", level=0.15, noise=0.04, z_in=29, mesh_level=0.6, faults=["gear"],
                 resonance=3500), **accel),
        _ch("CMB_DYN_P", dyn, "cDAQ1Mod2/ai0", "iepe", "pressure", "psi",
            dict(profile="dynamic_pressure", level=0.1, noise=0.03, fault="combustion", tone_hz=220),
            min_val=-5, max_val=5, sensitivity=100.0, scale=10.0),
        _ch("CMP_P_IN", proc, "cDAQ1Mod3/ai0", "current", "pressure", "bar",
            dict(profile="pressure", level=1.01, noise=0.002), scale=125.0, offset=0.5, **ma),
        _ch("CMP_P_OUT", proc, "cDAQ1Mod3/ai1", "current", "pressure", "bar",
            dict(profile="pressure", level=12.5, noise=0.03, fault="surge"), scale=1250.0, offset=-5.0, **ma),
        _ch("LUBE_P", proc, "cDAQ1Mod3/ai2", "current", "pressure", "bar",
            dict(profile="pressure", level=2.6, noise=0.01), scale=625.0, offset=-2.5, **ma),
        _ch("SHAFT_SPEED", proc, "cDAQ1Mod4/ai0", "voltage", "speed", "rpm",
            dict(profile="speed", noise=3.0), min_val=0, max_val=10, scale=1500.0),
        _ch("CMP_T_IN", th, "cDAQ1Mod5/ai0", "thermocouple", "temperature", "°C",
            dict(profile="temperature", level=25, noise=0.2), **tc),
        _ch("CMP_T_OUT", th, "cDAQ1Mod5/ai1", "thermocouple", "temperature", "°C",
            dict(profile="temperature", level=380, noise=0.5, fault="degradation", fault_span=40), **tc),
    ]
    egts = []
    for i, lv in enumerate([555, 562, 558, 565, 560, 557], start=1):
        sim = dict(profile="temperature", level=lv, noise=0.8, phase=i * 0.9)
        if i == 3:
            sim.update(fault="overtemp", fault_span=80)
        chans.append(_ch(f"EGT_{i}", th, f"cDAQ1Mod5/ai{i + 1}", "thermocouple", "temperature", "°C", sim, **tc))
        egts.append(f"EGT_{i}")
    chans += [
        _ch("TRB_BRG2_T", th, "cDAQ1Mod6/ai0", "rtd", "temperature", "°C",
            dict(profile="temperature", level=84, noise=0.2, fault="bearing", fault_span=25),
            min_val=0, max_val=200),
        _ch("LUBE_T", th, "cDAQ1Mod6/ai1", "rtd", "temperature", "°C",
            dict(profile="temperature", level=62, noise=0.2, fault="degradation", fault_span=30),
            min_val=0, max_val=200),
    ]

    compressor = SubcomponentConfig(
        kind="compressor",
        bearings=[BearingConfig(name="Brg1", designation="6205-2RS", n_balls=9, ball_d=7.94, pitch_d=39.04,
                                location="CMP_BRG1")],
        name="Compressor", color="#4ea1ff", marker_pos=[0.36, 0.56],
        description="14-stage axial compressor, bearing #1 (front).",
        channels=["CMP_BRG1_ACC_X", "CMP_BRG1_ACC_Y", "CMP_P_IN", "CMP_P_OUT", "CMP_T_IN", "CMP_T_OUT", "SHAFT_SPEED"],
        speed_channel="SHAFT_SPEED",
        plot=PlotConfig(channels=["CMP_BRG1_ACC_X", "CMP_BRG1_ACC_Y"], time_span_s=0.2, spectrum_max_hz=1000),
        indicators=[
            IndicatorConfig(type_id="velocity_rms", label="Brg1 velocity", channels=["CMP_BRG1_ACC_X"],
                            window_s=1.0, warn=5.5, alarm=9.0),
            IndicatorConfig(type_id="order_amplitude", label="Brg1 1X", channels=["CMP_BRG1_ACC_X"],
                            params={"order": 1.0}, warn=0.9, alarm=1.4),
            IndicatorConfig(type_id="order_amplitude", label="Brg1 2X", channels=["CMP_BRG1_ACC_X"],
                            params={"order": 2.0}, warn=0.6, alarm=1.0, show_on_overview=False),
            IndicatorConfig(type_id="pressure_ratio", label="Pressure ratio", channels=["CMP_P_IN", "CMP_P_OUT"],
                            direction="low", warn=11.8, alarm=11.0, window_s=2.0),
            IndicatorConfig(type_id="pressure_fluctuation", label="P2 fluctuation", channels=["CMP_P_OUT"],
                            window_s=4.0, warn=2.0, alarm=5.0),
            IndicatorConfig(type_id="compressor_efficiency", label="Isentropic eff.",
                            channels=["CMP_P_IN", "CMP_P_OUT", "CMP_T_IN", "CMP_T_OUT"],
                            direction="low", warn=85.0, alarm=80.0, window_s=5.0),
        ],
        models=[ModelConfig(type_id="demo_spectral_classifier", label="Fault classifier",
                            channels=["CMP_BRG1_ACC_X"], window_s=1.0, update_s=2.0,
                            params={"baseline_1x": 0.5, "baseline_hf": 0.02})],
    )
    combustor = SubcomponentConfig(
        kind="combustor",
        name="Combustor", color="#ff9f43", marker_pos=[0.535, 0.56],
        description="Can-annular combustor (6 cans). Dynamic pressure + exhaust thermocouple pattern.",
        channels=["CMB_DYN_P"] + egts,
        plot=PlotConfig(channels=["CMB_DYN_P"], time_span_s=0.5, spectrum_max_hz=1000),
        indicators=[
            IndicatorConfig(type_id="combustion_dynamics", label="Dynamics 50–500 Hz", channels=["CMB_DYN_P"],
                            window_s=1.0, warn=0.4, alarm=0.8),
            IndicatorConfig(type_id="dominant_frequency", label="Tone frequency", channels=["CMB_DYN_P"],
                            params={"lo": 50.0, "hi": 1000.0}, direction="none", show_on_overview=False),
            IndicatorConfig(type_id="temperature_spread", label="EGT spread", channels=egts,
                            window_s=5.0, warn=30.0, alarm=50.0),
            IndicatorConfig(type_id="temperature_deviation", label="EGT max deviation", channels=egts,
                            window_s=5.0, warn=18.0, alarm=30.0),
        ],
    )
    turbine = SubcomponentConfig(
        kind="turbine",
        bearings=[BearingConfig(name="Brg2", designation="6205-2RS", n_balls=9, ball_d=7.94, pitch_d=39.04,
                                location="TRB_BRG2")],
        name="Turbine", color="#ff6b81", marker_pos=[0.67, 0.56],
        description="3-stage power turbine, bearing #2 (rear).",
        channels=["TRB_BRG2_ACC_X", "TRB_BRG2_ACC_Y", "TRB_BRG2_T", "SHAFT_SPEED"] + egts,
        speed_channel="SHAFT_SPEED",
        plot=PlotConfig(channels=["TRB_BRG2_ACC_X"], time_span_s=0.1, spectrum_max_hz=5000),
        indicators=[
            IndicatorConfig(type_id="velocity_rms", label="Brg2 velocity", channels=["TRB_BRG2_ACC_X"],
                            warn=4.5, alarm=7.1),
            IndicatorConfig(type_id="kurtosis", label="Brg2 kurtosis", channels=["TRB_BRG2_ACC_X"],
                            params={"f_lo": 2000.0, "f_hi": 4500.0}, warn=4.0, alarm=6.0),
            IndicatorConfig(type_id="bearing_defect", label="Brg2 BPFO", channels=["TRB_BRG2_ACC_X"],
                            params={"bearing": "Brg2", "defect": "BPFO"},
                            window_s=1.0, warn=0.15, alarm=0.35),
            IndicatorConfig(type_id="crest_factor", label="Brg2 crest factor", channels=["TRB_BRG2_ACC_X"],
                            warn=5.0, alarm=7.0, show_on_overview=False),
            IndicatorConfig(type_id="statistic", label="Brg2 metal temp", channels=["TRB_BRG2_T"],
                            window_s=2.0, warn=95.0, alarm=105.0),
            IndicatorConfig(type_id="expression", label="EGT average", channels=egts, window_s=5.0,
                            params={"expr": "np.mean([np.mean(v) for v in (x0, x1, x2, x3, x4, x5)])",
                                    "unit": "°C"}, warn=600.0, alarm=620.0),
        ],
        models=[
            ModelConfig(type_id="demo_rul_exponential", label="Brg2 RUL", features=["Brg2 BPFO"],
                        history_len=120, update_s=2.0, warn=200.0, alarm=50.0, direction="low",
                        params={"failure_threshold": 0.6, "time_scale": 60.0, "max_rul_h": 1000.0}),
            ModelConfig(type_id="demo_zscore_anomaly", label="Anomaly score",
                        features=["Brg2 velocity", "Brg2 kurtosis", "Brg2 BPFO"], history_len=200,
                        update_s=1.0, warn=4.0, alarm=8.0, direction="high", params={"baseline_points": 20}),
        ],
    )
    gearbox = SubcomponentConfig(
        name="Gearbox", kind="gearbox", color="#feca57", marker_pos=[0.87, 0.56],
        description="Single-stage reduction gearbox: turbine 29T pinion → 88T wheel → generator.",
        channels=["GBX_ACC", "SHAFT_SPEED"], speed_channel="SHAFT_SPEED",
        gears=[GearStageConfig(name="Stage 1", z_in=29, z_out=88, shaft_ratio=1.0)],
        image="builtin:gearbox_stub.svg", sensor_pos={"GBX_ACC": [0.27, 0.24], "SHAFT_SPEED": [0.06, 0.47]},
        plot=PlotConfig(channels=["GBX_ACC"], time_span_s=0.05, spectrum_max_hz=5000),
        indicators=[
            IndicatorConfig(type_id="velocity_rms", label="GBX velocity", channels=["GBX_ACC"], warn=4.5, alarm=7.1),
            IndicatorConfig(type_id="gear_mesh_amplitude", label="Stage 1 GMF", channels=["GBX_ACC"],
                            params={"gear": "Stage 1", "harmonic": 1}, warn=1.0, alarm=1.5),
            IndicatorConfig(type_id="gear_ser", label="Stage 1 SER (pinion)", channels=["GBX_ACC"],
                            params={"gear": "Stage 1", "shaft": "input", "n_sidebands": 3}, warn=1.0, alarm=2.0),
            IndicatorConfig(type_id="gear_residual_kurtosis", label="Stage 1 residual kurtosis",
                            channels=["GBX_ACC"], params={"gear": "Stage 1"}, warn=4.0, alarm=6.0),
            IndicatorConfig(type_id="gear_fm0", label="Stage 1 FM0", channels=["GBX_ACC"],
                            params={"gear": "Stage 1"}, show_on_overview=False),
        ],
    )
    lube = SubcomponentConfig(
        kind="lube",
        name="Lube & Usage", color="#2ed573", marker_pos=[0.156, 0.83],
        description="Lube-oil system health and usage (life) counters.",
        channels=["LUBE_P", "LUBE_T", "SHAFT_SPEED", "EGT_3"],
        plot=PlotConfig(channels=["LUBE_P", "SHAFT_SPEED"], time_span_s=30.0, spectrum_max_hz=0),
        indicators=[
            IndicatorConfig(type_id="statistic", label="Oil pressure", channels=["LUBE_P"], window_s=2.0,
                            direction="low", warn=2.0, alarm=1.5),
            IndicatorConfig(type_id="statistic", label="Oil temperature", channels=["LUBE_T"], window_s=5.0,
                            warn=75.0, alarm=85.0),
            IndicatorConfig(type_id="rate_of_change", label="Oil temp rate", channels=["LUBE_T"], window_s=30.0,
                            warn=5.0, alarm=10.0, show_on_overview=False),
            IndicatorConfig(type_id="operating_hours", label="Fired hours", channels=["SHAFT_SPEED"],
                            params={"threshold": 1000.0}, direction="none"),
            IndicatorConfig(type_id="cycle_count", label="Start cycles", channels=["SHAFT_SPEED"],
                            params={"low": 500.0, "high": 5000.0}, direction="none"),
            IndicatorConfig(type_id="exceedance_time", label="EGT₃ > 600 °C", channels=["EGT_3"],
                            params={"limit": 600.0}, direction="high", warn=60.0, alarm=300.0),
        ],
    )
    return ProjectState(
        name="Demo gas turbine (simulated)",
        description="Single-shaft industrial gas turbine – demo configuration using the simulator.",
        hardware=HardwareConfig(backend="simulated", groups=[dyn, proc, th]),
        channels=chans,
        subcomponents=[compressor, combustor, turbine, gearbox, lube],
    )


def gearbox_rig_project() -> ProjectState:
    """Motor → single-stage gearbox → load test rig with bearing and gear kinematics.
    Indicators are generated by the recommendation engine, exactly as the wizard does."""
    from .recommend import suggest_indicators

    dyn = TaskGroupConfig(name="Dynamic (NI 9234)", sample_rate=10240.0, read_block_s=0.1, buffer_s=20.0)
    proc = TaskGroupConfig(name="Process (NI 9215)", sample_rate=100.0, read_block_s=0.1, buffer_s=120.0)
    th = TaskGroupConfig(name="Thermal (NI 9213)", sample_rate=10.0, read_block_s=0.2, buffer_s=300.0)
    accel = dict(min_val=-50, max_val=50, sensitivity=100.0)
    ratio = 23 / 67
    chans = [
        _ch("MOTOR_DE_ACC", dyn, "cDAQ1Mod1/ai0", "accelerometer", "vibration", "g",
            dict(profile="vibration", level=0.12, noise=0.03, faults=["imbalance"]), **accel),
        _ch("GBX_IN_ACC", dyn, "cDAQ1Mod1/ai1", "accelerometer", "vibration", "g",
            dict(profile="vibration", level=0.08, noise=0.03, z_in=23, mesh_level=0.35,
                 faults=["gear", "bearing"], bpfo_order=3.585, resonance=3000), **accel),
        _ch("GBX_OUT_ACC", dyn, "cDAQ1Mod1/ai2", "accelerometer", "vibration", "g",
            dict(profile="vibration", level=0.06, noise=0.03, z_in=67, mesh_level=0.2, speed_ratio=ratio,
                 faults=["degradation"], bpfo_order=3.053, resonance=3300), **accel),
        _ch("TACHO", proc, "cDAQ1Mod2/ai0", "voltage", "speed", "rpm", dict(profile="speed", noise=1.0),
            min_val=0, max_val=10, scale=300.0),
        _ch("GBX_OIL_T", th, "cDAQ1Mod3/ai0", "thermocouple", "temperature", "°C",
            dict(profile="temperature", level=55, noise=0.2, fault="degradation", fault_span=25),
            min_val=0, max_val=200, tc_type="K"),
    ]
    p = ProjectState(name="Gearbox test rig (simulated)",
                     description="Motor (1500 rpm) → 23/67 single-stage gearbox → load.",
                     asset_image="", hardware=HardwareConfig(backend="simulated", groups=[dyn, proc, th], sim_rpm=1500.0),
                     channels=chans)
    motor = SubcomponentConfig(name="Motor", kind="motor", color="#4ea1ff", marker_pos=[0.22, 0.5],
                               channels=["MOTOR_DE_ACC", "TACHO"], speed_channel="TACHO",
                               plot=PlotConfig(channels=["MOTOR_DE_ACC"], time_span_s=0.2, spectrum_max_hz=500))
    gbx = SubcomponentConfig(
        name="Gearbox", kind="gearbox", color="#feca57", marker_pos=[0.55, 0.5],
        description="Single-stage spur gearbox, 23T pinion on the input shaft, 67T wheel.",
        channels=["GBX_IN_ACC", "GBX_OUT_ACC", "GBX_OIL_T", "TACHO"], speed_channel="TACHO",
        gears=[GearStageConfig(name="Stage 1", z_in=23, z_out=67)],
        image="builtin:gearbox_stub.svg",
        sensor_pos={"GBX_IN_ACC": [0.25, 0.27], "GBX_OUT_ACC": [0.75, 0.62], "GBX_OIL_T": [0.62, 0.86],
                    "TACHO": [0.06, 0.47]},
        bearings=[BearingConfig(name="Input DE", designation="6205-2RS", n_balls=9, ball_d=7.94, pitch_d=39.04,
                                location="GBX_IN"),
                  BearingConfig(name="Output DE", designation="6203-2RS", n_balls=8, ball_d=6.75, pitch_d=28.50,
                                shaft_ratio=ratio, location="GBX_OUT")],
        plot=PlotConfig(channels=["GBX_IN_ACC"], time_span_s=0.1, spectrum_max_hz=2000))
    p.subcomponents = [motor, gbx]
    for s in p.subcomponents:
        s.indicators = [cfg for cfg, _ in suggest_indicators(p, s)]
    return p


TEMPLATES = {
    "Blank project": None,
    "Gas turbine with gearbox (demo)": demo_project,
    "Gearbox test rig (demo)": gearbox_rig_project,
}
