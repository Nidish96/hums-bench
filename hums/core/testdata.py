"""Test-data import: bring measured data from other systems into HUMS Bench.

Supported formats
-----------------
* **CSV / TXT / TSV / DAT** – one column per channel, optional header row(s). A time column
  (``time``, ``t``, ``sec``…) gives the sample rate; otherwise a ``# fs = 25600`` /
  ``Sample rate: 25600`` line in the preamble, or the rate entered in the GUI.
  Units may be given in the header as ``Acc1 [g]`` or ``Acc1 (g)``.
* **TDMS** (NI LabVIEW / DIAdem / FlexLogger) via ``npTDMS`` – sample rate from each channel's
  ``wf_increment``, units from ``unit_string``.
* **MAT** (MATLAB v4–v7.2 via SciPy, v7.3 via h5py) – vectors and ``n×k`` matrices, structs,
  sample rate from a scalar variable called ``fs`` / ``Fs`` / ``sample_rate`` / ``sr`` or from a
  time vector. Speed scalars (e.g. ``X097RPM`` in the CWRU bearing data set) become a constant
  tacho channel.
* **HDF5** – HUMS Bench logs (``hums-h5``) and generic files (numeric datasets, ``fs`` attribute).
* **NPZ** (NumPy) and **WAV** (microphones).

Every column gets a *role* (accelerometer, tacho, pressure, microphone…), guessed from its name,
units and signal shape and editable in the GUI. :class:`ImportedLog` exposes the data through the
same interface as :class:`~hums.core.logger.LogFile`, so imported files replay through the
offline player and the batch analysis exactly like logs recorded from the simulator or the DAQ.
"""
from __future__ import annotations

import csv
import io
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

# role id -> (display name, project sensor_class, default units)
ROLES: Dict[str, Tuple[str, str, str]] = {
    "accelerometer": ("Accelerometer", "vibration", "g"),
    "tacho_rpm": ("Tacho – speed (rpm)", "speed", "rpm"),
    "tacho_pulse": ("Tacho – pulse train", "speed", "V"),
    "microphone": ("Microphone / dynamic pressure", "pressure", "Pa"),
    "pressure": ("Pressure (static)", "pressure", "bar"),
    "temperature": ("Temperature", "temperature", "°C"),
    "other": ("Other", "other", ""),
}

FILE_FILTER = ("Test data (*.tdms *.csv *.txt *.tsv *.dat *.mat *.h5 *.hdf5 *.npz *.wav);;"
               "NI TDMS (*.tdms);;CSV / text (*.csv *.txt *.tsv *.dat);;MATLAB (*.mat);;"
               "HDF5 (*.h5 *.hdf5);;NumPy (*.npz);;WAV audio (*.wav);;All files (*)")
EXTENSIONS = (".tdms", ".csv", ".txt", ".tsv", ".dat", ".mat", ".h5", ".hdf5", ".npz", ".wav")

_TIME_NAMES = re.compile(r"^(t|time|times|zeit|sec|secs|seconds|timestamp|time_s|time\s*\(s\)|time\s*\[s\]|x_?axis)$", re.I)
_FS_NAMES = re.compile(r"^(fs|f_s|sr|samplerate|sample_rate|samplingrate|sampling_rate|sampling_frequency|"
                       r"samplingfrequency|sample_frequency|rate|wf_samples_per_sec)$", re.I)
_RPM_SCALAR = re.compile(r"(rpm|speed)$", re.I)


@dataclass
class ImportedChannel:
    name: str
    data: np.ndarray                 # 1-D float32
    fs: float
    units: str = ""
    role: str = "other"
    t0: float = 0.0                  # start offset [s] from the file start
    source: str = ""                 # original column / variable path
    enabled: bool = True
    map_to: str = ""                 # project channel this column feeds ("" = keep its own name)
    scale: float = 1.0               # eng = raw * scale + offset

    @property
    def n(self) -> int:
        return int(len(self.data))

    @property
    def duration(self) -> float:
        return self.n / self.fs if self.fs > 0 else 0.0

    @property
    def target(self) -> str:
        return self.map_to or self.name

    def values(self) -> np.ndarray:
        x = np.asarray(self.data, dtype=np.float64)
        return x * self.scale if self.scale != 1.0 else x


@dataclass
class TestData:
    path: Path
    channels: List[ImportedChannel] = field(default_factory=list)
    t_start: float = 0.0             # epoch seconds of the first sample
    fmt: str = ""
    meta: Dict[str, object] = field(default_factory=dict)
    fs_guessed: bool = False         # no sample rate in the file: the GUI should ask
    ppr: float = 1.0                 # tacho pulses per revolution
    const_rpm: float = 0.0           # shaft speed to assume when the file has no tacho (0 = none)

    @property
    def duration(self) -> float:
        return max((c.t0 + c.duration for c in self.channels), default=0.0)

    def channel(self, name: str) -> Optional[ImportedChannel]:
        return next((c for c in self.channels if c.name == name), None)

    def set_fs(self, fs: float) -> None:
        for c in self.channels:
            c.fs = float(fs)
        self.fs_guessed = False

    def speed_channel(self) -> Optional[ImportedChannel]:
        return next((c for c in self.channels if c.role in ("tacho_rpm", "tacho_pulse")), None)

    def rpm(self, ch: Optional[ImportedChannel] = None) -> Optional[np.ndarray]:
        """Shaft speed [rpm] at the samples of the first tacho channel (``None`` without one)."""
        ch = ch or self.speed_channel()
        if ch is None:
            return None
        if ch.role == "tacho_pulse":
            return tacho_to_rpm(ch.values(), ch.fs, self.ppr)
        return ch.values()


