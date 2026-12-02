# Integrating your own ML models (classifiers, RUL estimators, anomaly detectors)

HUMS Bench runs your trained networks (LSTM, CNN, transformers, ONNX graphs, scikit-learn
pipelines and so on) next to the built-in indicators. You don't modify the application:
you drop a Python file into a **plug-in folder**, reload, and configure the model in the GUI.

---

## 1. The 60-second version

1. **Tools ▸ New model plug-in from template…** (or copy `plugins/templates/model_template.py`
   into `plugins/`).
2. Edit the class:
   * set a unique `type_id` and a readable `name`,
   * choose `kind` (`"classifier"`, `"rul"`, `"anomaly"` or `"regressor"`) and
     `inputs` (`"raw"`, `"features"` or `"both"`),
   * load your weights in `load()`,
   * return a `ModelOutput` from `predict()`.
3. **Tools ▸ Reload plug-ins** (Ctrl+R).
4. Open a subcomponent tab ▸ **＋ Model**, pick your model, tick its inputs, set its
   parameters and thresholds, then click OK. It now runs live (online mode) or on replayed
   data (offline mode), and appears on the overview card, in trends, in the event log and in
   the HDF5 log.

---

## 2. Anatomy of a model plug-in

```python
from hums.core.registry import register_model
from hums.models.base import ModelPlugin, ModelInputs, ModelOutput, Param, Severity

@register_model                       # makes it appear in the "Add model" dialog
class BearingLSTM(ModelPlugin):
    type_id = "iitm_bearing_lstm_v2"  # unique, stable (stored in project files)
    name = "Bearing RUL – LSTM v2"
    kind = "rul"                      # classifier | rul | anomaly | regressor
    inputs = "features"               # raw | features | both  (which pickers the GUI enables)
    unit = "h"
    default_direction = "low"         # threshold direction on `value` (RUL: low is bad)
    description = "Shown in the GUI."
    params = [                        # GUI editors are generated from these
        Param("weights", "", kind="file", label="Weights (.pt)"),
        Param("seq_len", 50, kind="int"),
        Param("rul_scale", 1000.0, unit="h"),
        Param("device", "cpu", kind="choice", choices=("cpu", "cuda")),
    ]

    def load(self):                   # once, in the analysis thread
        import torch
        self.net = torch.jit.load(self.p["weights"], map_location=self.p["device"]).eval()

    def predict(self, inp: ModelInputs) -> ModelOutput:
        X = inp.feature_matrix()[-self.p["seq_len"]:]       # [time, n_features]
        ...
        return ModelOutput(value=rul, unit="h", lower=lo, upper=hi)

    def unload(self):                 # model removed / app closing
        self.net = None
```

`self.p` holds the parameter values the user set in the GUI (saved in the project file).

### Parameter kinds

| `kind`   | editor                         | Python type |
|----------|--------------------------------|-------------|
| `float`  | spin box (`unit`, `minimum`, `maximum`) | `float` |
| `int`    | integer spin box               | `int`       |
| `bool`   | checkbox                       | `bool`      |
| `choice` | drop-down (`choices=(...)`)    | `str`       |
| `str`    | text field (JSON lists etc.)   | `str`       |
| `file`   | text field + browse button     | `str` path  |

---

## 3. What your model receives: `ModelInputs`

| attribute         | content |
|-------------------|---------|
| `raw`             | `{channel: np.ndarray}`: the last **Raw window** seconds of each ticked *raw channel input* |
| `fs`              | `{channel: sample rate}` |
| `features`        | `{indicator label: np.ndarray}`: the last **Feature history length** values of each ticked *indicator feature input* (oldest → newest, one value per evaluation cycle) |
| `feature_times`   | timestamps (epoch s) matching `features` |
| `t`               | current data time (epoch s), which is wall-clock time online and log time offline |
| `rpm`             | shaft speed (speed channel or nominal RPM of the subcomponent), or `None` |

Helpers:

* `inp.feature_matrix(labels=None)` returns `[time, n_features]`, NaN-padded at the start, in
  the order the features were ticked. This is the usual LSTM input.
* `inp.raw_matrix(channels=None)` returns `[n_channels, n_samples]` (trimmed to the shortest
  channel). This is the usual 1-D CNN input.

> **Feature order matters.** The order in which you tick features in the dialog is the
> column order of `feature_matrix()`. Tick them in the order your network was trained with.

**Typical patterns**

* *RUL from health-indicator trends (LSTM/GRU/TCN):* `inputs="features"`, tick RMS,
  kurtosis, BPFO amplitude and similar indicators, and set *Feature history length* = your
  sequence length.
* *Fault classification from raw vibration (CNN/LSTM):* `inputs="raw"`, tick the
  accelerometer channel(s), and set *Raw window* to the length used in training. Resample in
  `predict()` if the DAQ rate differs from your training rate.
* *Hybrid:* `inputs="both"`.

---

