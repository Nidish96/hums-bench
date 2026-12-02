"""Bearing and gear condition indicators.

Bearings and gear stages are defined once per subcomponent (tab ▸ *Kinematics*) and
referenced by name here, so geometry, tooth counts and shaft ratios live in one place.
"""
from __future__ import annotations

import numpy as np
from scipy import stats
from scipy.signal import hilbert

from hums.core import machinery as mach
from hums.core.config import BearingConfig
from hums.core.registry import register_indicator
from hums.indicators import dsp
from hums.indicators.base import Indicator, IndicatorContext, Param


def _clean(x):
    x = np.asarray(x, float)
    return x[np.isfinite(x)]


def _sub(ctx):
    return ctx.extra.get("sub") if ctx.extra else None


def _default_env_band(fs):
    return 0.2 * fs, 0.44 * fs


# =============================================================================== bearings
@register_indicator
class BearingDefect(Indicator):
    type_id = "bearing_defect"
    name = "Bearing defect amplitude (envelope)"
    category = "Bearings"
    description = ("Envelope-spectrum amplitude at a rolling-element bearing defect frequency "
                   "(BPFO outer race, BPFI inner race, BSF ball, FTF cage). The signal is band-passed "
                   "around a structural resonance excited by the impacts, demodulated (Hilbert envelope), "
                   "and the peaks at the defect frequency and its harmonics are summed. Select a bearing "
                   "from the subcomponent's Kinematics, or enter geometry manually.")
    sensor_classes = ("vibration",)
    params = [Param("bearing", "", kind="ref:bearing", label="Bearing (from Kinematics)",
                    help="Leave empty to use the manual geometry below"),
              Param("defect", "BPFO", kind="choice", choices=("BPFO", "BPFI", "BSF", "FTF")),
              Param("env_lo", 0.0, unit="Hz", label="Envelope band low (0 = auto)"),
              Param("env_hi", 0.0, unit="Hz", label="Envelope band high (0 = auto)"),
              Param("harmonics", 3, kind="int"),
              Param("n_balls", 9, kind="int", label="Manual: rolling elements"),
              Param("ball_d", 7.94, unit="mm", label="Manual: ball diameter"),
              Param("pitch_d", 39.04, unit="mm", label="Manual: pitch diameter"),
              Param("contact_deg", 0.0, unit="°", label="Manual: contact angle")]

    def _bearing(self, ctx) -> BearingConfig:
        sub = _sub(ctx)
        if self.p["bearing"] and sub is not None:
            b = mach.find_bearing(sub, self.p["bearing"])
            if b is None:
                raise ValueError(f"bearing '{self.p['bearing']}' not defined in Kinematics")
            return b
        return BearingConfig(n_balls=int(self.p["n_balls"]), ball_d=self.p["ball_d"],
                             pitch_d=self.p["pitch_d"], contact_deg=self.p["contact_deg"])

    def defect_order(self, ctx=None) -> float:
        b = self._bearing(ctx) if ctx is not None else BearingConfig(
            n_balls=int(self.p["n_balls"]), ball_d=self.p["ball_d"], pitch_d=self.p["pitch_d"],
            contact_deg=self.p["contact_deg"])
        return mach.bearing_orders(b)[self.p["defect"]]

    def compute(self, ctx):
        if not ctx.shaft_hz:
            return float("nan")
        b = self._bearing(ctx)
        f0 = mach.bearing_orders(b)[self.p["defect"]] * ctx.shaft_hz * b.shaft_ratio
        lo, hi = self.p["env_lo"], self.p["env_hi"]
        if lo <= 0 or hi <= 0:
            lo, hi = _default_env_band(ctx.f)
        x = dsp.bandpass(_clean(ctx.x), ctx.f, lo, hi)
        env = np.abs(hilbert(x))
        f, a = dsp.amplitude_spectrum(env, ctx.f, avg=1)
        tol = max(0.02 * f0, 2 * (f[1] - f[0]) if len(f) > 1 else 1.0)
        return float(np.nansum([dsp.peak_near(f, a, k * f0, tol)
                                for k in range(1, int(self.p["harmonics"]) + 1)]))


