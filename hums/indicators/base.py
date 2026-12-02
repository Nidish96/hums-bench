"""Indicator API.

An *indicator* turns a window of raw samples from one or more channels into a single
health number (RMS, kurtosis, temperature spread, bearing-defect amplitude...). The
framework handles windowing, thresholds, severity, trending, logging and display.

Minimal custom indicator (drop into ``plugins/my_indicators.py``)::

    from hums.indicators.base import Indicator, Param
    from hums.core.registry import register_indicator
    import numpy as np

    @register_indicator
    class PeakToPeak(Indicator):
        type_id = "my_p2p"
        name = "Peak-to-peak"
        category = "Vibration"
        params = [Param("detrend", True, kind="bool")]

        def compute(self, ctx):
            x = ctx.x                     # first selected channel
            if self.p["detrend"]:
                x = x - x.mean()
            return float(x.max() - x.min())
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from hums.core.registry import Param  # re-exported for plug-in authors

__all__ = ["Indicator", "IndicatorContext", "Param"]


@dataclass
class IndicatorContext:
    """Everything an indicator may need for one evaluation."""
    data: Dict[str, np.ndarray]      # channel name -> samples (most recent window)
    fs: Dict[str, float]             # channel name -> sample rate [Hz]
    units: Dict[str, str]            # channel name -> engineering units
    channels: List[str]              # the indicator's selected channels, in order
    t: float                         # timestamp of the newest sample (epoch seconds)
    dt: float                        # seconds since the previous evaluation
    rpm: Optional[float] = None      # shaft speed if the subcomponent has one
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def x(self) -> np.ndarray:
        """Samples of the first selected channel."""
        return self.data[self.channels[0]]

    @property
    def f(self) -> float:
        """Sample rate of the first selected channel."""
        return self.fs[self.channels[0]]

    @property
    def shaft_hz(self) -> Optional[float]:
        return self.rpm / 60.0 if self.rpm else None


class Indicator:
    #: unique identifier stored in project files – never change it once used
    type_id: str = ""
    #: display name and grouping in the "Add indicator" dialog
    name: str = ""
    category: str = "General"
    description: str = ""
    #: units of the result. "{ch}" is replaced with the first channel's units.
    unit: str = "{ch}"
    #: channel requirements
    min_channels: int = 1
    max_channels: int = 1            # use a large number for "any number"
    #: suggested sensor classes (vibration/pressure/temperature/speed) – UI hint only
    sensor_classes: tuple = ()
    #: default threshold direction ("high", "low", "none")
    default_direction: str = "high"
    params: List[Param] = []

    def __init__(self, **params):
        self.p: Dict[str, Any] = {pp.name: pp.default for pp in self.params}
        self.p.update({k: v for k, v in params.items() if k in self.p})
        self.reset()

    def reset(self) -> None:
        """Clear internal state (stateful indicators, e.g. usage counters)."""

    def compute(self, ctx: IndicatorContext) -> float:
        raise NotImplementedError

    def result_unit(self, units: Dict[str, str], channels: List[str]) -> str:
        ch = units.get(channels[0], "") if channels else ""
        return self.unit.replace("{ch}", ch)

    # state persistence for stateful (usage) indicators: survives restarts via project
    def get_state(self) -> dict:
        return {}

    def set_state(self, state: dict) -> None:
        pass
