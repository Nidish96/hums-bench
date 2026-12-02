"""Built-in demonstration models (NumPy only, work out of the box).

They are deliberately simple but *useful*: an exponential-degradation RUL estimator
and a rule-based spectral fault classifier. Use them as templates for your own models.
"""
from __future__ import annotations

import numpy as np

from hums.core.registry import register_model
from hums.indicators import dsp
from hums.models.base import ModelInputs, ModelOutput, ModelPlugin, Param, Severity


@register_model
class ExponentialRUL(ModelPlugin):
    type_id = "demo_rul_exponential"
    name = "RUL – exponential degradation fit"
    kind = "rul"
    inputs = "features"
    unit = "h"
    default_direction = "low"
    description = ("Fits y = a + b·exp(c·t) (log-linear on the first selected health indicator) "
                   "and extrapolates to the failure threshold. Returns RUL with a ±1σ band. "
                   "Classic baseline for prognostics; replace with your LSTM.")
    params = [Param("failure_threshold", 1.0, label="Failure threshold (indicator units)"),
              Param("min_points", 10, kind="int", label="Minimum history points"),
              Param("max_rul_h", 5000.0, label="Cap RUL at", unit="h"),
              Param("min_t_stat", 4.0, label="Min. trend significance (t-stat)"),
              Param("time_scale", 1.0, label="Time acceleration (demo)",
                    help="Multiply elapsed time – use >1 to see RUL move in a short demo")]

    def predict(self, inp: ModelInputs) -> ModelOutput:
        if not inp.features:
            return ModelOutput(message="Select a health indicator as feature")
        y = list(inp.features.values())[0]
        t = inp.feature_times
        m = np.isfinite(y) & np.isfinite(t)
        y, t = y[m], t[m]
        cap = self.p["max_rul_h"]
        if len(y) < self.p["min_points"]:
            return ModelOutput(message=f"Collecting history ({len(y)}/{self.p['min_points']})")
        thr = self.p["failure_threshold"]
        if y[-1] >= thr:
            return ModelOutput(value=0.0, unit="h", lower=0.0, upper=0.0, message="Threshold exceeded")
        th = (t - t[0]) / 3600.0 * self.p["time_scale"]
        base = np.min(y) * 0.95
        ly = np.log(np.maximum(y - base, 1e-12))
        A = np.vstack([np.ones_like(th), th]).T
        coef, res, *_ = np.linalg.lstsq(A, ly, rcond=None)
        c = coef[1]
        sigma = np.std(ly - A @ coef)
        # significance of the growth rate (t-statistic of the slope) – noise must not look like wear
        se = sigma / max(np.sqrt(np.sum((th - th.mean()) ** 2)), 1e-12)
        if c <= 1e-9 or c / max(se, 1e-12) < self.p["min_t_stat"]:
            return ModelOutput(value=cap, unit="h", lower=cap, upper=cap, message="No significant degradation trend")
        t_fail = (np.log(thr - base) - coef[0]) / c
        rul = float(np.clip(t_fail - th[-1], 0, cap))
        spread = float(np.clip(sigma / c, 0, cap))
        return ModelOutput(value=rul, unit="h", lower=max(rul - spread, 0.0),
                           upper=min(rul + spread, cap), message=f"growth rate {c:.3g}/h")


@register_model
class SpectralFaultClassifier(ModelPlugin):
    type_id = "demo_spectral_classifier"
    name = "Fault classifier – spectral rules"
    kind = "classifier"
    inputs = "raw"
    unit = ""
    description = ("Rule/score-based classifier for rotating machinery using 1X, 2X and high-frequency "
                   "energy of the first selected vibration channel. Outputs softmax probabilities over "
                   "Healthy / Unbalance / Misalignment / Bearing defect. Template for CNN/LSTM classifiers.")
    params = [Param("baseline_1x", 0.5, label="Healthy 1X amplitude", unit="g"),
              Param("hf_lo", 2000.0, label="HF band low", unit="Hz"),
              Param("hf_hi", 4500.0, label="HF band high", unit="Hz"),
              Param("baseline_hf", 0.05, label="Healthy HF rms", unit="g"),
              Param("warn_labels", "Unbalance,Misalignment", kind="str"),
              Param("alarm_labels", "Bearing defect", kind="str"),
              Param("min_confidence", 0.6, label="Min. confidence for warning/alarm")]

    CLASSES = ("Healthy", "Unbalance", "Misalignment", "Bearing defect")

    def predict(self, inp: ModelInputs) -> ModelOutput:
        if not inp.raw or not inp.rpm:
            return ModelOutput(message="Needs a vibration channel and shaft speed")
        ch = next(iter(inp.raw))
        x, fs = inp.raw[ch], inp.fs[ch]
        f, a = dsp.amplitude_spectrum(x, fs, avg=2)
        f1 = inp.rpm / 60.0
        a1 = dsp.peak_near(f, a, f1, 0.05 * f1)
        a2 = dsp.peak_near(f, a, 2 * f1, 0.05 * f1)
        hf = dsp.band_rms(x, fs, self.p["hf_lo"], self.p["hf_hi"])
        if not all(np.isfinite([a1, a2, hf])):
            return ModelOutput(message="Waiting for enough data around 1X / 2X")
        r1 = a1 / self.p["baseline_1x"]
        rhf = hf / self.p["baseline_hf"]
        logits = np.array([
            2.0 - 1.5 * max(r1 - 1, 0) - 1.5 * max(rhf - 1.5, 0),
            2.5 * (r1 - 1.6),
            4.0 * (a2 / max(a1, 1e-9) - 0.8),
            1.5 * (rhf - 3.0),
        ])
        p = np.exp(logits - logits.max())
        p /= p.sum()
        i = int(np.argmax(p))
        label = self.CLASSES[i]
        sev = Severity.NORMAL
        if p[i] >= self.p["min_confidence"]:
            if label in [s.strip() for s in self.p["alarm_labels"].split(",")]:
                sev = Severity.ALARM
            elif label in [s.strip() for s in self.p["warn_labels"].split(",")]:
                sev = Severity.WARNING
        return ModelOutput(value=float(1 - p[0]), label=label,
                           probabilities=dict(zip(self.CLASSES, map(float, p))), severity=sev,
                           message=f"{label} ({100 * p[i]:.0f}%)")


@register_model
class ZScoreAnomaly(ModelPlugin):
    type_id = "demo_zscore_anomaly"
    name = "Anomaly – multivariate z-score"
    kind = "anomaly"
    inputs = "features"
    description = ("Learns mean/std of the selected indicators during the first N evaluations "
                   "(baseline), then reports the RMS z-score. Simple stand-in for an autoencoder.")
    params = [Param("baseline_points", 30, kind="int")]

    def load(self):
        self._mu = None
        self._sd = None

    def predict(self, inp: ModelInputs) -> ModelOutput:
        X = inp.feature_matrix()
        if X.size == 0:
            return ModelOutput(message="Select indicator features")
        X = X[np.all(np.isfinite(X), axis=1)]
        nb = self.p["baseline_points"]
        if self._mu is None:
            if len(X) < nb:
                return ModelOutput(message=f"Learning baseline ({len(X)}/{nb})")
            self._mu = X[:nb].mean(0)
            self._sd = X[:nb].std(0) + 1e-9
        z = (X[-1] - self._mu) / self._sd
        return ModelOutput(value=float(np.sqrt(np.mean(z ** 2))), unit="σ")