@register_indicator
class EnvelopeRMS(Indicator):
    type_id = "envelope_rms"
    name = "Envelope RMS (bearing condition)"
    category = "Bearings"
    description = ("RMS of the demodulated high-frequency band (acceleration enveloping / 'gE'). An overall "
                   "bearing-condition level that rises with any impacting defect or lubrication problem, "
                   "independent of geometry.")
    sensor_classes = ("vibration",)
    params = [Param("env_lo", 0.0, unit="Hz", label="Band low (0 = auto)"),
              Param("env_hi", 0.0, unit="Hz", label="Band high (0 = auto)")]

    def compute(self, ctx):
        lo, hi = self.p["env_lo"], self.p["env_hi"]
        if lo <= 0 or hi <= 0:
            lo, hi = _default_env_band(ctx.f)
        env = np.abs(hilbert(dsp.bandpass(_clean(ctx.x), ctx.f, lo, hi)))
        return float(np.sqrt(np.mean((env - env.mean()) ** 2)))


# =============================================================================== gears
class _GearIndicator(Indicator):
    category = "Gears"
    sensor_classes = ("vibration",)

    def _gear(self, ctx):
        sub = _sub(ctx)
        g = mach.find_gear(sub, self.p["gear"]) if (sub is not None and self.p["gear"]) else None
        if g is None and sub is not None and sub.gears and not self.p["gear"]:
            g = sub.gears[0]
        if g is None:
            raise ValueError("define a gear stage in the subcomponent's Kinematics and select it")
        if not ctx.shaft_hz:
            raise ValueError("needs shaft speed (speed channel or nominal rpm)")
        return g, mach.gear_info(g, ctx.shaft_hz)

    @staticmethod
    def _spectrum(ctx):
        return dsp.amplitude_spectrum(ctx.x, ctx.f, avg=2)

    @staticmethod
    def _tol(f, f0):
        df = f[1] - f[0] if len(f) > 1 else 1.0
        return max(2.5 * df, 0.003 * f0)


@register_indicator
class GearMeshAmplitude(_GearIndicator):
    type_id = "gear_mesh_amplitude"
    name = "Gear mesh amplitude (k×GMF)"
    description = ("Spectral amplitude at the k-th harmonic of the gear-mesh frequency GMF = z_in·f_in. "
                   "Rises with uniform wear, misalignment or load changes. Trend against a healthy baseline.")
    params = [Param("gear", "", kind="ref:gear", label="Gear stage (from Kinematics)"),
              Param("harmonic", 1, kind="int", minimum=1, maximum=10)]

    def compute(self, ctx):
        _, gi = self._gear(ctx)
        f0 = self.p["harmonic"] * gi["GMF"]
        if f0 >= ctx.f / 2:
            raise ValueError(f"{f0:.0f} Hz is above Nyquist ({ctx.f / 2:.0f} Hz) – raise the sample rate")
        f, a = self._spectrum(ctx)
        return dsp.peak_near(f, a, f0, self._tol(f, f0))


