"""Example: a fault classifier exported to ONNX (from PyTorch, TensorFlow/Keras, sklearn...).

ONNX is the most portable way to bring a trained network into HUMS Bench: no training
framework is needed at runtime, only ``pip install onnxruntime``.

The model here takes the raw vibration window of the selected channels, reshaped to
``[1, n_channels, n_samples]`` (typical 1-D CNN / LSTM layout), and returns class logits.
"""
from __future__ import annotations

import numpy as np

from hums.core.registry import register_model
from hums.models.base import ModelInputs, ModelOutput, ModelPlugin, Param, Severity


@register_model
class ONNXClassifier(ModelPlugin):
    type_id = "example_onnx_classifier"
    name = "Fault classifier (ONNX)"
    kind = "classifier"
    inputs = "raw"
    description = ("Runs an ONNX network on the raw window of the selected channels "
                   "([1, channels, samples], optional resampling to a fixed length) and maps the "
                   "softmax output to class labels.")
    params = [
        Param("onnx_file", "", kind="file", label="Model file (.onnx)"),
        Param("classes", "Healthy,Unbalance,Misalignment,Bearing defect", kind="str", label="Class labels (comma separated)"),
        Param("input_length", 4096, kind="int", label="Samples expected by the network"),
        Param("standardise", True, kind="bool", label="Zero-mean / unit-std per channel"),
        Param("alarm_labels", "Bearing defect", kind="str"),
        Param("warn_labels", "Unbalance,Misalignment", kind="str"),
    ]

    def load(self):
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError("onnxruntime is not installed: pip install onnxruntime") from exc
        if not self.p["onnx_file"]:
            raise RuntimeError("Set 'Model file (.onnx)' in the model settings")
        self.sess = ort.InferenceSession(self.p["onnx_file"], providers=["CPUExecutionProvider"])
        self.in_name = self.sess.get_inputs()[0].name
        self.classes = [c.strip() for c in self.p["classes"].split(",")]

    def predict(self, inp: ModelInputs) -> ModelOutput:
        X = inp.raw_matrix()                                   # [channels, samples]
        if X.size == 0:
            return ModelOutput(message="Select raw input channels")
        n = self.p["input_length"]
        if X.shape[1] != n:                                    # simple linear resampling
            xs = np.linspace(0, X.shape[1] - 1, n)
            X = np.vstack([np.interp(xs, np.arange(X.shape[1]), row) for row in X])
        if self.p["standardise"]:
            X = (X - X.mean(1, keepdims=True)) / (X.std(1, keepdims=True) + 1e-9)
        logits = self.sess.run(None, {self.in_name: X[None].astype(np.float32)})[0][0]
        p = np.exp(logits - logits.max())
        p /= p.sum()
        i = int(np.argmax(p))
        label = self.classes[i] if i < len(self.classes) else str(i)
        sev = Severity.NORMAL
        if label in [s.strip() for s in self.p["alarm_labels"].split(",")]:
            sev = Severity.ALARM
        elif label in [s.strip() for s in self.p["warn_labels"].split(",")]:
            sev = Severity.WARNING
        return ModelOutput(value=float(p[i]), label=label, severity=sev,
                           probabilities={c: float(v) for c, v in zip(self.classes, p)})