# =============================================================================== role guessing
def parse_name_units(header: str) -> Tuple[str, str]:
    """``'Acc1 [g]'`` / ``'Acc1 (m/s^2)'`` / ``'Acc1, g'`` → ``('Acc1', 'g')``."""
    h = str(header).strip().strip('"').strip()
    m = re.match(r"^(.*?)\s*[\[(]\s*([^\])]+?)\s*[\])]\s*$", h)
    if m and m.group(1):
        return m.group(1).strip(), m.group(2).strip()
    return h, ""


def _is_pulse_train(x: np.ndarray) -> bool:
    x = np.asarray(x[:200000], dtype=np.float64)
    x = x[np.isfinite(x)]
    if len(x) < 64:
        return False
    lo, hi = np.percentile(x, [2, 98])
    rng = hi - lo
    if rng <= 0:
        return False
    near = np.mean((x < lo + 0.25 * rng) | (x > hi - 0.25 * rng))
    edges = np.count_nonzero(np.diff((x > lo + 0.5 * rng).astype(np.int8)) == 1)
    return near > 0.85 and edges >= 3


def guess_role(name: str, units: str = "", x: Optional[np.ndarray] = None, fs: float = 0.0) -> str:
    n = f"{name} {units}".lower()
    u = units.lower().strip()
    if re.search(r"tach|rpm|speed|keyphas|kph|encoder|1/rev|once.?per.?rev|opr\b|trigger|pulse", n) or u in ("rpm", "hz_rpm"):
        if u == "rpm" or "rpm" in n.replace(" ", "") and not re.search(r"puls|tach|kph|keyphas|trig", n):
            return "tacho_rpm"
        if x is not None and len(x) and _is_pulse_train(x):
            return "tacho_pulse"
        return "tacho_rpm"
    if re.search(r"\bmic|micro|sound|spl|acoust|dyn.?press|dyn(amic)?[_ ]?p\b|dynamic|kulite|\bdp\d*", n) or u in ("pa", "dbspl", "db"):
        return "microphone"
    if re.search(r"acc|vib|_de_|_fe_|\bde\b|\bfe\b|_ba_|bearing|gearbox|\bx\d*_|\bg\b", n) or u in (
            "g", "m/s^2", "m/s²", "m/s2", "mm/s", "in/s", "ips", "um", "µm", "mil"):
        return "accelerometer"
    if re.search(r"press|pres\b|\bp\d+\b|psi|bar\b|kpa|mpa", n) or u in ("bar", "psi", "kpa", "mpa", "mbar"):
        return "pressure"
    if re.search(r"temp|\btc\d*|thermo|rtd|°c|degc|deg c|kelvin", n) or u in ("°c", "c", "degc", "k", "°f", "f"):
        return "temperature"
    if x is not None and len(x) and _is_pulse_train(x):
        return "tacho_pulse"
    return "other"


def default_units(role: str) -> str:
    return ROLES.get(role, ROLES["other"])[2]


# =============================================================================== DSP helpers
def tacho_to_rpm(x: np.ndarray, fs: float, ppr: float = 1.0) -> np.ndarray:
    """Shaft speed [rpm] from a tacho / keyphasor pulse train, interpolated to every sample.

    Rising edges are found with hysteresis (thresholds at 40 % / 60 % of the 2–98 % range), so
    noisy or slowly-rising pulses are counted once. ``ppr`` = pulses per revolution."""
    x = np.asarray(x, dtype=np.float64)
    n = len(x)
    if n < 4 or fs <= 0:
        return np.zeros(n)
    lo, hi = np.nanpercentile(x, [2, 98])
    rng = hi - lo
    if rng <= 0:
        return np.zeros(n)
    th_hi, th_lo = lo + 0.6 * rng, lo + 0.4 * rng
    above = x > th_hi
    below = x < th_lo
    # state machine (vectorised): state = last threshold crossed
    state = np.where(above, 1, np.where(below, -1, 0))
    idx = np.nonzero(state)[0]
    if len(idx) < 2:
        return np.zeros(n)
    s = state[idx]
    rising = idx[1:][(s[1:] == 1) & (s[:-1] == -1)]
    if len(rising) < 2:
        return np.zeros(n)
    # sub-sample edge position by linear interpolation across the mid level
    mid = lo + 0.5 * rng
    pos = rising.astype(np.float64)
    for j, i in enumerate(rising):
        k = i
        while k > 0 and x[k - 1] > mid:
            k -= 1
        if 0 < k < n and x[k] != x[k - 1]:
            pos[j] = (k - 1) + (mid - x[k - 1]) / (x[k] - x[k - 1])
    dt = np.diff(pos) / fs
    rpm = 60.0 / (dt * max(ppr, 1e-9))
    tc = 0.5 * (pos[1:] + pos[:-1])
    return np.interp(np.arange(n), tc, rpm)