## 4. What your model returns: `ModelOutput`

| field           | meaning |
|-----------------|---------|
| `value`         | main scalar: RUL, anomaly score, probability of fault, … (trended, logged, thresholded) |
| `unit`          | unit of `value` |
| `label`         | predicted class (classifiers) |
| `probabilities` | `{class: p}`, shown as bars on the model card |
| `lower`, `upper`| uncertainty band (e.g. RUL 5th/95th percentile) |
| `severity`      | optional explicit `Severity.NORMAL/WARNING/ALARM`; overrides thresholds |
| `message`       | short text for the card / event log ("collecting history", "untrained"…) |
| `extra`         | any dict, for your own use |

**How severity is decided:** if you set `severity`, it is used. Otherwise `value` is compared
with the *Warning / Alarm level* and *Threshold direction* configured in the dialog. For
example, RUL with direction "lower is worse", warn = 200 h and alarm = 50 h.

Exceptions raised in `load()` or `predict()` are caught and shown on the model card in
purple ("Error"). The rest of the system keeps running.

---

## 5. Framework-specific recipes

### PyTorch (state_dict or TorchScript)
See `plugins/example_lstm_rul.py`. TorchScript (`torch.jit.script(model).save("m.ts")`) is the
easiest to deploy, because the class definition isn't needed at runtime.

### ONNX (from PyTorch, TensorFlow/Keras, sklearn via skl2onnx)
See `plugins/example_onnx_classifier.py`. Only `onnxruntime` is needed at runtime.
```python
torch.onnx.export(model, torch.randn(1, 2, 4096), "clf.onnx", input_names=["x"], dynamic_axes={"x": {0: "b"}})
```

### TensorFlow / Keras
```python
def load(self):
    import tensorflow as tf
    self.net = tf.keras.models.load_model(self.p["weights"])
def predict(self, inp):
    X = inp.feature_matrix()[None].astype("float32")
    rul = float(self.net(X, training=False).numpy().ravel()[0])
    return ModelOutput(value=rul, unit="h")
```

### scikit-learn / joblib
```python
def load(self):
    import joblib
    self.clf = joblib.load(self.p["weights"])
def predict(self, inp):
    x = np.array([[np.nanmean(v[-5:]) for v in inp.features.values()]])
    p = self.clf.predict_proba(x)[0]
    i = int(p.argmax())
    return ModelOutput(value=float(p[i]), label=str(self.clf.classes_[i]),
                       probabilities=dict(zip(map(str, self.clf.classes_), map(float, p))))
```

### Monte-Carlo dropout / ensembles for RUL uncertainty
Run `predict` N times (or over N ensemble members) and return the mean as `value` and
percentiles as `lower`/`upper`; the GUI shows the band on the card.

---

## 6. Performance and threading

* `load()` and `predict()` run in the **analysis thread**, not the GUI thread, so the UI stays
  responsive. Keep `predict()` comfortably below the model's *Run every* interval.
* Heavy models: increase *Run every* (e.g. 10–60 s for RUL; degradation is slow anyway).
* GPU: pass `device="cuda"` through a `Param` and move tensors in `predict()`.
* State between calls is fine (e.g. a running baseline). Keep it on `self` and reset in `load()`.
* The *Analyse whole file* function (offline mode) runs your model over a complete log in
  data time, which is handy for validating a model against recorded run-to-failure data.

---

## 7. Custom indicators (feature extractors)

The same mechanism works for indicators, which turn a window of samples into one number.
Use **Tools ▸ New indicator plug-in from template…**:

```python
from hums.core.registry import register_indicator
from hums.indicators.base import Indicator, Param

@register_indicator
class SpectralKurtosisMax(Indicator):
    type_id = "sk_max"
    name = "Max spectral kurtosis"
    category = "Vibration"
    unit = ""
    params = [Param("nperseg", 256, kind="int")]

    def compute(self, ctx):          # ctx.x, ctx.f, ctx.data, ctx.fs, ctx.rpm, ctx.shaft_hz, ctx.dt
        ...
        return float(value)
```

Stateful indicators (counters, accumulators) can implement `get_state()` / `set_state()`;
the state is stored in the project file so counts survive restarts (see `OperatingHours`
in `hums/indicators/builtin.py`).

Indicators feed models: anything you add as an indicator can be ticked as an LSTM feature.

---

## 8. Checklist when something doesn't show up

* **Tools ▸ Plug-in browser** lists every registered type and its source file, plus import
  tracebacks for files that failed.
* The file must be directly inside a plug-in folder (subfolders aren't scanned) and must not
  start with `_`. Plug-in folders are set in **Edit ▸ Project settings**; relative paths are
  resolved against the project file.
* Helper modules next to your plug-in can be imported normally (the folder is added to
  `sys.path`). Prefix them with `_` so they aren't treated as plug-ins.
* Never change a `type_id` after saving projects that use it; create a new one (`..._v2`).
