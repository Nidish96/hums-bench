# Visual design system

This build gives the platform a single, cohesive, high-profile look, in a **green ↔ cream**
theme. Everything visual is driven from one place — `hums/ui/theme.py` — so the whole
application (every tab, dialog, plot, table and icon) stays consistent, and the light and dark
modes are exact mirrors of each other.

## Palette

The design is built on a restrained, engineering-grade palette rather than saturated UI colours.

| Role | Dark (pine)   | Light (cream) |
|------|---------------|---------------|
| Background        | `#0f1e16` deep forest green | `#f1ece0` warm cream |
| Surface / cards   | `#16271d`                    | `#fdfcf7` |
| Primary text      | `#e9e3d4` warm cream         | `#1b2a22` deep pine |
| Accent (brand)    | `#3fb37c` jade               | `#1f7a55` forest green |
| Institute mark    | `#8c1d18` maroon             | `#8c1d18` maroon |

Maroon is kept **only** for the IIT Madras logo mark — maroon + cream + green is a deliberate,
classic triad that reads as premium without competing with the status colours.

**Status colours are semantic and never reused for chrome**, so health always reads correctly:
normal = green, warning = amber, alarm = red, fault = violet, unknown = grey. These are tuned
separately for each mode for equal contrast.

Plot traces use a 10-colour harmonised sequence that leads with a cool teal (distinct from the
"healthy" leaf-green) so a waveform is never mistaken for a status.

## Typography

The UI bundles two open-licence (SIL OFL) typefaces, loaded at start-up from
`hums/assets/fonts/`, so the application renders identically on every machine regardless of what
is installed:

* **Inter** — all interface text. A highly legible, neutral UI typeface tuned for screens.
* **IBM Plex Mono** — the clock, big metric readouts and other numerics, so digits align and
  read as instrumentation.

## Asset schematic

The placeholder asset picture is now a clean, theme-adaptive **line schematic** of an axial gas
turbine, drawn in the current palette (it redraws when you switch themes) on a transparent
ground. Replace it any time with your own asset image via **Overview ▸ Asset image…**.

## Where it lives

* `hums/ui/theme.py` — palettes, the Qt stylesheet, pyqtgraph theming, the stroke-icon set and
  font loading. Change a colour here and it propagates everywhere.
* `hums/assets/fonts/` — the bundled Inter + IBM Plex Mono weights.
* `hums/ui/widgets/asset_view.py` — the themed schematic generator (`_schematic_svg`).

To retune the brand, edit the `PALETTES` dict in `theme.py`; to change the type, drop new
`.ttf` files into `hums/assets/fonts/` and set `FONT_UI` / `FONT_MONO`.

## Resizable panels

Every working area is a dockable panel. Drag the **gutters between panels** (they highlight
green on hover) to resize them, exactly like MATLAB figure panes — make a plot taller, the
indicator table wider, the event log shorter. Drag a panel by its title grip to rearrange it,
or use the ⤢ button on a panel title to pop it out into its own resizable window.