def signal_stats(x: np.ndarray) -> Dict[str, float]:
    x = np.asarray(x, dtype=np.float64)
    x = x[np.isfinite(x)]
    if len(x) == 0:
        return {k: float("nan") for k in ("mean", "rms", "rms_ac", "min", "max", "pp", "crest", "kurtosis")}
    m = float(x.mean())
    ac = x - m
    rms_ac = float(np.sqrt(np.mean(ac ** 2)))
    peak = float(np.max(np.abs(ac)))
    kurt = float(np.mean(ac ** 4) / rms_ac ** 4) if rms_ac > 0 else float("nan")
    return dict(mean=m, rms=float(np.sqrt(np.mean(x ** 2))), rms_ac=rms_ac, min=float(x.min()),
                max=float(x.max()), pp=float(x.max() - x.min()),
                crest=peak / rms_ac if rms_ac > 0 else float("nan"), kurtosis=kurt)


WINDOWS = {"Hann": "hann", "Flat-top": "flattop", "Hamming": "hamming", "Rectangular": "boxcar"}


def spectrum(x: np.ndarray, fs: float, nfft: int = 0, window: str = "hann", overlap: float = 0.5,
             kind: str = "amplitude") -> Tuple[np.ndarray, np.ndarray]:
    """Welch-averaged single-sided spectrum.

    kind: ``amplitude`` (peak, window-corrected so a sine of amplitude A reads A),
    ``rms`` (amplitude/√2), ``psd`` (units²/Hz) or ``db`` (20·log10 of the amplitude)."""
    from scipy import signal as ss
    x = np.asarray(x, dtype=np.float64)
    x = x[np.isfinite(x)]
    if len(x) < 16 or fs <= 0:
        return np.zeros(1), np.zeros(1)
    x = x - x.mean()
    nper = int(nfft) if nfft and nfft > 0 else min(len(x), 1 << int(np.ceil(np.log2(max(fs, 64)))))
    nper = max(16, min(nper, len(x)))
    nover = int(nper * overlap)
    if kind == "psd":
        return ss.welch(x, fs, window=window, nperseg=nper, noverlap=nover, scaling="density")
    f, p = ss.welch(x, fs, window=window, nperseg=nper, noverlap=nover, scaling="spectrum")
    a = np.sqrt(p)                                  # rms per bin
    if kind == "rms":
        return f, a
    a = a * np.sqrt(2.0)
    if kind == "db":
        return f, 20.0 * np.log10(np.maximum(a, 1e-12))
    return f, a


