"""Main-thread store of indicator / model value histories for trend plots."""
from __future__ import annotations

import collections
from typing import Dict, Tuple

import numpy as np


class TrendStore:
    def __init__(self, maxlen: int = 50000):
        self.maxlen = maxlen
        self._d: Dict[Tuple[str, str], Tuple[collections.deque, collections.deque]] = {}

    def add(self, sub_id: str, key: str, t: float, v) -> None:
        k = (sub_id, key)
        if k not in self._d:
            self._d[k] = (collections.deque(maxlen=self.maxlen), collections.deque(maxlen=self.maxlen))
        ts, vs = self._d[k]
        ts.append(t)
        vs.append(np.nan if v is None else float(v))

    def get(self, sub_id: str, key: str, last: int = 0):
        k = (sub_id, key)
        if k not in self._d:
            return np.empty(0), np.empty(0)
        ts, vs = self._d[k]
        t, v = np.fromiter(ts, float, len(ts)), np.fromiter(vs, float, len(vs))
        if last:
            t, v = t[-last:], v[-last:]
        return t, v

    def time_range(self):
        """(t_min, t_max) over all stored series, or None when empty."""
        lo = [ts[0] for ts, _ in self._d.values() if len(ts)]
        hi = [ts[-1] for ts, _ in self._d.values() if len(ts)]
        return (min(lo), max(hi)) if lo else None

    def clear(self) -> None:
        self._d.clear()
