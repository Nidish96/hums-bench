# HUMS Bench: user guide

## Window layout

### Arranging panels

Every area of the window is a **panel** you can rearrange: the plots, tables and model cards
inside each subcomponent tab, the asset picture and the summary cards on the Overview, the task
groups, channel table and live preview on the Channels tab, and the *Events / alarms* and
*Simulator* docks.

* **Move:** press on a panel's header (the ⠿ grip, or any empty part of the header) and drag. A
  blue highlight shows where it will land; release to drop it there:
  * the **left / right / top / bottom half of another panel** places it beside, above or below
    that panel
  * the **middle of another panel** stacks both as tabs
  * near the **edge of the tab** (or of the window, for *Events* and *Simulator*) docks it along
    that edge
  * **outside the window** pops it out as a separate window (handy on a second monitor)

  The panel itself does not follow the mouse while you drag: you see a faded preview plus the
  highlighted target. This works the same on Windows, macOS, X11 and Wayland.
* **Small screens:** the window never grows beyond the screen. On narrow windows the header
  buttons shrink to icons (hover for their names), and a subcomponent's toolbar collapses into
  one **Actions** menu.
* **Float / dock:** use the ⧉ button, or double-click the header. A floated panel becomes a
  normal window with your system's title bar: move, resize or maximise it like any other
  window, or put it on a second monitor. To **put it back**, click the highlighted ⧉ button in
  its header or double-click the header. *View ▸ Dock all floating panels* (Ctrl+Shift+D) brings
  every floating panel back at once, which also works when a window ended up somewhere you can't
  reach. A floating panel that lands off-screen is moved back over the main window
  automatically.
* **Hide:** use the × button. Bring a panel back from the tab's **Panels** menu, which also has
  *Reset layout*.
* **Resize:** drag the gap between panels.
* **Events / alarms docked vertically:** drag it to the left or right edge, or use
  *View ▸ Events panel position ▸ Right / Left / Top / Bottom / Floating window*.
* **Lock layout** (*View* menu) freezes all panels: no dragging, hiding or floating. The choice is
  remembered. *View ▸ Reset layout of this tab* and *Reset all layouts* restore the defaults.
* Layouts are **saved with the project**: each subcomponent tab, the Overview, the Channels tab and
  the main docks.

### Areas

* **Header**: logo, project name, **Online / Offline** switch, **Start/Stop** (F5),
  **Record** (F6), overall asset status and clock.
* **Channels tab**: acquisition backend, task groups (one card per sample clock; click to
  filter) and every channel.
  * **Task groups**: double-click a card (or its ✎) to edit the **sample rate** (common NI rates
    or any value), **read block**, **RAM buffer** and **clock source**. *Add task group* creates one.
    The dialog shows samples per read, RAM use and GB/h, and the hardware dialog warns when the
    buffer is shorter than an analysis window.
  * **Channels**: edit right in the table. **Sensitivity / calibration** shows mV/g or mV/unit for
    IEPE sensors, the values at 4 mA and 20 mA for transmitters, scale and offset for voltage inputs,
    and the type for thermocouples and RTDs. **Units**, **task group** and **physical channel** are
    also editable in place. Double-click the name for all settings (input range, terminal
    configuration, excitation, simulator profile). Tick *On* to enable or disable a channel.
  * **Add sensors** adds several from a preset. Presets only supply typical starting values; set
    the sensitivity or range for the batch in the same dialog.
  * With NI hardware, if a module can't run at the requested rate (DSA modules use 51.2 kS/s / n),
    DAQmx uses the nearest supported rate. HUMS Bench reads back the actual rate, uses it for the
    analysis, and logs a notice in the event list. Select a channel to see its **live
  preview** (waveform, mean, RMS, min/max, peak-peak). This is the quickest way to check wiring,
  polarity and scaling.