def spectrogram(x: np.ndarray, fs: float, nfft: int = 1024, window: str = "hann", overlap: float = 0.75,
                max_cols: int = 1500):
    """(f, t, amplitude dB [f×t]) – the hop is widened for long signals to keep ≤ ``max_cols`` columns."""
    from scipy import signal as ss
    x = np.asarray(x, dtype=np.float64)
    x = np.nan_to_num(x - np.nanmean(x))
    nper = max(16, min(int(nfft), len(x)))
    hop = max(int(nper * (1 - overlap)), 1, (len(x) - nper) // max_cols)
    nover = max(0, min(nper - hop, nper - 1))
    f, t, s = ss.spectrogram(x, fs, window=window, nperseg=nper, noverlap=nover, scaling="spectrum", mode="magnitude")
    return f, t, 20.0 * np.log10(np.maximum(s * 2.0, 1e-12))


def envelope(x: np.ndarray, n_out: int = 4000) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Min/max decimation for an overview plot: (index, min, max) with ≤ n_out points."""
    x = np.asarray(x)
    n = len(x)
    if n <= n_out:
        idx = np.arange(n)
        return idx, x.astype(np.float64), x.astype(np.float64)
    k = int(np.ceil(n / n_out))
    m = n // k
    xr = np.asarray(x[:m * k], dtype=np.float64).reshape(m, k)
    return np.arange(m) * k + k // 2, np.nanmin(xr, axis=1), np.nanmax(xr, axis=1)


# =============================================================================== loaders
def load_test_data(path, fs: Optional[float] = None, max_samples: int = 400_000_000) -> TestData:
    """Read any supported file. ``fs`` overrides / provides the sample rate for files without one."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".tdms":
        td = _load_tdms(path)
    elif ext in (".csv", ".txt", ".tsv", ".dat", ".asc"):
        td = _load_csv(path)
    elif ext == ".mat":
        td = _load_mat(path)
    elif ext in (".h5", ".hdf5", ".hdf"):
        td = _load_hdf5(path, max_samples)
    elif ext == ".npz":
        td = _load_mapping(path, dict(np.load(path, allow_pickle=False)), "npz")
    elif ext == ".wav":
        td = _load_wav(path)
    else:
        raise ValueError(f"Unsupported file type '{ext}'. Supported: {', '.join(EXTENSIONS)}")
    if not td.channels:
        raise ValueError("No numeric channels found in the file.")
    if fs:
        td.set_fs(fs)
    for c in td.channels:
        c.data = np.asarray(c.data, dtype=np.float32).ravel()
        if not c.role or c.role == "auto":
            c.role = guess_role(c.name, c.units, c.data, c.fs)
        if not c.units:
            c.units = default_units(c.role)
    _unique_names(td.channels)
    if not td.t_start:
        try:
            td.t_start = path.stat().st_mtime - td.duration
        except OSError:
            td.t_start = time.time()
    return td


def _unique_names(chans: List[ImportedChannel]) -> None:
    seen: Dict[str, int] = {}
    for c in chans:
        base = re.sub(r"\s+", " ", c.name.strip()) or "CH"
        k = seen.get(base, 0)
        seen[base] = k + 1
        c.name = base if k == 0 else f"{base}_{k + 1}"


def _fs_from_time(t: np.ndarray) -> Optional[float]:
    t = np.asarray(t, dtype=np.float64)
    t = t[np.isfinite(t)]
    if len(t) < 3:
        return None
    d = np.diff(t[: min(len(t), 100000)])
    dt = float(np.median(d))
    if dt <= 0:
        return None
    if np.mean(np.abs(d - dt) > 0.05 * dt) > 0.01:
        return None        # not uniformly sampled
    span = t[-1] - t[0]
    fs = (len(t) - 1) / span if span > 0 else 1.0 / dt
    return float(f"{fs:.6g}")      # 10240.0000001 → 10240


def _looks_like_time(name: str, x: np.ndarray) -> bool:
    if _TIME_NAMES.match(parse_name_units(name)[0].strip()):
        return True
    return False


# ---------------------------------------------------------------------- CSV / text
_META = re.compile(r"(sample\s*rate|sampling\s*(rate|frequency)|\bfs\b|\bsr\b|samples?\s*per\s*sec(ond)?)\s*[:=,;\t ]\s*"
                   r"([0-9.eE+-]+)\s*(k?)", re.I)


def _num(s: str) -> Optional[float]:
    try:
        return float(s)
    except ValueError:
        s2 = s.strip().strip('"').replace(",", ".") if s.count(",") == 1 and "." not in s else s.strip().strip('"')
        try:
            return float(s2)
        except ValueError:
            return None


def _load_csv(path: Path) -> TestData:
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        head_lines = [f.readline() for _ in range(200)]
    head_lines = [l for l in head_lines if l != ""]
    sample = "".join(head_lines[-50:])
    try:
        delim = csv.Sniffer().sniff(sample, delimiters=",;\t| ").delimiter
    except csv.Error:
        delim = "\t" if "\t" in sample else ("," if "," in sample else None)
    if delim == " ":
        delim = None                       # any whitespace

    def split(line):
        return [p for p in (line.strip().split(delim) if delim else line.split())] if line.strip() else []

    # first data line = first line where every field parses as a number (and ≥1 field)
    first = None
    for i, line in enumerate(head_lines):
        parts = split(line)
        if parts and all(_num(p) is not None for p in parts if p.strip() != ""):
            first = i
            break
    if first is None:
        raise ValueError("Could not find numeric data in the text file.")
    fs_meta = None
    for line in head_lines[:first]:
        m = _META.search(line.lstrip("#%/ "))
        if m:
            fs_meta = float(m.group(4)) * (1000.0 if m.group(5) else 1.0)
    header = None
    for line in reversed(head_lines[:first]):
        parts = split(line.lstrip("#%"))
        if parts and not _META.search(line):
            header = [p.strip().strip('"') for p in parts]
            break
    data = None
    try:
        import pandas as pd                     # fast path when pandas is installed
        df = pd.read_csv(path, sep=delim if delim else r"\s+", header=None, skiprows=first, engine="c" if delim else "python",
                         comment=None, dtype=np.float64, on_bad_lines="skip")
        data = df.to_numpy(dtype=np.float64)
    except Exception:
        data = None
    if data is None:
        try:
            data = np.loadtxt(path, delimiter=delim, skiprows=first, ndmin=2, encoding="utf-8-sig")
        except ValueError:
            data = np.genfromtxt(path, delimiter=delim, skip_header=first, invalid_raise=False, encoding="utf-8-sig")
            data = np.atleast_2d(data)
            if data.shape[0] == 1 and data.shape[1] > 1 and first is not None:
                pass
    data = np.asarray(data, dtype=np.float64)
    if data.ndim == 1:
        data = data[:, None]
    ncol = data.shape[1]
    keep = [j for j in range(ncol) if np.isfinite(data[:, j]).any()]
    names = header if header and len(header) >= ncol else [f"CH{j + 1}" for j in range(ncol)]
    fs, tcol = None, None
    for j in keep:
        if _looks_like_time(names[j], data[:, j]):
            fs, tcol = _fs_from_time(data[:, j]), j
            break
    if fs is None and fs_meta:
        fs = fs_meta
    if fs is None and tcol is None and len(keep) > 1:
        # unnamed first column that increases uniformly = time
        j = keep[0]
        cand = _fs_from_time(data[:, j])
        if cand and np.all(np.diff(data[: min(len(data), 1000), j]) > 0) and data[0, j] < 1e6:
            fs, tcol = cand, j
    td = TestData(path=path, fmt="csv", fs_guessed=fs is None)
    fs = fs or 1000.0
    t_off = float(data[0, tcol]) if tcol is not None and np.isfinite(data[0, tcol]) else 0.0
    td.meta["time_column"] = names[tcol] if tcol is not None else ""
    for j in keep:
        if j == tcol:
            continue
        nm, un = parse_name_units(names[j])
        td.channels.append(ImportedChannel(nm or f"CH{j + 1}", data[:, j], fs, un, "auto", source=names[j]))
    td.meta["first_sample_time"] = t_off
    return td


# ---------------------------------------------------------------------- TDMS
def _load_tdms(path: Path) -> TestData:
    try:
        from nptdms import TdmsFile
    except ImportError as exc:
        raise ImportError("Reading TDMS files needs the npTDMS package:  pip install npTDMS") from exc
    tf = TdmsFile.read(path)
    td = TestData(path=path, fmt="tdms")
    starts = []
    for g in tf.groups():
        chans = g.channels()
        time_ch = None
        for c in chans:
            if _TIME_NAMES.match(c.name.strip()):
                time_ch = c
        fs_group = _fs_from_time(time_ch[:]) if time_ch is not None else None
        for c in chans:
            if c is time_ch:
                continue
            try:
                raw = c[:]
            except Exception:
                continue
            if raw.dtype.kind not in "fiu" or raw.size < 2:
                continue
            p = c.properties
            inc = p.get("wf_increment")
            fs = 1.0 / float(inc) if inc else fs_group or _first_scalar(p, _FS_NAMES)
            st = p.get("wf_start_time")
            if st is not None:
                try:
                    starts.append(float(np.datetime64(st, "us").astype("datetime64[us]").astype(np.int64)) / 1e6)
                except Exception:
                    pass
            units = str(p.get("unit_string", p.get("NI_UnitDescription", "")) or "")
            name = c.name if len(tf.groups()) == 1 else (c.name if not any(
                x.name == c.name for gg in tf.groups() if gg is not g for x in gg.channels()) else f"{g.name}/{c.name}")
            td.channels.append(ImportedChannel(name, raw, float(fs) if fs else 0.0, units, "auto",
                                               source=f"{g.name}/{c.name}"))
    if any(c.fs <= 0 for c in td.channels):
        td.fs_guessed = True
        for c in td.channels:
            if c.fs <= 0:
                c.fs = 1000.0
    if starts:
        td.t_start = min(starts)
    td.meta.update({k: str(v) for k, v in list(tf.properties.items())[:20]})
    return td


def _first_scalar(props, pattern) -> Optional[float]:
    for k, v in props.items():
        if pattern.match(str(k)):
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return None


# ---------------------------------------------------------------------- MAT / NPZ / generic mapping
def _load_mat(path: Path) -> TestData:
    try:
        from scipy.io import loadmat
        m = loadmat(path, squeeze_me=True, struct_as_record=False)
        flat = {}
        _flatten_mat(m, "", flat, 0)
        return _load_mapping(path, flat, "mat")
    except NotImplementedError:                # v7.3 = HDF5
        return _load_hdf5(path, 400_000_000, fmt="mat")


def _flatten_mat(obj, prefix, out, depth):
    if depth > 4:
        return
    if isinstance(obj, dict):
        items = [(k, v) for k, v in obj.items() if not str(k).startswith("__")]
    elif hasattr(obj, "_fieldnames"):         # scipy mat_struct
        items = [(k, getattr(obj, k)) for k in obj._fieldnames]
    else:
        out[prefix] = obj
        return
    for k, v in items:
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict) or hasattr(v, "_fieldnames"):
            _flatten_mat(v, key, out, depth + 1)
        elif isinstance(v, np.ndarray) and v.dtype == object:
            for i, e in enumerate(v.ravel()[:32]):
                _flatten_mat(e, f"{key}[{i}]", out, depth + 1) if (isinstance(e, dict) or hasattr(e, "_fieldnames")) \
                    else out.__setitem__(f"{key}[{i}]", e)
        else:
            out[key] = v


