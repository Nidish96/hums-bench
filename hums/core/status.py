"""Severity levels shared by indicators, models, subcomponents and the asset."""
from __future__ import annotations

from enum import IntEnum


class Severity(IntEnum):
    UNKNOWN = 0   # no data / not evaluated yet
    NORMAL = 1
    WARNING = 2
    ALARM = 3
    FAULT = 4     # evaluation error (exception in indicator/model, sensor fault)

    @property
    def label(self) -> str:
        return {
            Severity.UNKNOWN: "No data",
            Severity.NORMAL: "Normal",
            Severity.WARNING: "Warning",
            Severity.ALARM: "Alarm",
            Severity.FAULT: "Error",
        }[self]

    @staticmethod
    def worst(items) -> "Severity":
        """Worst severity of an iterable. FAULT (evaluation errors) ranks below ALARM
        for roll-ups so a broken plug-in does not hide a genuine alarm."""
        items = list(items)
        if not items:
            return Severity.UNKNOWN
        rank = {Severity.UNKNOWN: 0, Severity.NORMAL: 1, Severity.FAULT: 2,
                Severity.WARNING: 3, Severity.ALARM: 4}
        return max(items, key=lambda s: rank[s])


def evaluate_threshold(value, warn, alarm, direction: str) -> Severity:
    """Map a scalar value onto a Severity.

    direction: "high" -> larger is worse, "low" -> smaller is worse,
               "none" -> informational only (always NORMAL).
    warn/alarm may be None to disable that level.
    """
    import math
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return Severity.UNKNOWN
    if direction == "none":
        return Severity.NORMAL
    if direction == "high":
        if alarm is not None and value >= alarm:
            return Severity.ALARM
        if warn is not None and value >= warn:
            return Severity.WARNING
        return Severity.NORMAL
    if direction == "low":
        if alarm is not None and value <= alarm:
            return Severity.ALARM
        if warn is not None and value <= warn:
            return Severity.WARNING
        return Severity.NORMAL
    return Severity.NORMAL