* **Test data tab**: load measurement files from other systems and inspect them in the time and
  frequency domain (see [Test data](#test-data) below).
* **Overview tab**: KPI tiles (asset health, active alarms, warnings, data time, source), the
  asset picture with live status markers, and one *at-a-glance* card per subcomponent showing
  its worst issues, key indicators with sparklines, and model outputs. Click any marker or card
  to open the subcomponent.
* **Subcomponent tabs**: the coloured dot on each tab shows its status. The ⚙ on a tab lets you
  configure, duplicate or remove it. Drag tabs to reorder them. **＋** (top right) adds one.
* **Docks** (View menu): *Channels*, *Events / alarms*, *Simulator*. Docks can be moved,
  floated or tabbed. The layout is saved with the project.

## Building a monitoring configuration

The quickest way is the **setup wizard** (header button, *File ▸ Setup wizard*,
Ctrl+Shift+N). See [SETUP_TUTORIAL.md](SETUP_TUTORIAL.md). The manual route:

1. **Hardware** (*Edit ▸ Hardware & acquisition*): choose *Simulated* or *NI-DAQmx*, then
   define task groups (one sample clock each), for example:
   * *Dynamic*: NI 9234, 25 600 S/s, accelerometers and dynamic pressure
   * *Process*: NI 9203/9215, 100–1000 S/s, 4–20 mA pressure, speed
   * *Thermal*: NI 9213, 10 S/s, thermocouples
2. **Channels** (*Channels dock ▸ Add channel*): name, task group, physical channel
   (`cDAQ1Mod1/ai0`, `PXI1Slot2/ai3`…), measurement type, units and DAQmx settings. For 4–20 mA
   transmitters use *Set from 4–20 mA range* to compute the scaling.
3. **Subcomponents** (**＋** next to the tabs): give it a name, tick its channels, and choose a
   speed channel (rpm) or a nominal speed. Speed is needed for order-based indicators and
   bearing defect frequencies.
4. **Indicators** (tab ▸ **＋ Indicator**): pick a type from the categorised list (hover for an
   explanation), tick channels in order, set parameters, analysis window, threshold direction
   and warning/alarm levels. **Test on live data** shows the current value so you can choose
   sensible thresholds.
5. **Models** (tab ▸ **＋ Model**): pick a model, tick raw channels and/or indicator features,
   then set parameters and thresholds. See `MODEL_INTEGRATION.md` to add your own.
6. **Asset picture** (Overview ▸ *Asset image…*) and **Arrange markers**.
7. **Save** (Ctrl+S). Everything, including thresholds, plot settings, marker positions,
   dock layout and usage-counter state, is stored in the `*.hums.json` file.

## Bearings, gears and thresholds (per tab)

* **Kinematics**: edit the subcomponent's rolling-element bearings (catalogue, geometry,
  or catalogue defect multipliers; shaft ratio) and gear stages (z_in / z_out, input-shaft
  ratio). It shows all characteristic frequencies at a chosen speed. Bearing and gear
  indicators refer to these by name, so geometry lives in one place.
* **Spectrum ▸ Markers**: overlay shaft orders, bearing defect frequencies, gear mesh
  harmonics and sidebands at the current speed. Hover a line for its exact frequency.
* **Suggest**: proposes indicators from the subcomponent type, its sensors and its
  kinematics; you tick which to add.
* **Baseline**: derives warning/alarm limits from the recent healthy trend (mean × factor or
  mean + k·σ). Use it for indicators that have no universal limit.

## Pictures

* **Asset picture** (Overview ▸ *Asset image…*): one marker per subcomponent.
* **Subcomponent picture** (tab ▸ *Picture* ▸ *Choose picture…*): a close-up, e.g. the
  gearbox with its accelerometers. Each channel of the subcomponent gets a small marker,
  coloured by the worst indicator using that channel. Hover for the live value and the
  indicator values; click a marker to plot that channel and select its indicators. Place the
  markers with *Picture ▸ Arrange sensor markers*. Pictures and marker positions are saved in
  the project. The wizard's *Picture & logging* step can set them as well.

## Test report

After a test, click **Report** in the header (*File ▸ Generate test report…*, Ctrl+Shift+R):

1. Enter the test information (test ID, operator, location, notes, conclusions).
2. Choose the time window (default: since acquisition was started, or the whole log offline).
   In offline mode, tick *Analyse the whole log first* so the full recording is covered.
3. Pick the content and formats: PDF and/or self-contained HTML.

The report contains:
* a summary: condition at the end and worst during the test, alarm/warning counts, and
  findings per subcomponent with peak values, times and % of time above warning;
* usage during the test (operating hours, cycles: start / end / delta);
* per subcomponent: the picture with sensor markers, an indicator table (min / mean / max /
  end, thresholds, time above warning, worst state), model outputs, trend plots with threshold
  lines (exceeding indicators first) and kinematics;
* the event list, notes and conclusions, and a configuration appendix (task groups, channels,
  sensitivities).

Reports are saved in a `reports/` folder next to the project file by default.

## Light / dark mode

Click the ☀ / ☾ button at the right of the header, or *View ▸ Toggle light / dark mode*
(Ctrl+Shift+L). The choice is remembered. Reports always use a light, print-friendly style.

## Online mode

* **Start** runs acquisition; indicators are evaluated every *evaluation interval* (Project
  settings, default 0.5 s); models run at their own *Run every* rate.
* **Record** writes raw data, indicator values and events to HDF5 in the log directory (Project
  settings). Files rotate after the configured number of minutes.
* Changing channels or hardware while running restarts acquisition automatically.

## Offline mode

* Switch to **Offline** and open a log (or *File ▸ Open log*, Ctrl+L).
* If the log's channels don't match the current project, you're offered the configuration
  stored inside the log.
* Use the playback bar to play or pause, rewind, scrub and change speed. All tabs, indicators
  and models behave exactly as they do online.
* **Analyse whole file** runs every indicator and model across the full recording and fills
  the trend plots. This is useful for reviewing long tests or validating a new model against
  run-to-failure data.

## Test data

The **Test data** tab (File ▸ *Import test data…*, Ctrl+I, or drag a file onto the tab) reads
measurements recorded by other systems:

| Format | Notes |
|---|---|
| **TDMS** (LabVIEW, FlexLogger, DIAdem) | sample rate from `wf_increment`, units from `unit_string`; several groups / rates are fine |
| **CSV / TXT / TSV / DAT** | one column per channel; a time column (`Time`, `t`, `sec`…) gives the sample rate, or a `# fs = 25600` / `Sample rate: 25.6k` line above the data; units as `Acc1 [g]` or `Acc1 (g)` |
| **MAT** (v4–v7.3) | vectors, `n×k` matrices and structs; sample rate from `fs` / `Fs` / `sample_rate` or a time vector; speed scalars such as `X097RPM` (CWRU bearing data) become a constant tacho |
| **HDF5** | HUMS Bench logs and generic files (numeric datasets, `fs` attribute) |
| **NPZ**, **WAV** | NumPy archives; WAV for microphones |

![test data](img/test_data.png)

If the file carries no sample rate, enter it under **Sample rate** and press *Apply to all*.

**Channels in file.** Each column gets a **role**, guessed from its name, units and shape:
*Accelerometer*, *Tacho – speed (rpm)*, *Tacho – pulse train*, *Microphone / dynamic pressure*,
*Pressure*, *Temperature* or *Other*. Change it in the table if the guess is wrong; units and names
are editable too. Pulse-train tachos (keyphasor, once-per-rev mark, encoder) are converted to rpm
with the **Tacho pulses / rev** setting. For files without a tacho, **Speed if no tacho** sets a
constant shaft speed (pre-filled from the project or simulator speed).

**Time and frequency domain.** The strip at the top shows the whole record; drag the shaded
window to choose what is analysed. Below it:

* **Time domain**: the ticked (*Plot*) channels, one plot each with linked time axes, or
  *Overlay in one plot*. Peaks are kept when long records are decimated for display.
* **Frequency domain**: Welch-averaged **spectrum** (peak or RMS amplitude, PSD, dB) with a choice
  of window (Hann, flat-top for accurate amplitudes, Hamming, rectangular) and FFT length, a **Hz or
  order** axis, and 1X…10X shaft-speed markers. The cursor read-out gives frequency and order.
  **Spectrogram** shows the time–frequency map of the first plotted channel (run-ups, coast-downs).
* **Statistics** of the window: mean, RMS, peak-peak, crest factor, kurtosis and dominant frequency.

**Working with the simulator and the rest of HUMS Bench.**

* **Capture from simulator** (or *Capture live buffers* on real hardware) copies what is in the
  buffers into the tab, so simulator data, DAQ data and imported files are analysed the same way.
  Inject a fault in the Simulator dock, capture, and compare the spectrum with your measured data.
* **→ Project channel** maps each column onto a channel of the current project. *Auto-map* matches
  by name first, then by type (first accelerometer column → first vibration channel, tacho → speed
  channel…).
* **Replay in HUMS** plays the mapped channels through offline mode. Every subcomponent tab,
  indicator, model, alarm and the test report then work on the measured data exactly as on
  simulator data. **Analyse whole file** does the same and builds full-length trends.
  *File ▸ Open log* (offline mode) also accepts these files and replays them directly.
* **Export** saves the data as a HUMS log (`.h5`, opens later with *Open log*), as CSV with a time
  column (re-importable; one file per sample rate), or the plotted spectra as CSV.

From the command line: `python -m hums --data measurements/run_042.tdms`.

## Investigating a problem

1. The header pill, the tab dots and the overview markers turn amber (warning) or red (alarm).
   Markers pulse.
2. The overview card's headline names the offending indicators.
3. Open the tab. In the indicator table, the coloured value shows which indicator is out of
   limits. Click it to see its **trend** with the threshold lines; select several rows to
   overlay them.
4. Check the **waveform** and **spectrum**. Shaft-order cursors (1X…6X) help separate unbalance
   (1X), misalignment (2X) and blade-pass or bearing tones.
5. The **Events / alarms** dock lists every state change with time and value. Double-click a row
   to jump to that subcomponent. *Acknowledge all* clears the "new" count, and *Export CSV*
   saves the list for reports.

## Keyboard shortcuts

| Key | Action |
|---|---|
| F5 | Start / stop (online) · play / pause (offline) |
| F6 | Record on / off |
| Ctrl+S / Ctrl+Shift+S | Save / save as |
| Ctrl+O | Open project |
| Ctrl+L | Open log |
| Ctrl+I | Import test data (TDMS / CSV / MAT…) |
| Ctrl+T | Add subcomponent |
| Ctrl+R | Reload plug-ins |
| Ctrl+Shift+N | Setup wizard |
| Ctrl+Shift+R | Generate test report |
| Ctrl+Shift+L | Light / dark mode |
| F1 | Setup tutorial |
| F11 | Full screen |
