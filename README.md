# HUMS Bench

A modular **Health & Usage Monitoring System** platform for engineering assets
(compressors, combustors, turbines, gearboxes, bearings, lube systems…), built with
**PySide6**, **pyqtgraph** and **NI-DAQmx**. Developed at IIT Madras.

> **This build carries a full, high-profile visual redesign** — a cohesive **green ↔ cream**
> light/dark theme, bundled Inter + IBM Plex Mono typography, a clean stroke-icon set and a theme-adaptive
> asset schematic, applied consistently across every tab, dialog, plot and table. The underlying
> functionality is unchanged. See **[DESIGN.md](DESIGN.md)** for the design system.

![Overview — dark](screenshots/01_overview_dark.png)

| Overview (cream) | Subcomponent analysis |
|---|---|
| ![Overview light](screenshots/02_overview_light.png) | ![Subcomponent](screenshots/03_subcomponent_dark.png) |

| Add indicator | Add model |
|---|---|
| ![Add indicator](screenshots/04_add_indicator.png) | ![Add model](screenshots/05_add_model.png) |

## Quick start

```bash
pip install -r requirements.txt
python run_hums.py                       # opens the welcome screen
python run_hums.py examples/demo_gas_turbine.hums.json --start   # straight into the running demo
```

Switch light / dark with the ☀ / ☾ button in the header (or **Ctrl+Shift+L**). Everything,
including the plots and the asset schematic, re-themes live. No internet access is required and
the fonts are bundled, so the look is identical on every machine.

* **Setup wizard**: a guided setup from hardware to sensors, subcomponents, bearings &
  gears, recommended indicators, and the asset picture & logging.
  👉 **[Setup tutorial](docs/SETUP_TUTORIAL.md)**
* **Channels tab**: one place for acquisition hardware, task groups and all sensor channels,
  with live values, a live signal preview for checking wiring and scaling, and batch-add from
  sensor presets.
* **Test data tab**: load measurements from other systems (**TDMS, CSV/TXT, MAT, HDF5, NPZ,
  WAV**) with accelerometer, tacho, microphone / pressure columns. View them in the **time and
  frequency domain** (spectrum in Hz or orders, PSD, spectrogram, statistics), capture the
  simulator for side-by-side comparison, and **replay** the file through every subcomponent tab,
  indicator and model as if it came from the DAQ.
* **Test reports**: *Report* (Ctrl+Shift+R) writes a PDF and a self-contained HTML summary of a
  test. It includes overall and per-subcomponent condition, indicator statistics (min / mean /
  max / end, time above limits), model outputs, usage, events, trend plots, pictures and the
  measurement configuration.
* **Pictures**: one for the whole asset, plus an optional picture per subcomponent with live
  sensor markers.
* **Light / dark mode**: the ☀/☾ button in the header (Ctrl+Shift+L).
* **Bearings & gears**: per-subcomponent kinematics (bearing geometry or catalogue
  multipliers, gear tooth counts, shaft ratios). The tool computes BPFO/BPFI/BSF/FTF, GMF,
  sidebands and the hunting-tooth frequency, overlays them on the spectrum, and offers
  envelope, sideband-ratio, residual-kurtosis and FM0 indicators.

* **Online mode**: continuous acquisition from NI cDAQ / PXI (or the built-in simulator),
  live analysis, alarms and HDF5 logging.
* **Offline mode**: open recorded logs, replay them at 0.25×–50×, scrub, or analyse a
  whole file in one go to build full-length trends.
* **Build it in the GUI**: add channels, subcomponent tabs, fault/defect indicators and ML
  models, place markers on your asset picture, and save or load the whole thing as a
  `*.hums.json` project file.
* **Plug-ins**: drop-in Python files for your own indicators and neural-network models
  (LSTM RUL estimators, CNN classifiers, ONNX…). See
  [`docs/MODEL_INTEGRATION.md`](docs/MODEL_INTEGRATION.md).

![overview](docs/img/overview.png)

## Quick start

```bash
pip install -r requirements.txt
python run_hums.py
```

