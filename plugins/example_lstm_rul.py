"""Example: hooking a PyTorch LSTM Remaining-Useful-Life estimator into HUMS Bench.

How it works
------------
1. In the GUI: open a subcomponent tab ▸ "+ Model" ▸ pick "LSTM RUL (PyTorch)".
2. Tick the health indicators the network was trained on under "Indicator feature
   inputs" (e.g. "Brg2 velocity", "Brg2 kurtosis", "Brg2 BPFO") – in the SAME ORDER as
   your training features – and set "Feature history length" to your sequence length.
3. Point "Weights file" to your ``.pt`` state_dict (or a TorchScript ``.ts`` file) and fill in
   the normalisation statistics used during training.

If PyTorch or the weights file is missing, the model card shows a clear error but the
rest of the application keeps running. With ``weights`` empty the network runs with
random weights so you can test the plumbing end-to-end.
"""
from __future__ import annotations

import json

import numpy as np

from hums.core.registry import register_model
from hums.models.base import ModelInputs, ModelOutput, ModelPlugin, Param


def _build_net(n_features: int, hidden: int, layers: int):
    import torch.nn as nn

    class LSTMRUL(nn.Module):
        """Many-to-one LSTM: [batch, time, features] -> RUL (and optional log-variance)."""

        def __init__(self):
            super().__init__()
            self.lstm = nn.LSTM(n_features, hidden, num_layers=layers, batch_first=True)
            self.head = nn.Sequential(nn.Linear(hidden, 32), nn.ReLU(), nn.Linear(32, 2))

        def forward(self, x):
            y, _ = self.lstm(x)
            out = self.head(y[:, -1])
            return out[:, 0], out[:, 1]        # mean RUL, log-variance

    return LSTMRUL()


@register_model
class LSTMRUL(ModelPlugin):
    type_id = "example_lstm_rul"            # never change once used in saved projects
    name = "LSTM RUL (PyTorch)"
    kind = "rul"
    inputs = "features"
    unit = "h"
    default_direction = "low"
    description = ("Sequence-to-one LSTM on the history of selected health indicators. "
                   "Loads a state_dict (.pt) or TorchScript (.ts). Template for your own prognostic models.")
    params = [
        Param("weights", "", kind="file", label="Weights file (.pt / .ts)"),
        Param("hidden", 64, kind="int", label="Hidden units"),
        Param("layers", 2, kind="int", label="LSTM layers"),
        Param("feature_mean", "[]", kind="str", label="Feature means (JSON list)"),
        Param("feature_std", "[]", kind="str", label="Feature stds (JSON list)"),
        Param("rul_scale", 1000.0, label="RUL de-normalisation factor", unit="h"),
        Param("device", "cpu", kind="choice", choices=("cpu", "cuda")),
    ]

    def load(self):
        try:
            import torch
        except ImportError as exc:
            raise RuntimeError("PyTorch is not installed: pip install torch") from exc
        self.torch = torch
        self.net = None            # built lazily once we know n_features
        self.mu = np.array(json.loads(self.p["feature_mean"] or "[]"), float)
        self.sd = np.array(json.loads(self.p["feature_std"] or "[]"), float)

    def _ensure_net(self, n_features: int):
        if self.net is not None:
            return
        torch = self.torch
        w = self.p["weights"]
        if w.endswith(".ts"):
            self.net = torch.jit.load(w, map_location=self.p["device"])
        else:
            self.net = _build_net(n_features, self.p["hidden"], self.p["layers"])
            if w:
                self.net.load_state_dict(torch.load(w, map_location=self.p["device"]))
        self.net.to(self.p["device"]).eval()

    def predict(self, inp: ModelInputs) -> ModelOutput:
        X = inp.feature_matrix()                          # [time, n_features]
        if X.size == 0:
            return ModelOutput(message="Select indicator features")
        X = X[np.all(np.isfinite(X), axis=1)]
        if len(X) < 5:
            return ModelOutput(message=f"Collecting history ({len(X)} samples)")
        if self.mu.size == X.shape[1]:
            X = (X - self.mu) / np.where(self.sd > 0, self.sd, 1.0)
        self._ensure_net(X.shape[1])
        torch = self.torch
        with torch.no_grad():
            x = torch.as_tensor(X[None], dtype=torch.float32, device=self.p["device"])
            mean, logvar = self.net(x)
        rul = float(mean.item()) * self.p["rul_scale"]
        sd = float(np.exp(0.5 * logvar.item())) * self.p["rul_scale"]
        rul = max(rul, 0.0)
        msg = "" if self.p["weights"] else "⚠ untrained (no weights file) – demo output"
        return ModelOutput(value=rul, unit="h", lower=max(rul - 1.64 * sd, 0), upper=rul + 1.64 * sd, message=msg)

    def unload(self):
        self.net = None
