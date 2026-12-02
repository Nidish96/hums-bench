"""Project state: everything the user builds in the GUI is stored in these dataclasses
and serialised to a single JSON file (``*.hums.json``).

The model is intentionally plain data so it can be versioned, diffed and edited by hand.
"""
from __future__ import annotations

import copy
import json
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = 1


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"


# --------------------------------------------------------------------------- hardware
CHANNEL_KINDS = {
    # kind id: (display name, default units)
    "accelerometer": ("Accelerometer (IEPE)", "g"),
    "iepe": ("IEPE sensor (generic, e.g. dynamic pressure)", "psi"),
    "voltage": ("Voltage", "V"),
    "current": ("Current 4–20 mA", "bar"),
    "thermocouple": ("Thermocouple", "°C"),
    "rtd": ("RTD", "°C"),
}

SENSOR_CLASSES = ["vibration", "pressure", "temperature", "speed", "other"]


@dataclass
class TaskGroupConfig:
    """One hardware-timed DAQmx task (one sample clock). cDAQ chassis support several
    concurrent AI timing engines, so e.g. a 25.6 kS/s vibration task and a 10 S/s
    thermocouple task can run side by side."""
    id: str = field(default_factory=lambda: new_id("grp_"))
    name: str = "Dynamic"
    sample_rate: float = 10240.0
    read_block_s: float = 0.1          # seconds of data per DAQmx read
    buffer_s: float = 20.0             # seconds kept in RAM for display/analysis
    clock_source: str = ""             # "" = onboard clock


@dataclass
class ChannelConfig:
    id: str = field(default_factory=lambda: new_id("ch_"))
    name: str = "Channel"
    group_id: str = ""
    physical_channel: str = "cDAQ1Mod1/ai0"
    kind: str = "accelerometer"
    sensor_class: str = "vibration"
    units: str = "g"
    description: str = ""
    enabled: bool = True
    # DAQmx-level settings
    min_val: float = -5.0
    max_val: float = 5.0
    terminal_config: str = "DEFAULT"
    sensitivity: float = 100.0         # mV/g (accel) or mV/unit (IEPE) – from the calibration sheet
    excitation_current: float = 0.004  # A (IEPE / RTD)
    tc_type: str = "K"
    rtd_type: str = "PT_3851"
    rtd_wires: int = 3
    # software scaling applied after DAQmx (and after the IEPE sensitivity): eng = raw * scale + offset
    scale: float = 1.0
    offset: float = 0.0
    # simulator profile (used by the Simulated backend only)
    sim: Dict[str, Any] = field(default_factory=dict)


@dataclass
class HardwareConfig:
    backend: str = "simulated"         # "simulated" | "nidaqmx"
    groups: List[TaskGroupConfig] = field(default_factory=list)
    sim_rpm: float = 9000.0            # simulator only: shaft speed of the simulated machine


# --------------------------------------------------------------------------- analysis
@dataclass
class IndicatorConfig:
    id: str = field(default_factory=lambda: new_id("ind_"))
    type_id: str = "rms"
    label: str = "RMS"
    channels: List[str] = field(default_factory=list)   # channel *names*
    params: Dict[str, Any] = field(default_factory=dict)
    window_s: float = 1.0
    warn: Optional[float] = None
    alarm: Optional[float] = None
    direction: str = "high"            # high | low | none
    show_on_overview: bool = True
    enabled: bool = True


@dataclass
class ModelConfig:
    id: str = field(default_factory=lambda: new_id("mdl_"))
    type_id: str = "demo_rul_exponential"
    label: str = "RUL"
    channels: List[str] = field(default_factory=list)     # raw-signal inputs
    features: List[str] = field(default_factory=list)     # indicator labels (same subcomponent)
    params: Dict[str, Any] = field(default_factory=dict)
    window_s: float = 1.0              # raw window length handed to the model
    history_len: int = 60              # number of past indicator samples handed to the model
    update_s: float = 5.0              # how often the model runs
    warn: Optional[float] = None       # thresholds on the model's scalar output
    alarm: Optional[float] = None
    direction: str = "low"
    show_on_overview: bool = True
    enabled: bool = True


@dataclass
class PlotConfig:
    channels: List[str] = field(default_factory=list)   # channels shown in the waveform/spectrum
    time_span_s: float = 2.0
    spectrum_max_hz: float = 0.0       # 0 = Nyquist
    spectrum_log: bool = True
    spectrum_avg: int = 4


# --------------------------------------------------------------------------- machinery kinematics
SUBCOMPONENT_KINDS = {
    "generic": "Generic",
    "compressor": "Compressor",
    "combustor": "Combustor",
    "turbine": "Turbine",
    "gearbox": "Gearbox",
    "bearing": "Bearing housing",
    "motor": "Motor / generator",
    "pump": "Pump / fan",
    "lube": "Lube system",
}


@dataclass
class BearingConfig:
    """A rolling-element bearing. Geometry from the manufacturer's catalogue; or enter the
    defect frequency *orders* directly (multiples of shaft speed) when the catalogue gives
    those instead (leave 0 to compute from geometry)."""
    name: str = "Bearing"
    designation: str = ""              # e.g. "SKF 6205"
    n_balls: int = 9
    ball_d: float = 7.94               # mm
    pitch_d: float = 39.04             # mm
    contact_deg: float = 0.0
    shaft_ratio: float = 1.0           # shaft speed / subcomponent reference speed
    bpfo: float = 0.0                  # optional order overrides
    bpfi: float = 0.0
    bsf: float = 0.0
    ftf: float = 0.0
    location: str = ""                 # free text, e.g. "turbine DE"


