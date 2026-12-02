"""Built-in fault/defect and usage indicators for gas-turbine style assets
(compressor, combustor, turbine, bearings, lube system)."""
from __future__ import annotations

import math

import numpy as np
from scipy import stats

from hums.core.registry import register_indicator
from hums.indicators import dsp
from hums.indicators.base import Indicator, IndicatorContext, Param


def _clean(x):
    x = np.asarray(x, float)
    return x[np.isfinite(x)]


# =============================================================================== generic
@register_indicator
class Statistic(Indicator):
    type_id = "statistic"
    name = "Statistic (mean / min / max / std)"
    category = "General"
    description = "Basic statistic of a channel over the window. Good for static pressure, temperature, speed."
    sensor_classes = ("pressure", "temperature", "speed", "other")
    params = [Param("stat", "mean", kind="choice", choices=("mean", "min", "max", "std", "median", "last"))]

    def compute(self, ctx):
        x = _clean(ctx.x)
        if len(x) == 0:
            return float("nan")
        s = self.p["stat"]
        return float({"mean": np.mean, "min": np.min, "max": np.max, "std": np.std,
                      "median": np.median, "last": lambda v: v[-1]}[s](x))


@register_indicator
class Expression(Indicator):
    type_id = "expression"
    name = "Custom expression"
    category = "General"
    description = ("Evaluate a NumPy expression. Variables: x (first channel), x0..xN, "
                   "fs, rpm, np, and helpers band_rms(x, fs, lo, hi), spectrum(x, fs). "
                   "Example: np.sqrt(np.mean(x**2)) or np.mean(x1)/np.mean(x0).")
    max_channels = 16
    unit = ""
    params = [Param("expr", "np.sqrt(np.mean(x**2))", kind="str", label="Expression"),
              Param("unit", "", kind="str", label="Result unit")]

    def result_unit(self, units, channels):
        return self.p["unit"]

    def compute(self, ctx):
        env = {"np": np, "fs": ctx.f, "rpm": ctx.rpm or 0.0, "x": _clean(ctx.x),
               "band_rms": dsp.band_rms, "spectrum": dsp.amplitude_spectrum, "math": math}
        for i, c in enumerate(ctx.channels):
            env[f"x{i}"] = _clean(ctx.data[c])
        return float(eval(self.p["expr"], {"__builtins__": {}}, env))  # noqa: S307 (user's own)


@register_indicator
class RateOfChange(Indicator):
    type_id = "rate_of_change"
    name = "Rate of change"
    category = "General"
    description = "Slope of a linear fit over the window, per minute. Detects fast temperature or pressure excursions."
    unit = "{ch}/min"
    sensor_classes = ("temperature", "pressure", "speed")
    params = [Param("absolute", True, kind="bool", label="Absolute value")]

    def compute(self, ctx):
        x = _clean(ctx.x)
        if len(x) < 4:
            return float("nan")
        t = np.arange(len(x)) / ctx.f
        slope = np.polyfit(t, x, 1)[0] * 60.0
        return float(abs(slope) if self.p["absolute"] else slope)


# =============================================================================== vibration
@register_indicator
class RMS(Indicator):
    type_id = "rms"
    name = "Overall RMS"
    category = "Vibration"
    description = "Root-mean-square, optionally band-limited. The basic overall vibration level."
    sensor_classes = ("vibration",)
    params = [Param("f_lo", 0.0, unit="Hz", label="Band low"),
              Param("f_hi", 0.0, unit="Hz", label="Band high (0 = Nyquist)")]

    def compute(self, ctx):
        x = _clean(ctx.x)
        if self.p["f_lo"] > 0 or self.p["f_hi"] > 0:
            return dsp.band_rms(x, ctx.f, self.p["f_lo"], self.p["f_hi"])
        return float(np.sqrt(np.mean((x - x.mean()) ** 2)))


@register_indicator
class VelocityRMS(Indicator):
    type_id = "velocity_rms"
    name = "Velocity RMS (ISO 10816 / 20816)"
    category = "Vibration"
    description = ("Integrates acceleration [g] to velocity and returns RMS in mm/s over 10–1000 Hz. "
                   "Compare against ISO 20816 zones (e.g. 2.8 / 7.1 mm/s for medium machines).")
    unit = "mm/s"
    sensor_classes = ("vibration",)
    params = [Param("f_lo", 10.0, unit="Hz"), Param("f_hi", 1000.0, unit="Hz"),
              Param("input_units", "g", kind="choice", choices=("g", "m/s²"))]

    def compute(self, ctx):
        x = _clean(ctx.x)
        n = len(x)
        if n < 16:
            return float("nan")
        g = 9.80665 if self.p["input_units"] == "g" else 1.0
        X = np.fft.rfft((x - x.mean()) * g)
        f = np.fft.rfftfreq(n, 1 / ctx.f)
        m = (f >= self.p["f_lo"]) & (f <= self.p["f_hi"]) & (f > 0)
        V = np.zeros_like(X)
        V[m] = X[m] / (2j * np.pi * f[m])
        v = np.fft.irfft(V, n) * 1000.0  # mm/s
        return float(np.sqrt(np.mean(v ** 2)))


