"""Offline playback: replays a :class:`~hums.core.logger.LogFile` into the DataHub so
every tab, indicator and model works exactly as in online mode."""
from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

from .datahub import DataHub
from .logger import LogFile


class Player(QObject):
    position_changed = Signal(float)     # seconds from file start
    state_changed = Signal(bool)         # playing?
    seeked = Signal()

    def __init__(self, hub: DataHub, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.log: Optional[LogFile] = None
        self.pos = 0.0
        self.speed = 1.0
        self.buffer_s = 20.0
        self._next_idx = {}
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        self._last = 0.0

    def open(self, log: LogFile, buffer_s: float = 20.0):
        self.stop()
        self.log = log
        self.buffer_s = buffer_s
        self.hub.configure([(g["id"], g["name"], g["fs"], g["channels"], buffer_s)
                            for g in log.groups.values()])
        self.seek(min(buffer_s, log.duration) if log.duration > 0 else 0.0)

    @property
    def playing(self) -> bool:
        return self._timer.isActive()

    def play(self):
        if self.log is None:
            return
        if self.pos >= self.log.duration:
            self.seek(0.0)
        self._last = time.perf_counter()
        self._timer.start()
        self.state_changed.emit(True)

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()
            self.state_changed.emit(False)

    def seek(self, pos: float):
        """Jump: refill the buffers with the window ending at ``pos``."""
        if self.log is None:
            return
        self.pos = max(0.0, min(pos, self.log.duration))
        self.hub.clear()
        t_abs = self.log.t_start + self.pos
        for gid, g in self.log.groups.items():
            i1 = self.log.index_at(gid, t_abs)
            i0 = max(0, i1 - int(self.buffer_s * g["fs"]))
            self.hub.set_t0(gid, g["t0"], i0)
            if i1 > i0:
                self.hub.push(gid, self.log.read(gid, i0, i1))
            self._next_idx[gid] = i1
        self.seeked.emit()
        self.position_changed.emit(self.pos)

    def _tick(self):
        now = time.perf_counter()
        dt = (now - self._last) * self.speed
        self._last = now
        self.pos = min(self.pos + dt, self.log.duration)
        t_abs = self.log.t_start + self.pos
        for gid in self.log.groups:
            i1 = self.log.index_at(gid, t_abs)
            i0 = self._next_idx.get(gid, i1)
            if i1 > i0:
                # cap a single push at the buffer length (very high speeds)
                cap = int(self.buffer_s * self.log.groups[gid]["fs"])
                if i1 - i0 > cap:
                    i0 = i1 - cap
                    self.hub.set_t0(gid, self.log.groups[gid]["t0"], i0)
                self.hub.push(gid, self.log.read(gid, i0, i1))
                self._next_idx[gid] = i1
        self.position_changed.emit(self.pos)
        if self.pos >= self.log.duration:
            self.stop()
