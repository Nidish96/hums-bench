"""My indicator plug-in for HUMS Bench.

An indicator converts a window of samples from one or more channels into one number.
Save, then Tools ▸ Reload plug-ins (Ctrl+R).
"""
import numpy as np

from hums.core.registry import register_indicator
from hums.indicators.base import Indicator, IndicatorContext, Param


@register_indicator
class MyIndicator(Indicator):
    type_id = "my_indicator"                # unique & stable – stored in project files
    name = "My indicator"
    category = "Custom"                     # grouping in the "Add indicator" dialog
    description = "What it measures and why it indicates a fault."
    unit = "{ch}"                           # "{ch}" -> units of the first channel
    min_channels = 1
    max_channels = 1
    sensor_classes = ("vibration",)
    default_direction = "high"
    params = [Param("gain", 1.0, label="Gain")]

    def compute(self, ctx: IndicatorContext) -> float:
        x = ctx.x                           # samples of first channel  (ctx.data[name] for others)
        fs = ctx.f                          # sample rate               (ctx.rpm, ctx.shaft_hz, ctx.dt)
        return float(self.p["gain"] * np.sqrt(np.mean((x - x.mean()) ** 2)))