@register_indicator
class Peak(Indicator):
    type_id = "peak"
    name = "Peak / Peak-to-peak"
    category = "Vibration"
    sensor_classes = ("vibration", "pressure")
    params = [Param("mode", "peak", kind="choice", choices=("peak", "peak-to-peak"))]

    def compute(self, ctx):
        x = _clean(ctx.x)
        x = x - x.mean()
        return float(np.max(np.abs(x)) if self.p["mode"] == "peak" else np.ptp(x))


@register_indicator
class CrestFactor(Indicator):
    type_id = "crest_factor"
    name = "Crest factor"
    category = "Vibration"
    description = "Peak / RMS. Rises with impulsive faults (early bearing / gear damage), then falls as damage spreads."
    unit = ""
    sensor_classes = ("vibration",)

    def compute(self, ctx):
        x = _clean(ctx.x)
        x = x - x.mean()
        r = np.sqrt(np.mean(x ** 2))
        return float(np.max(np.abs(x)) / r) if r > 0 else float("nan")


@register_indicator
class Kurtosis(Indicator):
    type_id = "kurtosis"
    name = "Kurtosis"
    category = "Vibration"
    description = "Fourth standardised moment (3 = Gaussian). Sensitive to impacts; optional band-pass around a resonance."
    unit = ""
    sensor_classes = ("vibration",)
    params = [Param("f_lo", 0.0, unit="Hz", label="Band-pass low (0 = off)"),
              Param("f_hi", 0.0, unit="Hz", label="Band-pass high")]

    def compute(self, ctx):
        x = _clean(ctx.x)
        if self.p["f_lo"] > 0 or self.p["f_hi"] > 0:
            x = dsp.bandpass(x, ctx.f, self.p["f_lo"], self.p["f_hi"])
        return float(stats.kurtosis(x, fisher=False))


@register_indicator
class OrderAmplitude(Indicator):
    type_id = "order_amplitude"
    name = "Order amplitude (1X, 2X, …)"
    category = "Vibration"
    description = ("Spectral amplitude at a multiple of shaft speed. 1X → unbalance, 2X → misalignment/"
                   "looseness, blade-pass order → blade/vane issues. Needs a speed channel or nominal RPM.")
    sensor_classes = ("vibration",)
    params = [Param("order", 1.0, label="Order"), Param("tolerance", 0.05, label="Search tolerance (orders)")]

    def compute(self, ctx):
        if not ctx.shaft_hz:
            return float("nan")
        f, a = dsp.amplitude_spectrum(ctx.x, ctx.f, avg=2)
        f0 = self.p["order"] * ctx.shaft_hz
        return dsp.peak_near(f, a, f0, self.p["tolerance"] * ctx.shaft_hz)


@register_indicator
class BandEnergy(Indicator):
    type_id = "band_energy"
    name = "Spectral band RMS"
    category = "Vibration"
    description = "RMS inside a frequency band, fixed in Hz or in shaft orders."
    sensor_classes = ("vibration", "pressure")
    params = [Param("lo", 1000.0, label="Band low"), Param("hi", 4000.0, label="Band high"),
              Param("units", "Hz", kind="choice", choices=("Hz", "orders"))]

    def compute(self, ctx):
        lo, hi = self.p["lo"], self.p["hi"]
        if self.p["units"] == "orders":
            if not ctx.shaft_hz:
                return float("nan")
            lo, hi = lo * ctx.shaft_hz, hi * ctx.shaft_hz
        return dsp.band_rms(_clean(ctx.x), ctx.f, lo, hi)