def _load_mapping(path: Path, flat: Dict[str, object], fmt: str) -> TestData:
    td = TestData(path=path, fmt=fmt)
    arrays: Dict[str, np.ndarray] = {}
    scalars: Dict[str, float] = {}
    units: Dict[str, str] = {}
    for k, v in flat.items():
        if isinstance(v, str):
            if k.lower().endswith(("unit", "units")):
                units[k.rsplit(".", 1)[0]] = v
            continue
        try:
            a = np.asarray(v)
        except Exception:
            continue
        if a.dtype.kind not in "fiub" or a.size == 0:
            continue
        if a.size == 1:
            scalars[k] = float(a.ravel()[0])
        else:
            arrays[k] = a
    fs = None
    for k, v in scalars.items():
        if _FS_NAMES.match(k.split(".")[-1]):
            fs = v
    tname = next((k for k in arrays if _TIME_NAMES.match(k.split(".")[-1]) and arrays[k].ndim == 1
                  or _TIME_NAMES.match(k.split(".")[-1]) and min(arrays[k].shape) == 1), None)
    if tname is not None and fs is None:
        fs = _fs_from_time(arrays[tname].ravel())
    for k, a in arrays.items():
        if k == tname:
            continue
        a = np.squeeze(a)
        base = k.split(".")[-1] if fmt != "mat" or "." not in k else k
        if a.ndim == 1:
            td.channels.append(ImportedChannel(base, a.astype(np.float64), fs or 0.0,
                                               units.get(k, ""), "auto", source=k))
        elif a.ndim == 2:
            if a.shape[0] < a.shape[1]:
                a = a.T                        # rows = samples
            if a.shape[1] > 64:
                continue                       # an image / matrix, not channels
            for j in range(a.shape[1]):
                if j == 0 and _fs_from_time(a[:, 0]) and np.all(np.diff(a[:50, 0]) > 0) and a.shape[1] > 1 \
                        and fs is None:
                    fs = _fs_from_time(a[:, 0])
                    continue
                td.channels.append(ImportedChannel(f"{base}_{j + 1}", a[:, j], fs or 0.0, "", "auto",
                                                   source=f"{k}[:, {j}]"))
    # CWRU-style speed scalar: constant tacho channel with the same length as the longest signal
    if td.channels:
        n = max(c.n for c in td.channels)
        for k, v in scalars.items():
            leaf = k.split(".")[-1]
            if _RPM_SCALAR.search(leaf) and 1 < v < 1e6 and not _FS_NAMES.match(leaf):
                td.channels.append(ImportedChannel(leaf, np.full(n, v), fs or 0.0, "rpm", "tacho_rpm",
                                                   source=f"{k} (constant)"))
                td.meta["rpm"] = v
    if fs is None:
        td.fs_guessed = True
        guess = _guess_fs_from_name(path.name) or 1000.0
        for c in td.channels:
            c.fs = guess
        td.fs_guessed = _guess_fs_from_name(path.name) is None
    else:
        for c in td.channels:
            c.fs = c.fs or fs
    td.meta.update({k: v for k, v in scalars.items()})
    return td


