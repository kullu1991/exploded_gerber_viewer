"""Application-wide dark theme: one palette, one stylesheet."""

from PyQt6.QtGui import QColor, QPalette

# Palette
BG_VIEWPORT = "#0e1014"   # render canvases (2D + 3D)
BG_APP      = "#15181d"   # window / gutters
BG_PANEL    = "#1a1d23"   # side panels
BG_RAISED   = "#22262e"   # inputs, buttons, cards
BG_HOVER    = "#2a2f39"
BORDER      = "#2b313b"
BORDER_SOFT = "#23272f"
TEXT        = "#d8dce3"
TEXT_MUTED  = "#8b93a2"
TEXT_FAINT  = "#5d6574"
ACCENT      = "#4c8dff"
ACCENT_HI   = "#6ea2ff"
ACCENT_DIM  = "#1f3357"
DANGER      = "#e06c6c"

STYLESHEET = f"""
* {{
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 9pt;
    color: {TEXT};
}}
QMainWindow, QWidget {{ background: {BG_APP}; }}
QToolTip {{
    background: {BG_RAISED}; color: {TEXT}; border: 1px solid {BORDER};
    padding: 4px 6px;
}}

/* ── side panels ─────────────────────────────── */
#sidePanel {{ background: {BG_PANEL}; }}
#sidePanel QWidget {{ background: transparent; }}
#sidePanel QScrollArea {{ background: transparent; border: none; }}
#panelHeader {{
    background: {BG_PANEL}; border-bottom: 1px solid {BORDER_SOFT};
}}
#panelTitle {{
    font-size: 8pt; font-weight: 600; letter-spacing: 1.2px; color: {TEXT_MUTED};
}}
#panelCount {{ color: {TEXT_FAINT}; font-size: 8pt; }}

/* inspector sections */
#section {{ border-bottom: 1px solid {BORDER_SOFT}; }}
#sectionTitle {{
    font-size: 8pt; font-weight: 600; letter-spacing: 1.2px; color: {TEXT_MUTED};
}}
#fieldLabel {{ color: {TEXT_MUTED}; }}
#fieldValue {{ color: {TEXT}; }}
#monoValue  {{ color: {TEXT}; font-family: "Cascadia Mono", "Consolas", monospace; }}
#hint       {{ color: {TEXT_FAINT}; font-size: 8pt; }}
#projectName {{ font-size: 10pt; font-weight: 600; color: {TEXT}; }}
#projectPath {{ color: {TEXT_FAINT}; font-size: 8pt; }}
#badgeOk   {{ color: #7fd18b; }}
#badgeWarn {{ color: #e5b567; }}

/* ── buttons ─────────────────────────────────── */
QPushButton {{
    background: {BG_RAISED}; border: 1px solid {BORDER}; border-radius: 4px;
    padding: 5px 10px; color: {TEXT};
}}
QPushButton:hover   {{ background: {BG_HOVER}; border-color: #3a4150; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: {TEXT_FAINT}; background: {BG_PANEL}; border-color: {BORDER_SOFT}; }}
QPushButton:checked {{ background: {ACCENT_DIM}; border-color: {ACCENT}; color: #ffffff; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_HI}; border-color: {ACCENT_HI}; }}
QPushButton#danger:enabled {{ color: {DANGER}; }}
QPushButton#danger:enabled:hover {{ border-color: {DANGER}; }}
QPushButton#small {{ padding: 2px 8px; font-size: 8pt; }}
QToolButton#flatIcon {{
    background: transparent; border: 1px solid transparent; border-radius: 5px;
    padding: 3px; min-width: 22px; min-height: 22px;
}}
QToolButton#flatIcon:hover {{ background: {BG_HOVER}; border-color: {BORDER}; }}
QToolButton#flatIcon:pressed {{ background: {BG_RAISED}; }}
QPushButton#icon {{ padding: 2px; min-width: 26px; max-width: 26px; font-size: 11pt; }}

/* segmented control */
#segmented {{ background: {BG_RAISED}; border: 1px solid {BORDER}; border-radius: 5px; }}
#segmented QPushButton {{
    background: transparent; border: none; border-radius: 4px;
    padding: 4px 6px; color: {TEXT_MUTED};
}}
#segmented QPushButton:hover   {{ color: {TEXT}; background: {BG_HOVER}; }}
#segmented QPushButton:checked {{ background: {ACCENT}; color: #ffffff; font-weight: 600; }}

/* ── inputs ──────────────────────────────────── */
QSpinBox, QDoubleSpinBox {{
    background: {BG_RAISED}; border: 1px solid {BORDER}; border-radius: 4px;
    padding: 3px 6px; selection-background-color: {ACCENT};
}}
QSpinBox:focus {{ border-color: {ACCENT}; }}
QCheckBox {{ spacing: 7px; background: transparent; }}

QSlider {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::sub-page:horizontal:disabled {{ background: {BORDER}; }}
QSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
    background: #e9edf3; border: 2px solid {ACCENT};
}}
QSlider::handle:horizontal:disabled {{ background: {TEXT_FAINT}; border-color: {BORDER}; }}
/* layer-row opacity: slim */
QSlider#opacity::groove:horizontal {{ height: 2px; }}
QSlider#opacity::handle:horizontal {{
    width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; border-width: 1px;
}}
/* bipolar sliders (−180…180): no fill from the left */
QSlider#centered::sub-page:horizontal {{ background: {BORDER}; }}

/* ── layer rows ──────────────────────────────── */
#layerRow {{ border-radius: 4px; }}
#layerRow:hover {{ background: {BG_RAISED}; }}
#layerName {{ color: {TEXT}; }}
#layerExt  {{ color: {TEXT_FAINT}; font-size: 8pt; font-family: "Cascadia Mono", "Consolas", monospace; }}

/* ── centre tabs ─────────────────────────────── */
QTabWidget::pane {{ border: none; background: {BG_VIEWPORT}; }}
QTabBar {{ background: {BG_APP}; }}
QTabBar::tab {{
    background: transparent; color: {TEXT_MUTED};
    padding: 8px 18px; border: none; border-bottom: 2px solid transparent;
    font-weight: 600;
}}
QTabBar::tab:hover    {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}

/* copper nets view */
#copperGrid {{ background: {BG_APP}; }}
#copperPanel {{ background: {BG_VIEWPORT}; border: 1px solid {BORDER_SOFT}; border-radius: 6px; }}
#copperPanelHeader {{ background: {BG_PANEL}; border-bottom: 1px solid {BORDER_SOFT};
                      border-top-left-radius: 6px; border-top-right-radius: 6px; }}
#copperPanelTitle {{ font-weight: 600; background: transparent; }}
#copperPanelNote  {{ color: {TEXT_MUTED}; font-size: 8pt; background: transparent; }}
#netName   {{ font-size: 11pt; font-weight: 600; font-family: "Cascadia Mono", "Consolas", monospace; }}
#statusOk    {{ color: #7fd18b; font-weight: 600; }}
#statusShort {{ color: #ff6b6b; font-weight: 600; }}
#statusOpen  {{ color: #ffa64d; font-weight: 600; }}
#statusInfo  {{ color: {TEXT_MUTED}; font-weight: 600; }}
QListWidget {{ background: {BG_RAISED}; border: 1px solid {BORDER}; border-radius: 4px; outline: none; }}
QListWidget::item {{ padding: 5px 6px; border-bottom: 1px solid {BORDER_SOFT}; }}
QListWidget::item:selected {{ background: {ACCENT_DIM}; color: #ffffff; }}
QListWidget::item:hover {{ background: {BG_HOVER}; }}
QComboBox {{ background: {BG_RAISED}; border: 1px solid {BORDER}; border-radius: 4px; padding: 3px 6px; }}
QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {BG_RAISED}; border: 1px solid {BORDER};
                               selection-background-color: {ACCENT}; }}

#viewportPlaceholder {{ background: {BG_VIEWPORT}; }}
#placeholderTitle {{ color: {TEXT_MUTED}; font-size: 13pt; font-weight: 600; background: transparent; }}
#placeholderText  {{ color: {TEXT_FAINT}; font-size: 9pt; background: transparent; }}

/* ── chrome ──────────────────────────────────── */
QSplitter::handle {{ background: {BORDER_SOFT}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #343a46; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #434a58; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QStatusBar {{ background: {BG_PANEL}; border-top: 1px solid {BORDER_SOFT}; color: {TEXT_MUTED}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {TEXT_MUTED}; background: transparent; padding: 0 8px; }}
QProgressBar {{
    background: {BG_RAISED}; border: 1px solid {BORDER}; border-radius: 4px;
    text-align: center; color: {TEXT_MUTED}; font-size: 8pt;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}

QMessageBox, QColorDialog, QFileDialog {{ background: {BG_PANEL}; }}
"""


def apply(app) -> None:
    """Fusion style + dark palette (native check marks, combo arrows, dialogs)
    plus the stylesheet. Call once on the QApplication."""
    app.setStyle("Fusion")
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window:          BG_APP,
        QPalette.ColorRole.WindowText:      TEXT,
        QPalette.ColorRole.Base:            BG_RAISED,
        QPalette.ColorRole.AlternateBase:   BG_PANEL,
        QPalette.ColorRole.Text:            TEXT,
        QPalette.ColorRole.Button:          BG_RAISED,
        QPalette.ColorRole.ButtonText:      TEXT,
        QPalette.ColorRole.Highlight:       ACCENT,
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.ToolTipBase:     BG_RAISED,
        QPalette.ColorRole.ToolTipText:     TEXT,
        QPalette.ColorRole.PlaceholderText: TEXT_FAINT,
        QPalette.ColorRole.Link:            ACCENT_HI,
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(TEXT_FAINT))
    app.setPalette(p)
    app.setStyleSheet(STYLESHEET)