@dataclass
class GearStageConfig:
    """One gear mesh: driving gear (z_in teeth) on the input shaft meshing with z_out."""
    name: str = "Stage 1"
    z_in: int = 23
    z_out: int = 67
    shaft_ratio: float = 1.0           # input-shaft speed / subcomponent reference speed
    planetary: bool = False            # reserved for future epicyclic support


@dataclass
class SubcomponentConfig:
    id: str = field(default_factory=lambda: new_id("sub_"))
    name: str = "Subcomponent"
    description: str = ""
    channels: List[str] = field(default_factory=list)   # channel names belonging to it
    indicators: List[IndicatorConfig] = field(default_factory=list)
    models: List[ModelConfig] = field(default_factory=list)
    plot: PlotConfig = field(default_factory=PlotConfig)
    speed_channel: str = ""            # optional tach channel in RPM
    nominal_rpm: float = 0.0           # used when no speed channel
    marker_pos: List[float] = field(default_factory=lambda: [0.5, 0.5])  # normalised on asset image
    color: str = "#4ea1ff"
    kind: str = "generic"              # see SUBCOMPONENT_KINDS (drives indicator suggestions)
    bearings: List[BearingConfig] = field(default_factory=list)
    gears: List[GearStageConfig] = field(default_factory=list)
    image: str = ""                    # optional picture of this subcomponent
    sensor_pos: Dict[str, List[float]] = field(default_factory=dict)  # channel -> normalised marker pos
    layout: str = ""                   # saved arrangement of the tab's panels (Qt state, base64)


@dataclass
class LoggingConfig:
    directory: str = "logs"
    file_prefix: str = "hums"
    rotate_minutes: float = 60.0       # start a new file after this long (0 = never)
    log_indicators: bool = True


@dataclass
class ProjectState:
    schema_version: int = SCHEMA_VERSION
    name: str = "Untitled asset"
    description: str = ""
    asset_image: str = ""              # path; empty -> built-in schematic
    hardware: HardwareConfig = field(default_factory=HardwareConfig)
    channels: List[ChannelConfig] = field(default_factory=list)
    subcomponents: List[SubcomponentConfig] = field(default_factory=list)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    plugin_dirs: List[str] = field(default_factory=lambda: ["plugins"])
    eval_interval_s: float = 0.5
    ui: Dict[str, Any] = field(default_factory=dict)  # window geometry / dock layout

    # ------------------------------------------------------------------ helpers
    def channel(self, name: str) -> Optional[ChannelConfig]:
        return next((c for c in self.channels if c.name == name), None)

    def group(self, gid: str) -> Optional[TaskGroupConfig]:
        return next((g for g in self.hardware.groups if g.id == gid), None)

    def subcomponent(self, sid: str) -> Optional[SubcomponentConfig]:
        return next((s for s in self.subcomponents if s.id == sid), None)

    def reference_rpm(self, sub: "SubcomponentConfig", fallback: float = 0.0) -> float:
        """Best static estimate of a subcomponent's shaft speed: its nominal speed, else the
        simulator speed (simulator backend only), else ``fallback``."""
        if sub.nominal_rpm:
            return sub.nominal_rpm
        if self.hardware.backend == "simulated":
            return self.hardware.sim_rpm
        return fallback

    def channels_in_group(self, gid: str) -> List[ChannelConfig]:
        return [c for c in self.channels if c.group_id == gid and c.enabled]

    def rename_channel(self, old: str, new: str) -> None:
        """Propagate a channel rename to every reference."""
        for s in self.subcomponents:
            if old in s.sensor_pos:
                s.sensor_pos[new] = s.sensor_pos.pop(old)
            s.channels = [new if c == old else c for c in s.channels]
            s.plot.channels = [new if c == old else c for c in s.plot.channels]
            if s.speed_channel == old:
                s.speed_channel = new
            for i in s.indicators:
                i.channels = [new if c == old else c for c in i.channels]
            for m in s.models:
                m.channels = [new if c == old else c for c in m.channels]

    def clone(self) -> "ProjectState":
        return copy.deepcopy(self)

    # ------------------------------------------------------------------ (de)serialisation
    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)

    @classmethod
    def from_dict(cls, d: dict) -> "ProjectState":
        return _from_dict(cls, d)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.to_json(), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "ProjectState":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


# --------------------------------------------------------------------------- generic loader
_NESTED = {
    ("ProjectState", "hardware"): HardwareConfig,
    ("ProjectState", "channels"): [ChannelConfig],
    ("ProjectState", "subcomponents"): [SubcomponentConfig],
    ("ProjectState", "logging"): LoggingConfig,
    ("HardwareConfig", "groups"): [TaskGroupConfig],
    ("SubcomponentConfig", "indicators"): [IndicatorConfig],
    ("SubcomponentConfig", "models"): [ModelConfig],
    ("SubcomponentConfig", "plot"): PlotConfig,
    ("SubcomponentConfig", "bearings"): [BearingConfig],
    ("SubcomponentConfig", "gears"): [GearStageConfig],
}


def _from_dict(cls, d: dict):
    """Tolerant loader: unknown keys are ignored, missing keys get defaults, so older
    project files keep loading as the schema grows."""
    kwargs = {}
    names = {f.name for f in fields(cls)}
    for k, v in (d or {}).items():
        if k not in names:
            continue
        sub = _NESTED.get((cls.__name__, k))
        if isinstance(sub, list):
            kwargs[k] = [_from_dict(sub[0], x) for x in (v or [])]
        elif sub is not None:
            kwargs[k] = _from_dict(sub, v or {})
        else:
            kwargs[k] = v
    return cls(**kwargs)
