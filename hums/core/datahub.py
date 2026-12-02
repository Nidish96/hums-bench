"""Thread-safe ring buffers for every channel.

Both the online acquisition backends and the offline playback engine *push* blocks of
samples into the :class:`DataHub`; the UI and the analysis engine only ever *read* from it.
That is what makes online and offline mode behave identically for every tab, indicator
and model.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import numpy as np


class RingBuffer:
    def __init__(self, capacity: int):
        self.capacity = max(int(capacity), 16)
        self._buf = np.full(self.capacity, np.nan, dtype=np.float64)
        self._idx = 0
        self._count = 0

    def extend(self, x: np.ndarray) -> None:
        x = np.asarray(x, dtype=np.float64).ravel()
        n = len(x)
        if n == 0:
            return
        if n >= self.capacity:
            self._buf[:] = x[-self.capacity:]
            self._idx = 0
            self._count = self.capacity
            return
        end = self._idx + n
        if end <= self.capacity:
            self._buf[self._idx:end] = x
        else:
            k = self.capacity - self._idx
            self._buf[self._idx:] = x[:k]
            self._buf[:n - k] = x[k:]
        self._idx = end % self.capacity
        self._count = min(self._count + n, self.capacity)

    def last(self, n: int) -> np.ndarray:
        n = min(int(n), self._count)
        if n <= 0:
            return np.empty(0)
        start = (self._idx - n) % self.capacity
        if start + n <= self.capacity:
            return self._buf[start:start + n].copy()
        return np.concatenate((self._buf[start:], self._buf[:(start + n) % self.capacity]))

    def clear(self) -> None:
        self._buf[:] = np.nan
        self._idx = 0
        self._count = 0

    def __len__(self) -> int:
        return self._count


@dataclass
class GroupInfo:
    id: str
    name: str
    fs: float
    channels: List[str]
    total_samples: int = 0       # samples per channel since start (or since file start)
    t0: float = 0.0              # epoch seconds of sample 0


class DataHub:
    def __init__(self):
        self._lock = threading.RLock()
        self._buffers: Dict[str, RingBuffer] = {}
        self._chan_group: Dict[str, str] = {}
        self._groups: Dict[str, GroupInfo] = {}
        self._listeners: List[Callable[[str, np.ndarray, float], None]] = []

    # ------------------------------------------------------------------ setup
    def configure(self, groups: List[tuple]) -> None:
        """groups: list of (group_id, name, fs, [channel names], buffer_seconds)."""
        with self._lock:
            self._buffers.clear()
            self._chan_group.clear()
            self._groups.clear()
            for gid, name, fs, chans, buf_s in groups:
                self._groups[gid] = GroupInfo(gid, name, float(fs), list(chans))
                for c in chans:
                    self._buffers[c] = RingBuffer(int(fs * buf_s))
                    self._chan_group[c] = gid

    def add_listener(self, fn: Callable[[str, np.ndarray, float], None]) -> None:
        """fn(group_id, block[n_chan, n_samp], t_first_sample) is called on every push
        (from the producer thread). Used by the data logger."""
        self._listeners.append(fn)

    def remove_listener(self, fn) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    # ------------------------------------------------------------------ producer side
    def set_t0(self, gid: str, t0: float, total_samples: int = 0) -> None:
        with self._lock:
            g = self._groups.get(gid)
            if g:
                g.t0 = t0
                g.total_samples = total_samples

    def set_group_fs(self, gid: str, fs: float) -> None:
        """Correct a group's sample rate (e.g. after DAQmx coerced the requested rate)."""
        with self._lock:
            g = self._groups.get(gid)
            if g:
                g.fs = float(fs)

    def push(self, gid: str, block: np.ndarray) -> None:
        """block shape: (n_channels, n_samples) in the group's channel order."""
        block = np.atleast_2d(block)
        with self._lock:
            g = self._groups.get(gid)
            if g is None:
                return
            t_first = g.t0 + g.total_samples / g.fs
            for name, row in zip(g.channels, block):
                self._buffers[name].extend(row)
            g.total_samples += block.shape[1]
        for fn in list(self._listeners):
            try:
                fn(gid, block, t_first)
            except Exception:  # never let a listener kill acquisition
                pass

    def clear(self) -> None:
        with self._lock:
            for b in self._buffers.values():
                b.clear()
            for g in self._groups.values():
                g.total_samples = 0

    # ------------------------------------------------------------------ consumer side
    def channels(self) -> List[str]:
        return list(self._buffers)

    def has(self, name: str) -> bool:
        return name in self._buffers

    def fs(self, name: str) -> float:
        g = self._groups.get(self._chan_group.get(name, ""))
        return g.fs if g else 0.0

    def groups(self) -> Dict[str, GroupInfo]:
        return dict(self._groups)

    def latest_time(self, name: Optional[str] = None) -> float:
        """Timestamp (epoch s) of the newest sample of a channel or of the whole hub."""
        with self._lock:
            if name is not None:
                g = self._groups.get(self._chan_group.get(name, ""))
                return g.t0 + g.total_samples / g.fs if g else 0.0
            ts = [g.t0 + g.total_samples / g.fs for g in self._groups.values() if g.total_samples]
            return max(ts) if ts else 0.0

    def window(self, name: str, seconds: float) -> np.ndarray:
        with self._lock:
            b = self._buffers.get(name)
            if b is None:
                return np.empty(0)
            fs = self.fs(name)
            return b.last(int(round(seconds * fs)))

    def last_value(self, name: str) -> float:
        with self._lock:
            b = self._buffers.get(name)
            if b is None or len(b) == 0:
                return float("nan")
            return float(b.last(1)[0])

    def samples_available(self, name: str) -> int:
        b = self._buffers.get(name)
        return len(b) if b else 0
