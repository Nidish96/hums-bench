# Setup tutorial: from an empty project to a working HUMS

This tutorial walks through configuring HUMS Bench for a real machine with the **setup
wizard**. The example is a motor-driven **gearbox and pump skid**. The same steps apply
to a gas turbine, a compressor train or a test rig. The appendix covers the bearing and
gear theory the tool uses.

You can do the whole tutorial without hardware: choose the **Simulator** backend in step 2.
Switch to NI-DAQmx later under *Edit ▸ Hardware & acquisition*.

---

## 0. Before you start

Have this information ready. Rough values are fine to begin with, and everything can be
changed later.

| What | Where to find it |
|---|---|
| DAQ modules and their slots | NI MAX (*Devices and Interfaces*). The wizard can also discover them. |
| Sensor list: type, location, sensitivity | Sensor calibration sheets (accelerometers in mV/g; 4–20 mA transmitters' range) |
| Shaft speeds | Nameplate, or a tachometer / key-phasor channel |
| **Bearing designations and geometry** | Bearing manufacturer's catalogue: number of rolling elements *n*, ball diameter *d*, pitch diameter *D*, contact angle φ. Many catalogues list the defect-frequency multipliers (BPFO, BPFI, BSF, FTF) directly. |
| **Gear tooth counts** | Gearbox drawing or OEM data sheet: teeth on the driving gear and the driven gear of each stage |
| A picture of the asset | Photo, CAD render or P&ID-style drawing (PNG, JPG or SVG) |

---

## 1. Start the wizard

On first launch HUMS Bench shows a welcome screen. Choose **Set up my asset (guided)**.
You can open the wizard at any time with the **Setup wizard** button in the header,
*File ▸ Setup wizard…* or **Ctrl+Shift+N**.

![welcome](img/welcome.png)

**Step 1, Start.** Choose a starting point:

* **Blank project**: what this tutorial uses.
* **Gas turbine with gearbox (demo)** or **Gearbox test rig (demo)**: complete examples.
  These are useful for seeing a finished configuration; then adapt each step.
* **Edit the current project**: re-run the wizard over an existing configuration, for
  example to add a gearbox or new sensors.

Give the asset a name (here *Pump-gearbox skid*).

![start](img/wizard_1.png)

---

## 2. Hardware

* **Backend**: *Simulator* or *NI-DAQmx*. With NI hardware connected, click **Discover NI
  devices**. The modules and their analog inputs are listed and offered in the next step.
* **Task groups**: each task group is one hardware sample clock. Use the preset buttons:
  * **Dynamic – 25.6 kS/s** for accelerometers and dynamic pressure (NI 9234/9232, PXIe-4497)
  * **Process – 100 S/s** for 4–20 mA pressure, speed and flow (NI 9203/9215)
  * **Thermal – 10 S/s** for thermocouples and RTDs (NI 9213/9216)
* **Simulated shaft speed** (simulator backend only): the speed of the simulated machine
  (1480 rpm here). It disappears when you choose NI-DAQmx.
* The preset buttons are **starting points**. Every value in the table (name, sample rate,
  read block, RAM buffer, clock source) is editable, and the *Notes* column shows samples per
  read and RAM use. It also warns if the buffer is shorter than an analysis window.

> **Choosing the dynamic sample rate:** it must be at least 2.56 × the highest frequency
> you care about. For gears, that is the gear-mesh frequency **GMF = teeth × shaft Hz** and
> preferably its 2nd and 3rd harmonics. For bearings, it is the resonance band used for
> envelope analysis, typically 2–10 kHz. Example: a 23-tooth pinion at 1480 rpm has GMF =
> 23 × 24.7 Hz = 567 Hz, and 3 × GMF = 1.7 kHz, so 10.24 kS/s is enough. A 29-tooth pinion
> at 9000 rpm has GMF = 4.35 kHz and needs ≥ 25.6 kS/s to see 2 × GMF.

![hardware](img/wizard_2.png)

---

## 3. Sensors & channels

Add sensors in batches: choose the number, a **sensor type** and a name prefix, then click
**Add**. The wizard:

* fills in the DAQmx settings for that sensor type (IEPE excitation, range, sensitivity,
  thermocouple type, 4–20 mA scaling…),
* assigns the right task group (accelerometers to the fast clock, thermocouples to the slow one),
* numbers the physical channels on one module per task group (`cDAQ1Mod1/ai0…`,
  `cDAQ1Mod2/ai0…`), or uses the discovered channels.

Set each sensor's **calibration** in the *Sensitivity / calibration* column: the sensitivity
(mV/g or mV/unit) from the accelerometer's calibration certificate, the engineering values at
4 mA and 20 mA for a transmitter, scale and offset for a voltage input, or the thermocouple /
RTD type. Presets only give typical values, such as 100 mV/g.

Rename channels in the table so the names say **where** and **what**, e.g. `GBX_IN_ACC`,
`PUMP_DE_ACC`, `LUBE_T`. These names appear everywhere. Use **Advanced settings…** for
anything specific: accelerometer sensitivity from its calibration certificate, the
engineering range of a 4–20 mA transmitter (*Set from 4–20 mA range*), RTD wiring, and the
simulator profile.

For the skid: 3 accelerometers (motor DE, gearbox input, pump DE), 1 speed sensor,
2 thermocouples and 2 pressure transmitters.

![channels](img/wizard_3.png)

---

## 4. Subcomponents

Each **subcomponent** becomes a tab and a card on the overview. Add one per part you want
to monitor and pick its **type**. The type drives which indicators are suggested in step 6.

| Type | Suggested indicators (besides overall vibration) |
|---|---|
| Gearbox | gear mesh, sideband ratio, residual kurtosis, FM0; bearing defects |
| Bearing housing / Motor / Pump | bearing defects, envelope RMS, 1X/2X |
| Compressor | pressure ratio, pressure fluctuation (surge), static pressure levels |
| Combustor / Turbine | combustion dynamics, exhaust temperature spread and deviation |
| Lube system | pressure and temperature levels, temperature rate of change |

For each subcomponent, tick its channels and choose its **speed channel** (or type a nominal
speed). Speed is needed for shaft orders, bearing defect frequencies and gear mesh
frequencies. Also enter the **nominal (rated) speed** even when you have a speed channel. It
is the reference for the suggested usage thresholds and the kinematics preview. For a gearbox, use the **input shaft** speed. A channel can belong to several
subcomponents; the speed sensor usually does.

![subcomponents](img/wizard_4.png)

---

## 5. Bearings & gears

Select a subcomponent and describe its rolling-element bearings and gear stages.

**Bearings.** Click *Add bearing*, then either:
* pick a catalogue entry, or
* enter *n*, *d*, *D* and φ from the data sheet, or
* type the catalogue's defect multipliers into the **BPFO×, BPFI×, BSF×, FTF×** columns. They
  turn blue to show they override the geometry.

Set the **shaft ratio**: the speed of the shaft carrying the bearing divided by the
subcomponent's reference speed. It is 1 on the input shaft and z_in/z_out on the output shaft
of a single-stage gearbox. The **sensor hint** (e.g. `GBX_OUT`) tells the suggestion engine
which accelerometer is nearest.

**Gears.** Click *Add gear stage* and enter the teeth of the driving gear (**z_in**, on the
input shaft) and of the driven gear (**z_out**). The table shows the ratio, output speed,
GMF and **hunting-tooth frequency**. Tooth counts with a common factor are flagged, because
then each tooth meets only some teeth of the mating gear. For a second stage, *Add gear stage*
pre-fills the input-shaft ratio (z_in₁/z_out₁).

The **characteristic frequencies** table updates live for the preview speed. Check that
everything you want to see lies below half the sample rate.

![kinematics](img/wizard_5.png)

---

## 6. Recommended indicators

The wizard proposes an indicator set for every subcomponent. Hover over an item to see why it
was suggested. Untick anything you don't want.

* Thresholds shown as numbers are **generic starting points**, for example ISO 20816
  velocity zones (4.5 / 7.1 mm/s), kurtosis 4 / 6, sideband ratio 1 / 2, and EGT spread
  30 / 50 °C.
* Items marked **baseline** have no universal limit: 1X/2X amplitudes, bearing defect
  amplitudes, GMF amplitude, FM0, and absolute temperatures and pressures. Derive these from
  your machine's own healthy behaviour (step 9).

![indicators](img/wizard_6.png)

---

## 7. Picture & logging

* **Asset picture**: choose your image. After finishing, place the markers (step 8).
* **Subcomponent pictures** (optional): a close-up per subcomponent. Its tab then shows one
  marker per sensor, coloured by the worst indicator on that sensor. Place the markers with
  *Picture ▸ Arrange sensor markers* in the tab.
* **Logging**: the directory, file prefix and rotation interval. The page estimates disk
  use. Raw data is stored as float32, about 4 bytes × aggregate sample rate, so 77 kS/s comes
  to about 1.1 GB per hour.

## 8. Finish

Review the summary, save the project file, and optionally start acquisition straight away.

![finish](img/wizard_8.png)

Then, in the main window:

1. **Overview ▸ Arrange markers**: drag each subcomponent marker onto its part of the
   picture, then click the button again. Positions are saved in the project.
2. Open each tab and check the waveform and spectrum. Use **Markers** to overlay shaft
   orders, bearing defect frequencies, and gear mesh harmonics and sidebands. If a defect line
   doesn't line up with what you expect, revisit the kinematics or the speed channel.

![gearbox tab](img/rig_gearbox_tab.png)

---

## 9. Set baseline thresholds

With the machine running in a **known-good** state (or replaying a healthy log in offline
mode):

1. Let it run long enough to collect a representative trend: a few minutes, or one full
   operating cycle.
2. In each tab click **Baseline**. For every indicator the dialog shows the recent mean ± σ
   and proposes limits:
   * *higher is worse*: warning = mean × 2 (or mean + 3σ), alarm = mean × 4 (or mean + 6σ)
   * *lower is worse*: warning = mean × 0.9, alarm = mean × 0.8
3. Adjust the factors, tick the indicators to update, and click **Apply thresholds**.
   Save the project.

![baseline](img/baseline.png)

Common practice for bearing and gear amplitudes is warning at 2–3 × baseline and alarm at
4–6 × baseline. Tighten or relax the limits as you gain experience with the machine.

---

## 10. Keep building

* **Suggest** (in each tab) re-runs the recommendations after you add channels, bearings or
  gears.
* **Kinematics** (in each tab) edits bearings and gear stages later on.
* **＋ Indicator** adds any indicator manually, including a custom NumPy expression.
* **＋ Model** attaches your ML models (LSTM RUL, CNN classifiers…). See
  [MODEL_INTEGRATION.md](MODEL_INTEGRATION.md).
* The **Channels** tab lets you check every sensor's live signal and add or edit channels later.
* After a test, **Report** (Ctrl+Shift+R) writes a PDF / HTML summary for your records.
* **Record** logs everything to HDF5. Use **Offline** mode to replay it and **Analyse whole
  file** for full-length trends.

---

## Appendix A: bearing defect frequencies

A local defect on a rolling-element bearing produces a train of impacts at one of four
characteristic rates (f_r = speed of the shaft carrying the bearing, *n* rolling elements,
*d* ball diameter, *D* pitch diameter, φ contact angle):

| Defect | Formula | Typical multiple of f_r |
|---|---|---|
| Outer race, **BPFO** | n/2 · (1 − d/D·cosφ) · f_r | 0.4·n |
| Inner race, **BPFI** | n/2 · (1 + d/D·cosφ) · f_r | 0.6·n |
| Rolling element, **BSF** | D/(2d) · (1 − (d/D·cosφ)²) · f_r | 2–3 |
| Cage, **FTF** | 1/2 · (1 − d/D·cosφ) · f_r | 0.4 |

The impacts are weak at their own frequency but excite structural resonances at a few kHz.
**Envelope analysis** therefore works best: band-pass around the resonance (the tool
defaults to 0.2–0.44 × fs), demodulate with the Hilbert transform, and look for peaks at the
defect frequency in the envelope spectrum. Inner-race defects are additionally modulated by
the shaft speed (sidebands at BPFI ± f_r), and rolling-element defects by the cage speed.

| Indicator | Use |
|---|---|
| Bearing defect amplitude (envelope) | Envelope-spectrum amplitude at BPFO/BPFI/BSF/FTF (+ harmonics) of a selected bearing. Identifies *which* bearing and *which* part. |
| Envelope RMS | Overall demodulated level: early warning for any impacting defect or poor lubrication. |
| Kurtosis (band-passed) | Impulsiveness; ≈ 3 when healthy, rises with early spalls (and may fall again as damage spreads). |
| Crest factor | Peak / RMS; similar behaviour to kurtosis. |

## Appendix B: gear frequencies

For a stage with z_in teeth on the input shaft (frequency f_in) meshing with z_out teeth:

* output shaft: f_out = f_in · z_in / z_out
* **gear-mesh frequency:** GMF = z_in · f_in = z_out · f_out
* **hunting-tooth frequency:** f_HT = GMF · N_a / (z_in · z_out), where N_a = gcd(z_in, z_out) is
  the number of assembly phases. This is how often the same pair of teeth meets again.

What faults look like:

| Fault | Signature | Indicator |
|---|---|---|
| Uniform wear, misalignment, load change | GMF and harmonics grow | Gear mesh amplitude (k × GMF) |
| Local tooth damage (crack, spall, chipped tooth) on the **pinion** | Amplitude/phase modulation once per pinion revolution: sidebands at k·GMF ± m·f_in, impulses in the time signal | **SER** (input spacing), residual kurtosis |
| Local damage on the **wheel** | Sidebands at k·GMF ± m·f_out | **SER** (output spacing) |
| Heavy wear, broken tooth | Peak-to-peak grows relative to the mesh harmonics | FM0 |
| Eccentric gear, bent shaft | Sidebands at ±1 × shaft speed, 1X growth | SER, 1X order amplitude |

* **SER (sideband energy ratio)** = Σ(first N sideband amplitudes) / GMF amplitude. Healthy
  meshes are usually well below 1. Values above 1 are a common warning level and above 2–3
  indicate significant damage.
* **Residual kurtosis** removes the shaft harmonics, the GMF harmonics and their first
  sidebands, then computes the kurtosis of what is left. A healthy residual is Gaussian
  (≈ 3); localised damage leaves impulses (> 4). This approximates the classic **FM4**
  metric without needing a once-per-revolution tachometer for time-synchronous averaging.
* Keep **2 × GMF below Nyquist** where possible: the second harmonic often reacts first to
  tooth deflection changes.

## Appendix C: vibration severity (ISO 20816 / 10816)

Overall velocity RMS (10–1000 Hz) zones for medium-sized machines (15–300 kW) on
**flexible** supports, as used for the suggested defaults:

| Zone | mm/s RMS | Meaning |
|---|---|---|
| A | < 2.3 | newly commissioned |
| B | 2.3–4.5 | acceptable for long-term operation |
| C | 4.5–7.1 | restricted operation → **warning** |
| D | > 7.1 | damage likely → **alarm** |

For rigid supports the B/C and C/D boundaries are 2.8 and 4.5 mm/s. Large machines,
turbomachinery and reciprocating machines have their own parts of the standard. Use the
part matching your machine, or the OEM's limits where available.
