"""My model plug-in for HUMS Bench.

1. Rename the class, set a unique ``type_id`` and a ``name``.
2. Implement ``load()`` (weights, sessions) and ``predict()``.
3. Save, then Tools ▸ Reload plug-ins (Ctrl+R) in HUMS Bench.

See docs/MODEL_INTEGRATION.md for the full API.
"""
import numpy as np

from hums.core.registry import register_model
from hums.models.base import ModelInputs, ModelOutput, ModelPlugin, Param, Severity


@register_model
class MyModel(ModelPlugin):
    type_id = "my_model"                    # unique & stable – stored in project files
    name = "My model"
    kind = "rul"                            # "classifier" | "rul" | "anomaly" | "regressor"
    inputs = "features"                     # "raw" | "features" | "both"
    unit = "h"
    default_direction = "low"               # for RUL: lower is worse
    description = "Describe what the model does and what inputs it expects."
    params = [
        Param("weights", "", kind="file", label="Weights file"),
        Param("scale", 1.0, label="Output scale"),
    ]

    def load(self):
        # Called once in the analysis thread before the first predict().
        # e.g. self.net = torch.jit.load(self.p["weights"]).eval()
        pass

    def predict(self, inp: ModelInputs) -> ModelOutput:
        # inp.features : {indicator label: 1-D history}   (inp.feature_matrix() -> [time, n_feat])
        # inp.raw      : {channel name: 1-D window}       (inp.raw_matrix()     -> [n_ch, samples])
        # inp.fs, inp.rpm, inp.t, inp.feature_times
        X = inp.feature_matrix()
        if X.size == 0:
            return ModelOutput(message="Select indicator features in the model settings")
        value = float(np.nanmean(X[-1])) * self.p["scale"]
        return ModelOutput(value=value, unit=self.unit, message="replace me with your model")

    def unload(self):
        pass
