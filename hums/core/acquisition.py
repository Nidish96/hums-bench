"""Acquisition backends.

* :class:`SimulatedBackend` – physics-flavoured signal generator with live fault
  injection, so the whole platform can be developed and demonstrated without hardware.
* :class:`NIDAQmxBackend`   – NI cDAQ / PXI via the ``nidaqmx`` Python API. One DAQmx task
  per :class:`~hums.core.config.TaskGroupConfig`, each read in its own thread.

Both push ``(n_channels, n_samples)`` blocks into the :class:`~hums.core.datahub.DataHub`.
To add a different DAQ (e.g. a serial/Modbus logger) subclass :class:`AcquisitionBackend`
and register it in :data:`BACKENDS`.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Dict, List, Optional

import numpy as np

from .config import ChannelConfig, ProjectState, TaskGroupConfig
from .datahub import DataHub


class AcquisitionBackend:
    name = "base"

    def __init__(self, project: ProjectState, hub: DataHub,
                 on_error: Optional[Callable[[str], None]] = None,
                 on_info: Optional[Callable[[str], None]] = None):
        self.project = project
        self.hub = hub
        self.on_error = on_error or (lambda msg: None)
        self.on_info = on_info or (lambda msg: None)
        self._threads: List[threading.Thread] = []
        self._stop = threading.Event()

    # -- lifecycle --------------------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        t0 = time.time()
        self._wall0 = time.perf_counter()     # clock shared by all task groups
        if isinstance(self, SimulatedBackend):
            SimulatedBackend.nominal_rpm = self.project.hardware.sim_rpm or SimulatedBackend.nominal_rpm
        for g in self.project.hardware.groups:
            chans = self.project.channels_in_group(g.id)
            if not chans:
                continue
            self.hub.set_t0(g.id, t0, 0)
            th = threading.Thread(target=self._safe_run, args=(g, chans), daemon=True,
                                  name=f"acq-{g.name}")
            self._threads.append(th)
            th.start()

    def stop(self) -> None:
        self._stop.set()
        for th in self._threads:
            th.join(timeout=3.0)
        self._threads.clear()

    @property
    def running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    def _safe_run(self, group, chans):
        try:
            self.run_group(group, chans)
        except Exception as exc:  # report to UI rather than dying silently
            self.on_error(f"[{group.name}] {type(exc).__name__}: {exc}")

    def run_group(self, group: TaskGroupConfig, chans: List[ChannelConfig]) -> None:
        raise NotImplementedError


# =============================================================================== simulator
class SimulatedBackend(AcquisitionBackend):
    """Generates realistic-looking signals for a rotating machine.

    Per-channel behaviour comes from ``ChannelConfig.sim``:
        profile : vibration | pressure | dynamic_pressure | temperature | speed
        level   : mean level (pressure/temperature/speed) or 1X amplitude (vibration)
        noise   : noise standard deviation
        fault   : which fault severity drives it (imbalance | bearing | combustion |
                  overtemp | surge) – the severity is set live via :meth:`set_fault`.
    """
    name = "simulated"

    #: global fault severities 0..1 shared with the Simulator panel (thread-safe enough
    #: for floats).
    faults: Dict[str, float] = {"imbalance": 0.0, "bearing": 0.0, "gear": 0.0, "combustion": 0.0,
                                "overtemp": 0.0, "surge": 0.0, "degradation": 0.0}
    nominal_rpm: float = 9000.0

    @classmethod
    def set_fault(cls, name: str, severity: float) -> None:
        cls.faults[name] = float(np.clip(severity, 0.0, 1.0))

    def run_group(self, group, chans):
        fs = group.sample_rate
        n = max(int(fs * group.read_block_s), 1)
        rng = np.random.default_rng()
        k = 0
        cycles0 = 0.0                      # shaft revolutions, continuous across blocks
        next_t = time.perf_counter()
        while not self._stop.is_set():
            t = (k + np.arange(n)) / fs
            # slow ±1 % speed variation from the clock shared by all groups, so speed and vibration
            # channels always agree on the shaft speed even if one group lags under CPU load
            tw = time.perf_counter() - self._wall0
            rpm = np.full(n, self.nominal_rpm * (1.0 + 0.01 * np.sin(2 * np.pi * tw / 37.0)))
            cyc = cycles0 + np.cumsum(rpm / 60.0) / fs
            cycles0 = float(cyc[-1])
            # simulator emits engineering units directly (scale/offset are for real DAQ)
            block = np.vstack([self._signal(c, t, rpm, cyc, rng) for c in chans])
            self.hub.push(group.id, block)
            k += n
            next_t += n / fs
            delay = next_t - time.perf_counter()
            if delay > 0:
                self._stop.wait(delay)
            # when behind (CPU busy) keep generating without waiting until caught up – never drop
            # the backlog: every task group must stay on the same simulated clock, as real
            # hardware does, otherwise speed and vibration channels disagree about shaft speed

    def _signal(self, ch: ChannelConfig, t, rpm, cyc, rng):
        s = ch.sim or {}
        prof = s.get("profile", ch.sensor_class)
        level = float(s.get("level", 1.0))
        noise = float(s.get("noise", 0.05))
        faults = set(s.get("faults", [])) | ({s["fault"]} if s.get("fault") else set())
        sev = max([self.faults.get(f, 0.0) for f in faults] or [0.0])
        deg = self.faults.get("degradation", 0.0)
        phase0 = float(s.get("phase", 0.0))
        ratio = float(s.get("speed_ratio", 1.0))       # this channel's shaft vs. reference shaft
        cyc = cyc * ratio
        rpm = rpm * ratio
        f1 = rpm / 60.0
        w = rng.standard_normal(len(t))
        fs = 1.0 / (t[1] - t[0]) if len(t) > 1 else 1e4
        if prof == "vibration":
            ph = 2 * np.pi * cyc + phase0
            imb = self.faults.get("imbalance", 0.0) if "imbalance" in faults else 0.0
            x = level * (1 + 3 * imb + 0.5 * deg) * np.sin(ph)
            x += 0.35 * level * np.sin(2 * ph + 0.4)
            x += 0.12 * level * np.sin(3 * ph + 1.1)
            x += noise * (1 + deg) * w
            bsev = self.faults.get("bearing", 0.0) if "bearing" in faults else 0.0
            if bsev > 0 or ("bearing" in faults and deg > 0):
                amp = 6 * level * max(bsev, 0.6 * deg)
                order = float(s.get("bpfo_order", 3.585))
                bpfo = order * f1
                fr = min(float(s.get("resonance", 3000.0)), 0.4 * fs)
                tau = 0.0005
                tt = (cyc * order) % 1.0 / bpfo            # time since last impact
                x += amp * np.exp(-tt / tau) * np.sin(2 * np.pi * fr * tt)
            if s.get("z_in"):                              # gear mesh on this shaft
                z_in, gl = int(s["z_in"]), float(s.get("mesh_level", 2 * level))
                gsev = self.faults.get("gear", 0.0) if "gear" in faults else 0.0
                rev = cyc % 1.0                            # position within a pinion revolution
                d = np.minimum(rev, 1 - rev)
                pulse = np.exp(-(d / 0.05) ** 2)           # cracked tooth: reduced stiffness once per rev
                am = 1 + (0.15 * deg) + 4.0 * gsev * pulse
                mesh = 2 * np.pi * z_in * cyc
                gmf = z_in * float(np.mean(f1))
                for k, (a_k, p_k) in enumerate(((1.0, 0.0), (0.4, 0.7), (0.15, 1.3)), start=1):
                    if k * gmf < 0.45 * fs:                # DAQ anti-alias filter removes the rest
                        x += gl * am * a_k * np.sin(k * mesh + p_k)
                if gsev > 0:
                    x += 2 * gl * gsev * pulse ** 4 * np.sin(2 * np.pi * min(0.35 * fs, 3500.0) * t)
            return x
        if prof == "dynamic_pressure":
            fa = float(s.get("tone_hz", 220.0))
            x = noise * w + 0.05 * level * np.sin(2 * np.pi * 0.9 * fa * t)
            if sev > 0:
                env = 1 + 0.3 * np.sin(2 * np.pi * 0.7 * t)
                x += level * 8 * sev * env * np.sin(2 * np.pi * fa * t)
            return x
        if prof == "pressure":
            surge = sev if s.get("fault") == "surge" else 0.0
            x = level * (1 - 0.02 * deg) + noise * w
            x += level * 0.002 * np.sin(2 * np.pi * 0.05 * t)
            if surge > 0:
                x += level * 0.15 * surge * np.sign(np.sin(2 * np.pi * 1.5 * t))
            return x
        if prof == "temperature":
            hot = sev
            span = float(s.get("fault_span", 120.0))
            return (level + span * hot + 0.25 * span * deg
                    + 1.5 * np.sin(2 * np.pi * t / 900.0 + phase0) + noise * w)
        if prof == "speed":
            return rpm + noise * w
        return level + noise * w


# =============================================================================== NI-DAQmx
class NIDAQmxBackend(AcquisitionBackend):
    """Continuous, hardware-timed acquisition from NI cDAQ / PXI.

    Requires the NI-DAQmx driver and ``pip install nidaqmx``. Use the *Hardware* dialog's
    "Discover devices" button to list available modules/physical channels.
    """
    name = "nidaqmx"

    def run_group(self, group, chans):
        import nidaqmx
        from nidaqmx import constants as K
        from nidaqmx.stream_readers import AnalogMultiChannelReader

        fs = group.sample_rate
        n = max(int(fs * group.read_block_s), 1)
        with nidaqmx.Task(f"hums_{group.name}_{group.id}") as task:
            for c in chans:
                self._add_channel(task, c, K)
            task.timing.cfg_samp_clk_timing(
                rate=fs, source=group.clock_source or "",
                sample_mode=K.AcquisitionType.CONTINUOUS,
                samps_per_chan=max(int(fs * 10), 10 * n))   # 10 s host buffer
            # DAQmx coerces the rate to one the module supports (e.g. NI 9234: 51.2 kS/s / n)
            actual = float(task.timing.samp_clk_rate)
            if abs(actual - fs) > 1e-6 * fs:
                self.hub.set_group_fs(group.id, actual)
                self.on_info(f"{group.name}: requested {fs:g} S/s, device runs at {actual:g} S/s "
                             f"(set this rate in the task group to avoid the mismatch)")
                fs = actual
                n = max(int(fs * group.read_block_s), 1)
            reader = AnalogMultiChannelReader(task.in_stream)
            buf = np.zeros((len(chans), n), dtype=np.float64)
            # IEPE (generic) is read in volts: convert with the sensitivity [mV/unit] first
            sens = np.array([[1000.0 / c.sensitivity if c.kind == "iepe" and c.sensitivity else 1.0] for c in chans])
            scale = np.array([[c.scale] for c in chans]) * sens
            offset = np.array([[c.offset] for c in chans])
            task.start()
            self.hub.set_t0(group.id, time.time(), 0)
            while not self._stop.is_set():
                reader.read_many_sample(buf, number_of_samples_per_channel=n,
                                        timeout=max(5.0, 4 * group.read_block_s))
                self.hub.push(group.id, buf * scale + offset)
            task.stop()

    @staticmethod
    def _add_channel(task, c: ChannelConfig, K):
        ai = task.ai_channels
        term = getattr(K.TerminalConfiguration, c.terminal_config, K.TerminalConfiguration.DEFAULT)
        if c.kind == "accelerometer":
            ai.add_ai_accel_chan(c.physical_channel, name_to_assign_to_channel=c.name,
                                 terminal_config=term, min_val=c.min_val, max_val=c.max_val,
                                 units=K.AccelUnits.G, sensitivity=c.sensitivity,
                                 sensitivity_units=K.AccelSensitivityUnits.MILLIVOLTS_PER_G,
                                 current_excit_source=K.ExcitationSource.INTERNAL,
                                 current_excit_val=c.excitation_current)
        elif c.kind == "iepe":
            # generic IEPE (dynamic pressure, microphones...): read volts with IEPE excitation +
            # AC coupling; run_group converts with the sensitivity [mV/unit] in software.
            ch = ai.add_ai_voltage_chan(c.physical_channel, name_to_assign_to_channel=c.name,
                                        terminal_config=term, min_val=c.min_val, max_val=c.max_val)
            ch.ai_excit_src = K.ExcitationSource.INTERNAL
            ch.ai_excit_val = c.excitation_current
            ch.ai_coupling = K.Coupling.AC
        elif c.kind == "voltage":
            ai.add_ai_voltage_chan(c.physical_channel, name_to_assign_to_channel=c.name,
                                   terminal_config=term, min_val=c.min_val, max_val=c.max_val)
        elif c.kind == "current":
            ai.add_ai_current_chan(c.physical_channel, name_to_assign_to_channel=c.name,
                                   terminal_config=term, min_val=c.min_val, max_val=c.max_val)
        elif c.kind == "thermocouple":
            ai.add_ai_thrmcpl_chan(c.physical_channel, name_to_assign_to_channel=c.name,
                                   min_val=c.min_val, max_val=c.max_val,
                                   units=K.TemperatureUnits.DEG_C,
                                   thermocouple_type=getattr(K.ThermocoupleType, c.tc_type),
                                   cjc_source=K.CJCSource.BUILT_IN)
        elif c.kind == "rtd":
            wires = {2: K.ResistanceConfiguration.TWO_WIRE, 3: K.ResistanceConfiguration.THREE_WIRE,
                     4: K.ResistanceConfiguration.FOUR_WIRE}[int(c.rtd_wires)]
            ai.add_ai_rtd_chan(c.physical_channel, name_to_assign_to_channel=c.name,
                               min_val=c.min_val, max_val=c.max_val,
                               units=K.TemperatureUnits.DEG_C,
                               rtd_type=getattr(K.RTDType, c.rtd_type), resistance_config=wires,
                               current_excit_source=K.ExcitationSource.INTERNAL,
                               current_excit_val=c.excitation_current, r_0=100.0)
        else:
            raise ValueError(f"Unsupported channel kind '{c.kind}' for {c.name}")


def discover_ni_devices() -> List[dict]:
    """Return [{name, product, chassis, ai: [physical channels]}] or raise ImportError/OSError."""
    import nidaqmx.system
    out = []
    for d in nidaqmx.system.System.local().devices:
        try:
            ai = [p.name for p in d.ai_physical_chans]
        except Exception:
            ai = []
        out.append({"name": d.name, "product": d.product_type, "ai": ai})
    return out


BACKENDS = {"simulated": SimulatedBackend, "nidaqmx": NIDAQmxBackend}