def _guess_fs_from_name(name: str) -> Optional[float]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(k?)(?:hz|sps|s/s)", name, re.I)
    if m:
        return float(m.group(1)) * (1000.0 if m.group(2) else 1.0)
    return None


# ---------------------------------------------------------------------- HDF5
def _load_hdf5(path: Path, max_samples: int, fmt: str = "hdf5") -> TestData:
    import h5py
    with h5py.File(path, "r") as f:
        if f.attrs.get("format") == "hums-h5/1" or "groups" in f and fmt == "hdf5" and all(
                "data" in g for g in f["groups"].values()):
            return _load_hums_log(path)
        flat = {}

        def visit(name, obj):
            if isinstance(obj, h5py.Dataset) and obj.dtype.kind in "fiu" and obj.size <= max_samples:
                if obj.size == 1:
                    flat[name.replace("/", ".")] = float(np.asarray(obj[()]).ravel()[0])
                elif obj.ndim <= 2:
                    flat[name.replace("/", ".")] = obj[()]
                for ak, av in obj.attrs.items():
                    if _FS_NAMES.match(str(ak)):
                        flat[f"{name.replace('/', '.')}.fs"] = float(np.asarray(av).ravel()[0])
                    elif str(ak).lower() in ("unit", "units") and isinstance(av, (str, bytes)):
                        flat[f"{name.replace('/', '.')}.units"] = av.decode() if isinstance(av, bytes) else av
            elif isinstance(obj, h5py.Dataset) and obj.dtype.kind in "SUO" and obj.size < 64 and fmt == "mat":
                pass

        f.visititems(visit)
        for ak, av in f.attrs.items():
            if _FS_NAMES.match(str(ak)):
                flat["fs"] = float(np.asarray(av).ravel()[0])
    return _load_mapping(path, flat, fmt)


def _load_hums_log(path: Path) -> TestData:
    from .logger import LogFile
    lf = LogFile(path)
    td = TestData(path=path, fmt="hums-h5", t_start=lf.t_start)
    emb = lf.project()
    roles = {}
    if emb is not None:
        for c in emb.channels:
            roles[c.name] = role_from_channel_config(c)
        td.meta["project"] = emb.name
    try:
        for gid, g in lf.groups.items():
            data = lf.read(gid, 0, g["n"])
            units = g.get("units") or [""] * len(g["channels"])
            for name, row, un in zip(g["channels"], data, units):
                td.channels.append(ImportedChannel(name, row, g["fs"], un, roles.get(name, "auto"),
                                                   t0=g["t0"] - lf.t_start, source=f"{g['name']}/{name}",
                                                   map_to=name))
    finally:
        lf.close()
    return td