@register_indicator
class SidebandEnergyRatio(_GearIndicator):
    type_id = "gear_ser"
    name = "Sideband energy ratio (SER)"
    unit = ""
    description = ("Sum of the first N sideband amplitudes around GMF (spaced by the chosen shaft speed) "
                   "divided by the GMF amplitude. Local tooth damage (crack, spall, chipped tooth) "
                   "amplitude-modulates the mesh once per revolution of the damaged gear and lifts the "
                   "sidebands. A healthy mesh typically gives SER well below 1.")
    params = [Param("gear", "", kind="ref:gear", label="Gear stage (from Kinematics)"),
              Param("shaft", "input", kind="choice", choices=("input", "output"),
                    label="Sideband spacing (shaft of suspected gear)"),
              Param("n_sidebands", 3, kind="int", minimum=1, maximum=10),
              Param("harmonic", 1, kind="int", minimum=1, maximum=5, label="GMF harmonic")]

    def compute(self, ctx):
        _, gi = self._gear(ctx)
        gmf = self.p["harmonic"] * gi["GMF"]
        fs_ = gi["f_in"] if self.p["shaft"] == "input" else gi["f_out"]
        f, a = self._spectrum(ctx)
        tol = min(self._tol(f, gmf), 0.3 * fs_)
        a0 = dsp.peak_near(f, a, gmf, tol)
        sb = [dsp.peak_near(f, a, gmf + s * m * fs_, tol)
              for m in range(1, int(self.p["n_sidebands"]) + 1) for s in (-1, 1)]
        return float(np.nansum(sb) / a0) if a0 > 0 else float("nan")


@register_indicator
class FM0(_GearIndicator):
    type_id = "gear_fm0"
    name = "FM0 (peak-to-peak / mesh harmonics)"
    unit = ""
    description = ("Peak-to-peak of the signal divided by the sum of the GMF harmonic amplitudes. Detects major "
                   "faults (heavy wear, broken tooth) that raise the peak-to-peak without raising the mesh.")
    params = [Param("gear", "", kind="ref:gear", label="Gear stage (from Kinematics)"),
              Param("n_harmonics", 3, kind="int", minimum=1, maximum=10)]

    def compute(self, ctx):
        _, gi = self._gear(ctx)
        x = _clean(ctx.x)
        f, a = self._spectrum(ctx)
        amps = [dsp.peak_near(f, a, k * gi["GMF"], self._tol(f, k * gi["GMF"]))
                for k in range(1, int(self.p["n_harmonics"]) + 1) if k * gi["GMF"] < ctx.f / 2]
        s = np.nansum(amps)
        return float(np.ptp(x) / s) if s > 0 else float("nan")


@register_indicator
class ResidualKurtosis(_GearIndicator):
    type_id = "gear_residual_kurtosis"
    name = "Residual kurtosis (FM4-type)"
    unit = ""
    description = ("Kurtosis of the residual signal after removing the shaft harmonics, the GMF harmonics and "
                   "their first sidebands in the frequency domain. A healthy gear leaves Gaussian-like noise "
                   "(≈3); a localised tooth defect leaves impulses (>3). Approximates FM4 without a "
                   "once-per-rev tachometer for time-synchronous averaging.")
    params = [Param("gear", "", kind="ref:gear", label="Gear stage (from Kinematics)"),
              Param("n_harmonics", 3, kind="int", minimum=1, maximum=10),
              Param("n_sidebands", 1, kind="int", minimum=0, maximum=5)]

    def compute(self, ctx):
        _, gi = self._gear(ctx)
        x = _clean(ctx.x)
        x = x - x.mean()
        n = len(x)
        X = np.fft.rfft(x)
        f = np.fft.rfftfreq(n, 1 / ctx.f)
        df = f[1] - f[0]
        remove = []
        for fsh in (gi["f_in"], gi["f_out"]):
            remove += [k * fsh for k in range(1, 6)]
        for k in range(1, int(self.p["n_harmonics"]) + 1):
            g = k * gi["GMF"]
            remove += [g + m * gi["f_in"] for m in range(-int(self.p["n_sidebands"]), int(self.p["n_sidebands"]) + 1)]
            remove += [g + m * gi["f_out"] for m in range(-int(self.p["n_sidebands"]), int(self.p["n_sidebands"]) + 1)]
        for fr in remove:
            # notch width covers speed drift within the window (0.5 %) and leakage (3 bins)
            X[np.abs(f - fr) <= max(3 * df, 0.005 * fr, 1.0)] = 0
        r = np.fft.irfft(X, n)
        k = n // 10                      # discard edge transients caused by notching
        return float(stats.kurtosis(r[k:n - k], fisher=False))
