# Exploded Gerber Viewer

A local PCB Gerber file viewer built with Python. Load any RAR or ZIP archive of Gerber files and inspect the board in a 2D layer view or an interactive 3D exploded view.

---

## Download

Get **`ExplodedGerberViewer-v1.0.0-windows-x64.zip`** from the
[latest release](https://github.com/kullu1991/exploded_gerber_viewer/releases/latest),
unzip it anywhere and run **`GerberViewer.exe`**. No Python installation is needed
(64-bit Windows 10 / 11). You can also drop a Gerber archive onto `GerberViewer.exe`.

> Windows SmartScreen may say *"Windows protected your PC"* because the program is new and not
> code-signed. Click **More info → Run anyway**.

---

## Screenshots

**2D Layer View**
![Main Screen](images/main_screen.png)

**3D Exploded View**
![3D View](images/3d_view.png)

---

## Features

- **Drag and drop** a RAR / ZIP archive to load a PCB project — no manual extraction needed
- **Three-pane workspace** — layers on the left, render in the middle, inspector on the right
- **2D board view** — all layers composited in PCB stack order; **Top** / **Bottom** sides (bottom is mirrored, bottom layers uppermost); zoom, pan and a live cursor readout in mm
- **Per-layer toggle and colour** — show, hide or recolour individual layers in both 2D and 3D
- **3D Board mode** — the real board outline (cut-outs, mounting holes, castellations) with a realistic mask / copper / silkscreen finish
- **3D Exploded mode** — one plane per layer type, separated by a 0.1 – 5 mm spread
- **Copper Nets view** — every copper layer in its own panel (top with top silk, bottom with bottom silk, board outline on all), pan / zoom locked together. Click copper to light up its *physically connected* net on every layer — traced from the copper artwork and plated holes, not from CAD net names
- **Connectivity check** — compares the traced copper with the Gerber X2 net names and lists every **short** (copper joining two nets) and **open** (a net split into separate pieces); click an entry to jump to it
- **Camera presets** — Top, Bottom, Isometric and Side, plus tilt / turn / roll sliders
- **Board info** — size, area, outline detection, copper layer count, hole counts (PTH / NPTH) and drill range
- **Resolution control** — one click renders at 150 / 300 / 450 / 600 / 900 / 1200 dpi (quality vs speed)
- Supports KiCad and Altium Gerber output (RS-274X / X2), including aperture-macro pads

---

## Requirements

- Windows 10 / 11
- Python 3.10+
- [7-Zip](https://www.7-zip.org/) for **RAR / 7z** archives only (found automatically wherever it is installed). ZIP archives open without it.
- A GPU that supports OpenGL (for the 3D view)

---

## Installation

```bash
# Clone the repository
git clone https://github.com/kullu1991/exploded_gerber_viewer.git
cd exploded_gerber_viewer

# Create a virtual environment and install dependencies
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

---

## Running

**Double-click** `launch.bat`

or from the terminal:

```bash
.venv\Scripts\python main.py
```

---

## Usage

1. Launch the app
2. Drop a `.zip`, `.rar` or `.7z` Gerber archive onto the window (or **Open…** in the Inspector, `Ctrl+O`)
3. The **2D Board** tab renders all layers — toggle layers in the left panel, switch **Top / Bottom** in the Inspector
4. Switch to the **3D View** tab (`Ctrl+2`) to build the 3D model; the Inspector's View section switches with it
   - **Board** mode for a realistic PCB, **Exploded** mode with the **Spread** slider to separate layers
   - Rotate with left-drag, zoom with scroll, pan with right-drag; `R` resets the view

| Shortcut | Action |
|---|---|
| `Ctrl+O` / `Ctrl+W` | Open / close a project |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | 2D / 3D / Copper Nets tab |
| `F` | Fit the 2D or Copper Nets view |
| `Esc` | Clear the net highlight |
| `R` | Reset the 3D view |

---

## Project Structure

```
exploded_gerber_viewer/
├── main.py               # Entry point
├── launch.bat            # Double-click launcher (Windows)
├── requirements.txt
├── images/
│   ├── main_screen.png
│   └── 3d_view.png
└── app/
    ├── layer_config.py   # Layer type definitions, colors, extension map
    ├── extractor.py      # RAR / ZIP / 7z extraction
    ├── renderer.py       # Gerber → PIL images, global-bbox compositing
    ├── gerber_fix.py     # Expands aperture-macro pads for the rasteriser
    ├── board_shape.py    # Board outline + holes from the profile layer
    ├── connectivity.py   # Copper net tracing, short / open detection
    ├── drill_parser.py   # Excellon drill files / Altium DRR
    ├── view_2d.py        # 2D render surface (zoom / pan / cursor)
    ├── view_3d.py        # 3D viewer (pyvistaqt) — Board and Exploded modes
    ├── view_copper.py    # Copper Nets view: synced per-layer panels, net highlight
    ├── inspector.py      # Right-hand panel: project, board info, view, render
    ├── theme.py          # Dark theme palette and stylesheet
    └── window.py         # Main window, three-pane layout, render workers
```

---

## Dependencies

| Package | Purpose |
|---------|---------|
| `PyQt6` | GUI framework |
| `pygerber` | Gerber RS-274X parsing and rasterization |
| `Pillow` | Image compositing |
| `numpy` | Array math |
| `pyvista` | 3D mesh and rendering |
| `pyvistaqt` | Embeds pyvista in a Qt widget |
| `qtpy` | Qt version abstraction for pyvistaqt |

---

## Supported Gerber Extensions

| Extension | Layer |
|-----------|-------|
| `.GTL` | Top copper |
| `.GBL` | Bottom copper |
| `.G1`, `.G2` | Inner copper layers |
| `.GTO` / `.GBO` | Top / Bottom silkscreen |
| `.GTS` / `.GBS` | Top / Bottom solder mask |
| `.GTP` / `.GBP` | Top / Bottom paste |
| `.GKO` | Board outline |
| `.GM`, `.GM15` | Mechanical layers |
| `.DRL`, `.TXT`, `.TX1`… | Drill files (holes in 2D, vias in 3D) |

---

## License

Copyright © 2026 Kulbhushan Srivastava.

Exploded Gerber Viewer is free software under the **GNU General Public License v3.0**; see
[LICENSE](LICENSE). It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY.
The Windows build bundles PyQt6 (GPL v3), Qt 6 (LGPL v3), VTK / PyVista (BSD / MIT), pygerber (MIT),
Pillow (MIT-CMU) and NumPy (BSD).