The welcome screen offers **Set up my asset (guided)**, which starts the wizard; follow the
[setup tutorial](docs/SETUP_TUTORIAL.md). It also offers **Explore the demo**: a simulated gas
turbine with a reduction gearbox. Press **Start** (F5) and drag the sliders in the
*Simulator* panel (e.g. *Gear tooth crack*, *Bearing outer-race defect*). Indicators, model
outputs, overview markers and the event log react. Click a marker or card on the Overview to
drill into that subcomponent.

![gearbox](docs/img/gearbox_picture_dark.png)

| Light mode | Channels tab | Test report (PDF) |
|---|---|---|
| ![light](docs/img/overview_light.png) | ![channels](docs/img/channels_tab_light.png) | ![report](docs/img/report_page1.png) |

Other ways to launch:

```bash
python -m hums examples/demo_gas_turbine.hums.json --start
python -m hums --log logs/hums_20261202_101500.h5      # straight into offline mode
python -m hums --data measurements/run_042.tdms         # load a test-data file (TDMS/CSV/MAT…)
```

For real hardware, install the **NI-DAQmx driver** from ni.com, then
**Edit ▸ Hardware & acquisition ▸ NI-DAQmx**. Use *Discover devices* to list modules and
physical channels.

## Logo and asset image

* **IIT Madras logo**: included at `hums/assets/iitm_logo.svg`. It is used in the header, the About box, test reports and as the window icon. To use a different version, replace that file (an `iitm_logo.png` works too).
* **Asset image**: Overview ▸ *Asset image…* (PNG/JPG/SVG). Then click *Arrange markers* and
  drag each subcomponent marker onto its spot. The positions are saved in the project. The
  stub schematic is `hums/assets/asset_stub.svg`.

## Concepts

| Concept | What it is |
|---|---|
| **Task group** | One hardware sample clock (one DAQmx task). E.g. *Dynamic* 25.6 kS/s for accelerometers, *Thermal* 10 S/s for thermocouples. |
| **Channel** | A physical sensor: DAQmx settings (accelerometer/IEPE/voltage/4–20 mA/thermocouple/RTD), units, scaling. |
| **Subcomponent** | A tab (Compressor, Combustor, Turbine, …): a set of channels, an optional speed reference, indicators and models. |
| **Kinematics** | Bearings (geometry or catalogue multipliers, shaft ratio) and gear stages (tooth counts) of a subcomponent → characteristic frequencies used by indicators and spectrum markers. |
| **Indicator** | Turns a window of samples into one health number with warning/alarm thresholds (RMS, velocity ISO 20816, kurtosis, 1X/2X, bearing envelope BPFO/BPFI/BSF/FTF, envelope RMS, gear mesh amplitude, sideband energy ratio, residual kurtosis (FM4-type), FM0, combustion dynamics, pressure ratio, surge precursor, efficiency, EGT spread, usage counters, custom NumPy expression, …). |
| **Model** | A plug-in ML model (classifier / RUL / anomaly / regressor) fed with raw windows and/or indicator histories. |

Severity rolls up: indicator/model → subcomponent → asset (header pill).

## Project layout

```
hums/
  core/          config (project state), machinery (bearing/gear kinematics), recommend
                 (sensor presets, indicator suggestions), datahub (ring buffers), acquisition (sim + NI-DAQmx),
                 engine (analysis thread, batch), logger (HDF5), playback, registry (plug-ins)
  indicators/    indicator API + built-in library + DSP helpers
  models/        model API + built-in demo models (exponential RUL, spectral classifier, z-score)
  ui/            main window, overview, subcomponent tab, dialogs, panels, theme
  assets/        IIT Madras logo, stub asset / gearbox schematics
plugins/         your plug-ins (examples: PyTorch LSTM RUL, ONNX classifier; templates/)
examples/        demo project files (gas turbine + gearbox, gearbox test rig)
docs/            SETUP_TUTORIAL.md, USER_GUIDE.md, MODEL_INTEGRATION.md
tests/           pytest suite for the core (no GUI needed)
```

## Log format

HDF5 (`*.h5`), readable with h5py, MATLAB or HDFView:
`/groups/<id>/data` holds `float32 [channels, samples]` with attributes `fs`, `t0`, `channels`
and `units`. `/indicators/<subcomponent>/<label>` holds `[t, value]`. `/events` holds JSON
strings. The root attribute `project` stores the full project configuration used for the
recording, so a log is self-describing.

## Tests

```bash
pytest -q
```
