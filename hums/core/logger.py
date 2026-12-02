"""HDF5 data logging and log reading.

File layout (``hums-h5/1``)::

    /                      attrs: format, created, project (JSON snapshot of the project)
    /groups/<gid>/data     float32 [n_channels, n_samples]  (chunked, extendable)
                           attrs: name, fs, t0 (epoch s of sample 0), channels, units
    /indicators/<sub>/<label>   float64 [n, 2]  columns: t (epoch s), value
    /events                variable-length UTF-8 JSON strings, one per event

Any HDF5 viewer (HDFView, h5py, MATLAB ``h5read``) can open these files.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import h5py
import numpy as np

from .config import ProjectState
from .datahub import DataHub

FORMAT = "hums-h5/1"


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.\- ]", "_", name) or "_"


class DataLogger:
    """Subscribes to the DataHub and writes everything to HDF5 on a background thread."""

    def __init__(self, project: ProjectState, hub: DataHub):
        self.project = project
        self.hub = hub
        self._q: "queue.Queue" = queue.Queue(maxsize=2000)
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self.current_path: Optional[Path] = None
        self.bytes_written = 0
        self.dropped_blocks = 0
        self.error: Optional[str] = None

    # ------------------------------------------------------------------ control
    def start(self) -> Path:
        cfg = self.project.logging
        d = Path(cfg.directory)
        d.mkdir(parents=True, exist_ok=True)
        self._running = True
        self.error = None
        self.hub.add_listener(self._on_block)
        self._thread = threading.Thread(target=self._run, daemon=True, name="hdf5-logger")
        self._thread.start()
        # wait until the first file is opened so callers can show its name
        for _ in range(50):
            if self.current_path or self.error:
                break
            time.sleep(0.01)
        return self.current_path

    def stop(self) -> None:
        self.hub.remove_listener(self._on_block)
        self._running = False
        self._q.put(None)
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None

    @property
    def active(self) -> bool:
        return self._running

    # ------------------------------------------------------------------ inputs
    def _on_block(self, gid, block, t_first):
        try:
            self._q.put_nowait(("data", gid, np.asarray(block, np.float32), t_first))
        except queue.Full:
            self.dropped_blocks += 1

    def log_indicator(self, sub_name: str, label: str, t: float, value: float):
        if self._running and self.project.logging.log_indicators:
            try:
                self._q.put_nowait(("ind", sub_name, label, t, value))
            except queue.Full:
                pass

    def log_event(self, event: dict):
        if self._running:
            try:
                self._q.put_nowait(("event", json.dumps(event, default=str)))
            except queue.Full:
                pass

    # ------------------------------------------------------------------ writer thread
    def _open(self) -> h5py.File:
        cfg = self.project.logging
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = Path(cfg.directory) / f"{cfg.file_prefix}_{stamp}.h5"
        f = h5py.File(path, "w")
        f.attrs["format"] = FORMAT
        f.attrs["created"] = datetime.now().isoformat()
        f.attrs["project"] = self.project.to_json()
        f.create_group("groups")
        f.create_group("indicators")
        f.create_dataset("events", shape=(0,), maxshape=(None,), dtype=h5py.string_dtype())
        self.current_path = path
        return f

    def _run(self):
        try:
            f = self._open()
        except Exception as exc:
            self.error = str(exc)
            self._running = False
            return
        opened = time.time()
        rotate = self.project.logging.rotate_minutes * 60
        try:
            while True:
                item = self._q.get()
                if item is None:
                    break
                kind = item[0]
                if kind == "data":
                    _, gid, block, t_first = item
                    self._write_block(f, gid, block, t_first)
                elif kind == "ind":
                    _, sub, label, t, v = item
                    g = f["indicators"].require_group(_safe(sub))
                    name = _safe(label)
                    if name not in g:
                        g.create_dataset(name, shape=(0, 2), maxshape=(None, 2), dtype="f8",
                                         chunks=(256, 2))
                    ds = g[name]
                    ds.resize(ds.shape[0] + 1, axis=0)
                    ds[-1] = (t, v if v is not None else np.nan)
                elif kind == "event":
                    ds = f["events"]
                    ds.resize(ds.shape[0] + 1, axis=0)
                    ds[-1] = item[1]
                if rotate > 0 and time.time() - opened > rotate:
                    f.close()
                    f = self._open()
                    opened = time.time()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            try:
                f.close()
            except Exception:
                pass
            self._running = False

    def _write_block(self, f, gid, block, t_first):
        groups = f["groups"]
        if gid not in groups:
            info = self.hub.groups().get(gid)
            if info is None:
                return
            g = groups.create_group(gid)
            g.attrs["name"] = info.name
            g.attrs["fs"] = info.fs
            g.attrs["t0"] = t_first
            g.attrs["channels"] = json.dumps(info.channels)
            units = [(self.project.channel(c).units if self.project.channel(c) else "")
                     for c in info.channels]
            g.attrs["units"] = json.dumps(units)
            chunk = int(min(max(info.fs, 64), 65536))
            g.create_dataset("data", shape=(block.shape[0], 0), maxshape=(block.shape[0], None),
                             dtype="f4", chunks=(block.shape[0], chunk))
        ds = groups[gid]["data"]
        n0 = ds.shape[1]
        ds.resize(n0 + block.shape[1], axis=1)
        ds[:, n0:] = block
        self.bytes_written += block.nbytes


# =============================================================================== reading
class LogFile:
    """Read-only access to a ``hums-h5`` log for offline mode."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.f = h5py.File(self.path, "r")
        self.groups: Dict[str, dict] = {}
        for gid, g in self.f["groups"].items():
            ds = g["data"]
            self.groups[gid] = dict(
                id=gid, name=g.attrs.get("name", gid), fs=float(g.attrs["fs"]),
                t0=float(g.attrs["t0"]), channels=json.loads(g.attrs["channels"]),
                units=json.loads(g.attrs.get("units", "[]")), n=ds.shape[1], ds=ds)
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

    def project(self) -> Optional[ProjectState]:
        raw = self.f.attrs.get("project")
        if not raw:
            return None
        try:
            return ProjectState.from_dict(json.loads(raw))
        except Exception:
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
        out = []
        if "events" in self.f:
            for s in self.f["events"][:]:
                try:
                    out.append(json.loads(s.decode() if isinstance(s, bytes) else s))
                except Exception:
                    pass
        return out

    def indicator_series(self) -> Dict[str, Dict[str, np.ndarray]]:
        out: Dict[str, Dict[str, np.ndarray]] = {}
        if "indicators" in self.f:
            for sub, g in self.f["indicators"].items():
                out[sub] = {k: ds[:] for k, ds in g.items()}
        return out

    def reopen(self) -> "LogFile":
        """A second, independent handle (h5py handles must not be shared between threads)."""
        return LogFile(self.path)

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass
