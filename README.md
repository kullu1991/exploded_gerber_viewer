# Exploded Gerber Viewer

A local PCB Gerber file viewer built with Python. Load any RAR or ZIP archive of Gerber files and inspect the board in a 2D layer view or an interactive 3D exploded view.

---

## Download

From the [latest release](https://github.com/kullu1991/exploded_gerber_viewer/releases/latest)
(64-bit Windows 10 / 11, no Python needed):

- **Installer** — `GerberPCBViewer-<version>-setup.exe`: Start-menu entry, optional desktop
  icon, uninstaller, and *Open with → Gerber PCB Viewer* for `.zip` / `.rar` / `.7z` archives.
  Installs for the current user without admin rights (or for all users, if you choose).
- **Portable** — unzip the `windows-x64.zip` anywhere and run **`GerberViewer.exe`**.

You can also drop a Gerber archive onto `GerberViewer.exe`.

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
- **Per-layer toggle, colour and opacity** — show, hide, recolour or fade individual layers (opacity applies in 2D and the 3D Exploded view; double-click a slider to reset it)
- **X-ray mode** (2D, key **X**) — every layer drawn as crisp outlines over a faint fill, so pads, tracks and pour edges on all layers show through each other; holes show as rings
- **Click to inspect** (2D) — click anything on the board to see what it is: SMD / through-hole / via pad, track, arc or copper pour, with its shape and size (e.g. *Rounded rectangle 0.64 × 0.54 mm*, track width and length), position, net, part and pin, pad function, plus what lies under it on the other layers (mask opening, paste, inner-layer pour) and the drill hole. Net / part / pin details need Gerber X2 attributes (KiCad, Altium); geometry works for any Gerber
- **Pick-and-place / centroid import** — parts drawn as outlines with reference labels and a pin-1 mark in 2D, and as simple boxes in 3D. Placement files inside the archive are found automatically; otherwise use *Import* in the Parts panel or drop the file on the window. Reads KiCad (`.csv`, `.pos`), Altium Pick Place, EasyEDA / JLCPCB CPL (incl. UTF-16, `mm` / `mil` values) and Eagle `.mnt` / `.mnb`. Coordinates are lined up with the Gerbers automatically (matched to the part's pads when the Gerbers carry X2 pad attributes, otherwise by trying the usual origins). Without a placement file, parts are taken from the X2 pad attributes when present
- **Find a part** — type a reference such as *R12* to zoom to it, highlight its pads and list its value, package, side, rotation and every pin with its net (key **P** shows / hides parts)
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
   - Tilt / Turn / Roll show absolute angles (Top view = 0°, 0°, 0°) and follow the mouse
5. Switch to the **Copper Nets** tab (`Ctrl+3`) to check connectivity: the left panel lists every
   net (shorts and opens first); click a net or any copper to highlight it on all layers

| Shortcut | Action |
|---|---|
| `Ctrl+O` / `Ctrl+W` | Open / close a project |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | 2D / 3D / Copper Nets tab |
| `F` | Fit the 2D or Copper Nets view |
| `Esc` | Clear the net highlight |
| `R` | Reset the 3D view |

---

## Building the Windows exe and installer

Needs the `.venv` from [Installation](#installation) and [Inno Setup 6](https://jrsoftware.org/isinfo.php).

```bat
build_installer.bat
```

This draws the icon, builds `dist\GerberViewer\GerberViewer.exe` with PyInstaller, then compiles
`dist\installer\GerberPCBViewer-<version>-setup.exe`. The version comes from `APP_VERSION` in
`main.py`.

---

## Project Structure

```
exploded_gerber_viewer/
├── main.py               # Entry point
├── launch.bat            # Double-click launcher (Windows)
├── requirements.txt
├── gerber_viewer.spec    # PyInstaller build
├── build_installer.bat   # Builds the exe and the installer
├── installer/
│   └── GerberViewer.iss  # Inno Setup script
├── assets/               # App icon (.ico / .png)
├── tools/
│   └── make_icon.py      # Draws the app icon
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
    ├── net_list.py       # Left-panel net list for the Copper Nets tab
    ├── render_pool.py    # Parallel layer rendering in worker processes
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