def _load_wav(path: Path) -> TestData:
    from scipy.io import wavfile
    fs, x = wavfile.read(path)
    x = np.asarray(x)
    if x.dtype.kind in "iu":
        x = x.astype(np.float64) / float(np.iinfo(x.dtype).max)
    if x.ndim == 1:
        x = x[:, None]
    td = TestData(path=path, fmt="wav")
    for j in range(x.shape[1]):
        td.channels.append(ImportedChannel(f"MIC{j + 1}", x[:, j], float(fs), "FS", "microphone",
                                           source=f"{path.name}:{j}"))
    return td


# =============================================================================== project mapping
def role_from_channel_config(c) -> str:
    """Role of a project :class:`~hums.core.config.ChannelConfig` (for live captures / auto-mapping)."""
    sc = c.sensor_class
    if sc == "vibration":
        return "accelerometer"
    if sc == "speed":
        return "tacho_rpm"
    if sc == "pressure":
        prof = (c.sim or {}).get("profile", "")
        return "microphone" if c.kind == "iepe" or prof == "dynamic_pressure" else "pressure"
    if sc == "temperature":
        return "temperature"
    return "other"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def auto_map(td: TestData, project) -> int:
    """Map imported columns onto the project's channels: exact / normalised name match first,
    then by role in order (1st accelerometer column → 1st vibration channel…). Returns the
    number of mapped columns. Columns that match nothing keep their own name."""
    pch = [c for c in project.channels if c.enabled]
    used = set()
    byname = {_norm(c.name): c.name for c in pch}
    for c in td.channels:
        c.map_to = ""
        hit = byname.get(_norm(c.name))
        if hit and hit not in used:
            c.map_to = hit
            used.add(hit)
    for c in td.channels:
        if c.map_to or not c.enabled or c.role == "other":
            continue
        want = ROLES[c.role][1]
        for p in pch:
            if p.name in used:
                continue
            pr = role_from_channel_config(p)
            if pr == c.role or (c.role.startswith("tacho") and pr == "tacho_rpm") or \
                    (ROLES.get(pr, ROLES["other"])[1] == want and want != "pressure"):
                c.map_to = p.name
                used.add(p.name)
                break
    return sum(1 for c in td.channels if c.map_to)


def capture_hub(hub, project, seconds: float = 0.0) -> TestData:
    """Snapshot of what is in the DataHub right now (simulator or DAQ) as a :class:`TestData`."""
    td = TestData(path=Path(time.strftime("capture_%Y%m%d_%H%M%S")), fmt="capture")
    t_end = hub.latest_time()
    for gid, g in hub.groups().items():
        for name in g.channels:
            avail = hub.samples_available(name)
            n = avail if seconds <= 0 else min(avail, int(seconds * g.fs))
            if n < 2:
                continue
            x = hub.window(name, n / g.fs)
            pc = project.channel(name)
            role = role_from_channel_config(pc) if pc else "auto"
            t_last = g.t0 + g.total_samples / g.fs
            td.channels.append(ImportedChannel(name, x.astype(np.float32), g.fs, pc.units if pc else "",
                                               role, t0=t_last - len(x) / g.fs, source=f"{g.name}/{name}",
                                               map_to=name))
    if not td.channels:
        raise ValueError("No data in the buffers. Start the simulator / acquisition first.")
    t0 = min(c.t0 for c in td.channels)
    for c in td.channels:
        c.t0 -= t0
        if c.role == "auto":
            c.role = guess_role(c.name, c.units, c.data, c.fs)
    td.t_start = t0 if t0 > 0 else t_end - td.duration
    td.meta["source"] = "Simulator" if project.hardware.backend == "simulated" else "Live acquisition"
    return td