@register_indicator
class BearingDefect(Indicator):
    type_id = "bearing_defect"
    name = "Bearing defect (envelope)"
    category = "Vibration"
    description = ("Envelope-spectrum amplitude at a rolling-element bearing defect frequency "
                   "(BPFO/BPFI/BSF/FTF) computed from geometry and shaft speed. Band-pass around a "
                   "structural resonance, Hilbert envelope, then pick the peak (+ harmonics).")
    sensor_classes = ("vibration",)
    params = [Param("defect", "BPFO", kind="choice", choices=("BPFO", "BPFI", "BSF", "FTF")),
              Param("n_balls", 9, kind="int", label="Rolling elements"),
              Param("ball_d", 7.94, unit="mm", label="Ball diameter"),
              Param("pitch_d", 39.04, unit="mm", label="Pitch diameter"),
              Param("contact_deg", 0.0, unit="°", label="Contact angle"),
              Param("env_lo", 2000.0, unit="Hz", label="Envelope band low"),
              Param("env_hi", 4500.0, unit="Hz", label="Envelope band high"),
              Param("harmonics", 3, kind="int")]

    def defect_order(self) -> float:
        n, d, D = self.p["n_balls"], self.p["ball_d"], self.p["pitch_d"]
        c = math.cos(math.radians(self.p["contact_deg"]))
        r = d / D * c
        return {"BPFO": n / 2 * (1 - r), "BPFI": n / 2 * (1 + r),
                "BSF": D / (2 * d) * (1 - r * r), "FTF": 0.5 * (1 - r)}[self.p["defect"]]

    def compute(self, ctx):
        if not ctx.shaft_hz:
            return float("nan")
        from scipy.signal import hilbert
        x = dsp.bandpass(_clean(ctx.x), ctx.f, self.p["env_lo"], self.p["env_hi"])
        env = np.abs(hilbert(x))
        f, a = dsp.amplitude_spectrum(env, ctx.f, avg=1)
        f0 = self.defect_order() * ctx.shaft_hz
        tol = max(0.02 * f0, 2 * (f[1] - f[0]) if len(f) > 1 else 1.0)
        return float(np.nansum([dsp.peak_near(f, a, k * f0, tol)
                                for k in range(1, int(self.p["harmonics"]) + 1)]))


@register_indicator
class DominantFrequency(Indicator):
    type_id = "dominant_frequency"
    name = "Dominant frequency"
    category = "Vibration"
    description = "Frequency of the largest spectral peak in a band – tracks shifting modes or acoustic tones."
    unit = "Hz"
    default_direction = "none"
    sensor_classes = ("vibration", "pressure")
    params = [Param("lo", 5.0, unit="Hz"), Param("hi", 0.0, unit="Hz", label="High (0 = Nyquist)")]

    def compute(self, ctx):
        f, a = dsp.amplitude_spectrum(ctx.x, ctx.f, avg=2)
        hi = self.p["hi"] or f[-1]
        m = (f >= self.p["lo"]) & (f <= hi)
        return float(f[m][np.argmax(a[m])]) if m.any() else float("nan")


# =============================================================================== pressure / combustion / compressor
@register_indicator
class CombustionDynamics(Indicator):
    type_id = "combustion_dynamics"
    name = "Combustion dynamics (tone amplitude)"
    category = "Combustion"
    description = ("Peak amplitude of dynamic pressure in a band (e.g. 50–500 Hz). Growth indicates "
                   "thermo-acoustic instability (humming / screech) that damages liners and transition pieces.")
    sensor_classes = ("pressure",)
    params = [Param("lo", 50.0, unit="Hz"), Param("hi", 500.0, unit="Hz"),
              Param("measure", "peak", kind="choice", choices=("peak", "band rms"))]

    def compute(self, ctx):
        if self.p["measure"] == "band rms":
            return dsp.band_rms(_clean(ctx.x), ctx.f, self.p["lo"], self.p["hi"])
        f, a = dsp.amplitude_spectrum(ctx.x, ctx.f, avg=4)
        m = (f >= self.p["lo"]) & (f <= self.p["hi"])
        return float(a[m].max()) if m.any() else float("nan")


@register_indicator
class PressureRatio(Indicator):
    type_id = "pressure_ratio"
    name = "Pressure ratio (ch2 / ch1)"
    category = "Compressor"
    description = "Mean outlet / mean inlet pressure (absolute). A drop at constant speed indicates fouling or blade damage."
    unit = ""
    min_channels = max_channels = 2
    default_direction = "low"
    sensor_classes = ("pressure",)
    params = [Param("atm_offset", 0.0, label="Add to both (gauge→abs)", unit="ch units")]

    def compute(self, ctx):
        p1 = np.nanmean(ctx.data[ctx.channels[0]]) + self.p["atm_offset"]
        p2 = np.nanmean(ctx.data[ctx.channels[1]]) + self.p["atm_offset"]
        return float(p2 / p1) if p1 else float("nan")


@register_indicator
class SurgeMargin(Indicator):
    type_id = "pressure_fluctuation"
    name = "Pressure fluctuation (surge/stall precursor)"
    category = "Compressor"
    description = "Std-dev of (band-limited) static pressure as % of mean. Large low-frequency oscillation ⇒ rotating stall / surge."
    unit = "%"
    sensor_classes = ("pressure",)
    params = [Param("f_hi", 20.0, unit="Hz", label="Low-pass (0 = off)")]

    def compute(self, ctx):
        x = _clean(ctx.x)
        m = np.mean(x)
        if self.p["f_hi"] > 0 and ctx.f > 2.5 * self.p["f_hi"] and len(x) > 32:
            x = dsp.bandpass(x, ctx.f, 0, self.p["f_hi"])
        return float(100 * np.std(x) / abs(m)) if m else float("nan")


