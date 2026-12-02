"""Model plug-in API – hook your own classifiers, anomaly detectors and RUL estimators
(LSTM, CNN, transformers, ONNX, scikit-learn, ...) into HUMS Bench.

The framework calls :meth:`ModelPlugin.load` once (in the analysis thread) and then
:meth:`ModelPlugin.predict` every ``update_s`` seconds with a :class:`ModelInputs`
bundle containing

* ``raw``      – the last ``window_s`` seconds of each selected *channel*
                 (``dict name -> 1-D np.ndarray``) plus their sample rates, and
* ``features`` – the last ``history_len`` values of each selected *indicator* of the same
                 subcomponent (``dict label -> 1-D np.ndarray``) with timestamps.

Return a :class:`ModelOutput`. The GUI renders it according to ``kind``:

=============  ===========================================================
kind           what the GUI shows
=============  ===========================================================
"classifier"   predicted label + per-class probability bars
"rul"          remaining useful life value (+ uncertainty band) and trend
"anomaly"      anomaly score (+ trend)
"regressor"    any scalar (+ trend)
=============  ===========================================================

Severity: if the output sets ``severity`` explicitly it is used; otherwise the scalar
``value`` is compared with the warn/alarm thresholds configured in the GUI. For
classifiers, labels listed in the ``alarm_labels`` / ``warn_labels`` params map to
severities automatically.

See ``docs/MODEL_INTEGRATION.md`` and ``plugins/example_lstm_rul.py`` for full examples.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from hums.core.registry import Param
from hums.core.status import Severity

__all__ = ["ModelPlugin", "ModelInputs", "ModelOutput", "Param", "Severity"]


@dataclass
class ModelInputs:
    raw: Dict[str, np.ndarray]            # channel -> samples (last window_s seconds)
    fs: Dict[str, float]                  # channel -> sample rate
    features: Dict[str, np.ndarray]       # indicator label -> history (oldest..newest)
    feature_times: np.ndarray             # timestamps of the feature history (epoch s)
    t: float                              # current data time (epoch s)
    rpm: Optional[float] = None

    def feature_matrix(self, labels: Optional[List[str]] = None) -> np.ndarray:
        """Stack feature histories into ``[time, n_features]`` (NaN-padded at the start
        when histories are shorter) – the usual LSTM input layout."""
        labels = labels or list(self.features)
        n = max((len(self.features[k]) for k in labels), default=0)
        out = np.full((n, len(labels)), np.nan)
        for j, k in enumerate(labels):
            v = self.features[k]
            if len(v):
                out[n - len(v):, j] = v
        return out

    def raw_matrix(self, channels: Optional[List[str]] = None) -> np.ndarray:
        """Stack raw windows into ``[n_channels, samples]`` (trimmed to the shortest)."""
        channels = channels or list(self.raw)
        n = min((len(self.raw[c]) for c in channels), default=0)
        return np.vstack([self.raw[c][-n:] for c in channels]) if n else np.empty((0, 0))


@dataclass
class ModelOutput:
    value: Optional[float] = None         # main scalar (RUL, anomaly score, P(fault)...)
    unit: str = ""
    label: Optional[str] = None           # predicted class for classifiers
    probabilities: Dict[str, float] = field(default_factory=dict)
    lower: Optional[float] = None         # uncertainty band (e.g. RUL 5th/95th percentile)
    upper: Optional[float] = None
    severity: Optional[Severity] = None   # override threshold-based severity
    message: str = ""                     # free text shown in the UI / event log
    extra: Dict[str, Any] = field(default_factory=dict)


class ModelPlugin:
    #: unique id stored in project files
    type_id: str = ""
    name: str = ""
    kind: str = "regressor"               # classifier | rul | anomaly | regressor
    description: str = ""
    unit: str = ""
    #: what the model needs: "raw", "features" or "both" (UI hint – shows the right pickers)
    inputs: str = "features"
    default_direction: str = "high"       # threshold direction on ``value``
    params: List[Param] = []

    def __init__(self, **params):
        self.p: Dict[str, Any] = {pp.name: pp.default for pp in self.params}
        self.p.update({k: v for k, v in params.items() if k in self.p})
        self.loaded = False

    def load(self) -> None:
        """Load weights / sessions. Called once, in the analysis thread, before the first
        predict(). Raise an exception with a helpful message if something is missing."""

    def predict(self, inputs: ModelInputs) -> ModelOutput:
        raise NotImplementedError

    def unload(self) -> None:
        """Free resources (GPU memory etc.) when the model is removed or the app closes."""