# =============================================================================== LogFile adapter
class ImportedLog:
    """Read-only, in-memory log with the :class:`~hums.core.logger.LogFile` interface.

    Enabled channels are grouped by (sample rate, start, length); each is named after the project
    channel it is mapped to. Tacho pulse trains are converted to rpm so speed-dependent
    indicators work. Lets the offline player and batch analysis run on imported files."""

    def __init__(self, td: TestData, speed_channels: Optional[List[str]] = None):
        """``speed_channels``: project speed channels to fill with ``td.const_rpm`` when the file
        supplies none of them (files without a tacho), so speed-based indicators still work."""
        self.td = td
        self.path = Path(td.path)
        self.groups: Dict[str, dict] = {}
        keyed: Dict[tuple, List[ImportedChannel]] = {}
        for c in td.channels:
            if c.enabled and c.n > 1 and c.fs > 0:
                keyed.setdefault((round(c.fs, 6), round(c.t0, 6), c.n), []).append(c)
        for i, ((fs, t0, n), chans) in enumerate(sorted(keyed.items(), key=lambda kv: -kv[0][0])):
            rows, names, units = [], [], []
            for c in chans:
                if c.role == "tacho_pulse":
                    rows.append(tacho_to_rpm(c.values(), c.fs, td.ppr))
                    units.append("rpm")
                else:
                    rows.append(c.values())
                    units.append(c.units)
                names.append(c.target)
            if i == 0 and td.const_rpm > 0 and speed_channels:
                have = {c.target for c in td.channels if c.enabled}
                for sc in speed_channels:
                    if sc and sc not in have and sc not in names:
                        rows.append(np.full(n, float(td.const_rpm)))
                        names.append(sc)
                        units.append("rpm")
            gid = f"imp_{i}"
            self.groups[gid] = dict(id=gid, name=f"{fs:g} S/s", fs=float(fs), t0=td.t_start + t0,
                                    channels=names, units=units, n=n,
                                    ds=np.vstack(rows).astype(np.float32))
        if self.groups:
            self.t_start = min(g["t0"] for g in self.groups.values())
            self.t_end = max(g["t0"] + g["n"] / g["fs"] for g in self.groups.values())
        else:
            self.t_start = self.t_end = 0.0

    @property
    def duration(self) -> float:
        return self.t_end - self.t_start

    def channels(self) -> List[str]:
        return [c for g in self.groups.values() for c in g["channels"]]

    def project(self):
        return None

    def read(self, gid: str, i0: int, i1: int) -> np.ndarray:
        g = self.groups[gid]
        i0 = max(0, min(int(i0), g["n"]))
        i1 = max(i0, min(int(i1), g["n"]))
        return np.asarray(g["ds"][:, i0:i1], dtype=np.float64)

    def index_at(self, gid: str, t_abs: float) -> int:
        g = self.groups[gid]
        return int(np.clip(round((t_abs - g["t0"]) * g["fs"]), 0, g["n"]))

    def events(self) -> List[dict]:
        return []

    def indicator_series(self):
        return {}

    def reopen(self) -> "ImportedLog":
        return self                       # numpy arrays: safe to read from another thread

    def close(self):
        pass


# =============================================================================== export
def save_hums_log(td: TestData, path, project=None) -> Path:
    """Write the (enabled, mapped) channels as a native ``hums-h5`` log, so the file can be
    opened later with *Open log* like a recording from the simulator or DAQ."""
    import h5py
    from datetime import datetime
    from .logger import FORMAT
    log = ImportedLog(td)
    path = Path(path)
    with h5py.File(path, "w") as f:
        f.attrs["format"] = FORMAT
        f.attrs["created"] = datetime.now().isoformat()
        f.attrs["source_file"] = str(td.path)
        if project is not None:
            f.attrs["project"] = project.to_json()
        gg = f.create_group("groups")
        f.create_group("indicators")
        f.create_dataset("events", shape=(0,), maxshape=(None,), dtype=h5py.string_dtype())
        for gid, g in log.groups.items():
            h = gg.create_group(gid)
            h.attrs["name"] = g["name"]
            h.attrs["fs"] = g["fs"]
            h.attrs["t0"] = g["t0"]
            h.attrs["channels"] = json.dumps(g["channels"])
            h.attrs["units"] = json.dumps(g["units"])
            h.create_dataset("data", data=g["ds"], maxshape=(g["ds"].shape[0], None),
                             chunks=(g["ds"].shape[0], int(min(max(g["fs"], 64), 65536, max(g["n"], 1)))))
    return path


def save_csv(td: TestData, path, channels: Optional[List[str]] = None) -> List[Path]:
    """CSV with a time column and a ``# fs = …`` preamble (re-importable). Channels with different
    sample rates go to separate files ``<name>_<fs>Hz.csv``."""
    path = Path(path)
    chans = [c for c in td.channels if c.enabled and (channels is None or c.name in channels)]
    by_fs: Dict[tuple, List[ImportedChannel]] = {}
    for c in chans:
        by_fs.setdefault((c.fs, c.n), []).append(c)
    out = []
    for (fs, n), cs in by_fs.items():
        p = path if len(by_fs) == 1 else path.with_name(f"{path.stem}_{fs:g}Hz{path.suffix or '.csv'}")
        t = cs[0].t0 + np.arange(n) / fs
        arr = np.column_stack([t] + [c.values() for c in cs])
        hdr = (f"HUMS Bench export of {Path(td.path).name}\nfs = {fs:g}\n"
               + ",".join(["Time [s]"] + [f"{c.name} [{c.units}]" if c.units else c.name for c in cs]))
        buf = io.StringIO()
        np.savetxt(buf, arr, delimiter=",", fmt=["%.12g"] + ["%.9g"] * len(cs), header=hdr, comments="# ")
        # the column header must be the last comment line *without* '# ' so it is read as a header
        txt = buf.getvalue().replace("# " + hdr.splitlines()[-1], hdr.splitlines()[-1], 1)
        p.write_text(txt, encoding="utf-8")
        out.append(p)
    return out