@register_indicator
class IsentropicEfficiency(Indicator):
    type_id = "compressor_efficiency"
    name = "Compressor isentropic efficiency"
    category = "Compressor"
    description = "η = (PR^((γ−1)/γ) − 1)/(T2/T1 − 1). Channels: P1, P2, T1, T2 (absolute pressure, °C or K)."
    unit = "%"
    min_channels = max_channels = 4
    default_direction = "low"
    params = [Param("gamma", 1.4), Param("temp_units", "°C", kind="choice", choices=("°C", "K")),
              Param("atm_offset", 0.0, label="Pressure offset (gauge→abs)")]

    def compute(self, ctx):
        c = ctx.channels
        p1, p2 = (np.nanmean(ctx.data[c[i]]) + self.p["atm_offset"] for i in (0, 1))
        t1, t2 = (np.nanmean(ctx.data[c[i]]) for i in (2, 3))
        if self.p["temp_units"] == "°C":
            t1, t2 = t1 + 273.15, t2 + 273.15
        g = self.p["gamma"]
        if p1 <= 0 or t1 <= 0 or t2 <= t1:
            return float("nan")
        return float(100 * ((p2 / p1) ** ((g - 1) / g) - 1) / (t2 / t1 - 1))


# =============================================================================== temperature
@register_indicator
class TemperatureSpread(Indicator):
    type_id = "temperature_spread"
    name = "Temperature spread (max − min)"
    category = "Temperature"
    description = ("Spread across a set of thermocouples, e.g. exhaust-gas temperature (EGT) spread. "
                   "A growing spread points to a blocked fuel nozzle, combustor liner crack or hot-section damage.")
    max_channels = 64
    min_channels = 2
    sensor_classes = ("temperature",)

    def compute(self, ctx):
        m = [np.nanmean(ctx.data[c]) for c in ctx.channels]
        return float(np.nanmax(m) - np.nanmin(m))


@register_indicator
class TemperatureDeviation(Indicator):
    type_id = "temperature_deviation"
    name = "Max deviation from average"
    category = "Temperature"
    description = "Largest |Tᵢ − mean(T)| across channels; isolates a single bad can / burner."
    max_channels = 64
    min_channels = 2
    sensor_classes = ("temperature",)

    def compute(self, ctx):
        m = np.array([np.nanmean(ctx.data[c]) for c in ctx.channels])
        return float(np.nanmax(np.abs(m - np.nanmean(m))))


# =============================================================================== usage
class _Usage(Indicator):
    category = "Usage"
    default_direction = "none"

    def get_state(self):
        return dict(self.__dict__.get("_state", {}))

    def set_state(self, state):
        self._state.update(state or {})


@register_indicator
class OperatingHours(_Usage):
    type_id = "operating_hours"
    name = "Operating hours"
    description = "Accumulates time while the channel's mean is above a threshold (e.g. speed > 1000 rpm). Persisted in the project."
    unit = "h"
    params = [Param("threshold", 1000.0, label="Running when mean >")]

    def reset(self):
        self._state = {"hours": 0.0}

    def compute(self, ctx):
        if np.nanmean(ctx.x) > self.p["threshold"]:
            self._state["hours"] += ctx.dt / 3600.0
        return self._state["hours"]


@register_indicator
class ExceedanceTime(_Usage):
    type_id = "exceedance_time"
    name = "Time above limit"
    description = "Accumulated seconds a channel spends above a limit (over-temperature, over-speed exposure)."
    unit = "s"
    params = [Param("limit", 600.0)]

    def reset(self):
        self._state = {"seconds": 0.0}

    def compute(self, ctx):
        x = _clean(ctx.x)
        if len(x):
            n_new = min(len(x), int(round(ctx.dt * ctx.f)) or len(x))
            frac = np.mean(x[-n_new:] > self.p["limit"])
            self._state["seconds"] += frac * ctx.dt
        return self._state["seconds"]


@register_indicator
class CycleCount(_Usage):
    type_id = "cycle_count"
    name = "Cycle counter"
    description = "Counts start/stop (or load) cycles: rising crossings of 'high' after having been below 'low' (hysteresis). Drives LCF life usage."
    unit = "cycles"
    params = [Param("low", 500.0), Param("high", 5000.0)]

    def reset(self):
        self._state = {"count": 0, "armed": True}

    def compute(self, ctx):
        x = _clean(ctx.x)
        n_new = min(len(x), int(round(ctx.dt * ctx.f)) or len(x))
        for v in x[-n_new:][:: max(1, n_new // 200)]:
            if self._state["armed"] and v > self.p["high"]:
                self._state["count"] += 1
                self._state["armed"] = False
            elif v < self.p["low"]:
                self._state["armed"] = True
        return float(self._state["count"])
