"""Central visual theme for the MangaDot Uploader GUI.

Single source of truth for colors, spacing, typography, and the global
QSS stylesheet. Every screen imports from here instead of hardcoding
ad-hoc setStyleSheet() calls, so the whole app reads as one consistent
product instead of a pile of default Qt widgets.

The look is "dark glass": translucent panels with a bright top hairline over
the gradient backdrop (widgets.Backdrop, two soft light spots), glossy cyan
primary buttons with a glow. Qt has no real blur-behind, so "glass" is tint +
hairline; popups, menus and cell editors stay opaque on purpose.

Usage:
    from . import theme
    app.setStyleSheet(theme.stylesheet())
    app.setFont(theme.base_font())
"""
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

ASSETS = Path(__file__).resolve().parent.parent / "assets"


# ==============================================================================
# Palette — a dark, slightly blue-tinted neutral scale with a cyan accent
# (the same #5CE1E6 the CLI already uses for its rich-text summary headers,
# kept here so the GUI and CLI feel like the same product).
# ==============================================================================

class Color:
    # Backgrounds, darkest to lightest
    BG_APP        = "#0f1216"
    BG_BASE       = "#14181e"
    BG_SURFACE    = "#1a1f27"
    BG_RAISED     = "#212832"
    BG_HOVER      = "#262e3a"
    BG_PRESSED    = "#1a2029"
    BG_INPUT      = "#171c23"

    # Borders / separators
    BORDER        = "#2a323e"
    BORDER_SOFT   = "#232a34"
    BORDER_FOCUS  = "#5CE1E6"

    # Text
    TEXT_BRIGHT    = "#ffffff"
    TEXT_PRIMARY   = "#e8ecf1"
    TEXT_SECONDARY = "#9aa5b3"
    TEXT_MUTED     = "#6b7686"
    TEXT_DISABLED  = "#4c5561"
    TEXT_ON_ACCENT = "#062328"
    TEXT_ON_SUCCESS = "#052e16"

    # Accent (cyan) — primary actions, links, focus rings
    ACCENT         = "#5CE1E6"
    ACCENT_HOVER   = "#7CEAEE"
    ACCENT_PRESSED = "#3FC7CC"
    ACCENT_SOFT    = "#1c3438"        
    ACCENT_SOFT_BORDER = "#2f545a"

    # Semantic
    SUCCESS        = "#4ADE80"
    SUCCESS_SOFT   = "#173626"
    WARNING        = "#FBBF24"
    WARNING_SOFT   = "#3a2f12"
    DANGER         = "#F87171"
    DANGER_SOFT    = "#3a1c1c"
    INFO           = "#5CE1E6"

    # Violet - role/rank badges (e.g. moderator pills)
    VIOLET         = "#A78BFA"
    VIOLET_SOFT    = "#2a2145"
    VIOLET_SOFT_BORDER = "#4c3d80"

    # Crimson
    CRIMSON        = "#DC143C"
    CRIMSON_HOVER  = "#E8395A"
    CRIMSON_SOFT_BORDER = "#6b2436"

    # Row striping / highlight states inside tables
    ROW_ALT        = "#171c23"
    ROW_HOVER      = "#1f2731"
    ROW_SELECTED   = "#233842"
    ROW_DUPLICATE  = "#3a1f24"
    ROW_DUPLICATE_HOVER = "#452530"


RADIUS_SM = 6
RADIUS_MD = 10 
RADIUS_LG = 16 

SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 16
SPACE_LG = 24
SPACE_XL = 32


# Glass: translucent layers over the gradient backdrop (widgets.Backdrop paints it).
# Qt has no real blur-behind, so "glass" here is tint + a hairline border with a
# brighter top edge, the same trick the uploader's glossy buttons use.
GLASS_BG         = "rgba(255, 255, 255, 10)"
GLASS_BG_HOVER   = "rgba(255, 255, 255, 20)"
GLASS_BG_PRESSED = "rgba(255, 255, 255, 6)"
GLASS_BORDER     = "rgba(255, 255, 255, 20)"
GLASS_HILITE     = "rgba(255, 255, 255, 38)"
GLASS_PANEL      = "rgba(24, 30, 38, 165)"
TABLE_BG         = "rgba(16, 20, 26, 175)"
INPUT_BG         = "rgba(8, 11, 15, 150)"
INPUT_BG_FOCUS   = "rgba(8, 11, 15, 210)"

# Backdrop gradient + the two soft light spots behind the glass
BACKDROP_TOP     = "#0d1117"
BACKDROP_BOTTOM  = "#0a0d11"
GLOW_CYAN        = (92, 225, 230, 46)
GLOW_VIOLET      = (167, 139, 250, 30)


def dark_input_style() -> str:
    """Shared override stylesheet for form controls sitting on a darker
    surface than the app background (e.g. a dialog card) - QLineEdit,
    QSpinBox, QCheckBox, and QRadioButton tinted to Color.BG_APP with an
    accent-soft border, matching the global QSS in stylesheet() but meant
    to be applied locally via setStyleSheet() on individual widgets.

    This exists so screens don't each hand-roll their own near-identical
    dark-input QSS block (which silently drifts from this file whenever
    the palette changes here but not in the copy). Any screen needing a
    darker-than-default input control should call this instead of
    defining its own version.
    """
    A = ASSETS.as_posix()
    return f"""
        QLineEdit {{
            background-color: {Color.BG_APP};
            color: {Color.TEXT_PRIMARY};
            border: 1px solid {Color.ACCENT_SOFT_BORDER};
            border-radius: {RADIUS_SM}px;
            padding: 7px 10px;
            selection-background-color: {Color.ACCENT_SOFT};
        }}
        QLineEdit:hover {{
            border-color: {Color.ACCENT_SOFT_BORDER};
        }}
        QLineEdit:focus {{
            border: 1px solid {Color.ACCENT};
        }}
        QLineEdit:disabled {{
            color: {Color.TEXT_DISABLED};
            background-color: {Color.BG_SURFACE};
            border-color: {Color.BORDER};
        }}
        QSpinBox, QDoubleSpinBox, QComboBox {{
            background-color: {Color.BG_APP};
            color: {Color.TEXT_PRIMARY};
            border: 1px solid {Color.ACCENT_SOFT_BORDER};
            border-radius: {RADIUS_SM}px;
            padding: 6px 8px;
            selection-background-color: {Color.ACCENT_SOFT};
        }}
        QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
            border: 1px solid {Color.ACCENT};
        }}
        QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
            color: {Color.TEXT_DISABLED};
            background-color: {Color.BG_SURFACE};
            border-color: {Color.BORDER};
        }}
        QComboBox::drop-down {{
            border: none;
            width: 26px;
        }}
        QComboBox QAbstractItemView {{
            background-color: {Color.BG_RAISED};
            border: 1px solid {Color.BORDER};
            border-radius: {RADIUS_SM}px;
            color: {Color.TEXT_PRIMARY};
            selection-background-color: {Color.ACCENT_SOFT};
            selection-color: {Color.TEXT_PRIMARY};
            outline: none;
            padding: 4px;
        }}
        QCheckBox, QRadioButton {{
            spacing: 8px;
            color: {Color.TEXT_PRIMARY};
            background: transparent;
        }}
        QCheckBox:disabled, QRadioButton:disabled {{
            color: {Color.TEXT_DISABLED};
        }}
        QCheckBox::indicator {{
            background-color: {Color.BG_APP};
            border: 1px solid {Color.ACCENT_SOFT_BORDER};
            border-radius: 3px;
            width: 15px;
            height: 15px;
        }}
        QCheckBox::indicator:checked {{
            background-color: {Color.ACCENT};
            border: 1px solid {Color.ACCENT};
            image: url("{A}/check.svg");
        }}
        QCheckBox::indicator:disabled {{
            background-color: {Color.BG_SURFACE};
            border-color: {Color.BORDER};
        }}
        QRadioButton::indicator {{
            background-color: {Color.BG_APP};
            border: 1px solid {Color.ACCENT_SOFT_BORDER};
            border-radius: 8px;
            width: 15px;
            height: 15px;
        }}
        QRadioButton::indicator:checked {{
            background-color: {Color.ACCENT};
            border: 1px solid {Color.ACCENT};
        }}
        QRadioButton::indicator:disabled {{
            background-color: {Color.BG_SURFACE};
            border-color: {Color.BORDER};
        }}
    """


def base_font() -> QFont:
    """App-wide default font. Falls back gracefully through a short list
    of common, clean UI faces so this looks intentional on Windows,
    macOS, and Linux alike without bundling a font file."""
    families = QFontDatabase.families()
    preferred = ["Segoe UI Variable", "Segoe UI", "Inter", "SF Pro Text",
                 "Ubuntu", "Noto Sans", "Cantarell"]
    chosen = next((f for f in preferred if f in families), None)
    font = QFont(chosen) if chosen else QFont()
    font.setPointSize(10)
    return font


def mono_font() -> QFont:
    families = QFontDatabase.families()
    preferred = ["Cascadia Mono", "Consolas", "JetBrains Mono", "SF Mono",
                 "Ubuntu Mono", "DejaVu Sans Mono", "Menlo"]
    chosen = next((f for f in preferred if f in families), None)
    font = QFont(chosen) if chosen else QFont("Monospace")
    font.setStyleHint(QFont.Monospace)
    font.setPointSize(10)
    return font


def dark_palette() -> QPalette:
    """A QPalette backstop so native dialogs (QFileDialog, QMessageBox
    chrome, menus) still look dark even before/outside the QSS applies."""
    p = QPalette()
    p.setColor(QPalette.Window, QColor(Color.BG_APP))
    p.setColor(QPalette.WindowText, QColor(Color.TEXT_PRIMARY))
    p.setColor(QPalette.Base, QColor(Color.BG_INPUT))
    p.setColor(QPalette.AlternateBase, QColor(Color.ROW_ALT))
    p.setColor(QPalette.ToolTipBase, QColor(Color.ACCENT_SOFT))
    p.setColor(QPalette.ToolTipText, QColor(Color.TEXT_PRIMARY))
    p.setColor(QPalette.Text, QColor(Color.TEXT_PRIMARY))
    p.setColor(QPalette.Button, QColor(Color.BG_RAISED))
    p.setColor(QPalette.ButtonText, QColor(Color.TEXT_PRIMARY))
    p.setColor(QPalette.BrightText, QColor(Color.DANGER))
    p.setColor(QPalette.Link, QColor(Color.ACCENT))
    p.setColor(QPalette.Highlight, QColor(Color.ACCENT))
    p.setColor(QPalette.HighlightedText, QColor(Color.TEXT_ON_ACCENT))
    p.setColor(QPalette.PlaceholderText, QColor(Color.TEXT_MUTED))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(Color.TEXT_DISABLED))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(Color.TEXT_DISABLED))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(Color.TEXT_DISABLED))
    return p


def stylesheet() -> str:
    """The app-wide QSS: dark glass panels over the gradient backdrop (see widgets.Backdrop).

    Nothing paints an opaque background by default: pages, stacks and scroll areas are
    transparent so the backdrop shows through, and every surface that must be solid
    (dialogs, menus, popups, tooltips) gets its own background below."""
    C = Color
    A = ASSETS.as_posix()
    return f"""
/* ============================== Base ============================== */
QWidget {{
    color: {C.TEXT_PRIMARY};
    selection-background-color: {C.ACCENT_SOFT};
    selection-color: {C.TEXT_PRIMARY};
}}
QMainWindow {{
    background-color: {C.BG_APP};
}}
QDialog, QMessageBox {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #151b23, stop:1 {C.BG_APP});
}}
QStackedWidget, QScrollArea, QTabWidget > QStackedWidget {{
    background: transparent;
}}
QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QToolTip {{
    background-color: {C.BG_RAISED};
    color: {C.TEXT_PRIMARY};
    border: 1px solid {C.ACCENT_SOFT_BORDER};
    border-radius: {RADIUS_SM}px;
    padding: 6px 10px;
}}

/* ============================== Labels ============================== */
QLabel {{
    background: transparent;
    color: {C.TEXT_PRIMARY};
}}
QLabel[role="heading"] {{
    font-size: 22px;
    font-weight: 700;
    color: {C.TEXT_BRIGHT};
}}
QLabel[role="subheading"] {{
    font-size: 13px;
    color: {C.TEXT_SECONDARY};
}}
QLabel[role="section"] {{
    font-size: 11px;
    font-weight: 700;
    color: {C.TEXT_SECONDARY};
    letter-spacing: 1px;
}}
QLabel[role="muted"] {{
    color: {C.TEXT_MUTED};
}}
QLabel[role="hint"] {{
    color: {C.TEXT_MUTED};
    font-size: 12px;
}}
QLabel[role="success"] {{ color: {C.SUCCESS}; }}
QLabel[role="warning"] {{ color: {C.WARNING}; }}
QLabel[role="danger"]  {{ color: {C.DANGER}; }}
QLabel[role="accent"]  {{ color: {C.ACCENT}; font-weight: 600; }}
QLabel[role="brand"] {{
    font-size: 15px;
    font-weight: 700;
    color: {C.TEXT_BRIGHT};
}}
QLabel[role="chip"] {{
    background-color: {GLASS_BG};
    border: 1px solid {GLASS_BORDER};
    border-radius: 10px;
    padding: 2px 9px;
    color: {C.TEXT_SECONDARY};
    font-size: 11px;
}}

/* =========================== Buttons =========================== */
QPushButton {{
    background-color: {GLASS_BG};
    color: {C.TEXT_PRIMARY};
    border: 1px solid {GLASS_BORDER};
    border-top: 1px solid {GLASS_HILITE};
    border-radius: {RADIUS_MD}px;
    padding: 7px 16px;
    font-weight: 600;
    min-height: 20px;
}}
QPushButton:hover {{
    background-color: {GLASS_BG_HOVER};
    border-color: {C.ACCENT_SOFT_BORDER};
}}
QPushButton:pressed {{
    background-color: {GLASS_BG_PRESSED};
}}
QPushButton:disabled {{
    color: {C.TEXT_DISABLED};
    background-color: rgba(255, 255, 255, 5);
    border-color: rgba(255, 255, 255, 10);
}}
QPushButton:focus {{
    border: 1px solid {C.ACCENT_SOFT_BORDER};
}}

QPushButton[variant="primary"] {{
    color: #eafffb;
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(103, 232, 249, 70), stop:1 rgba(103, 232, 249, 30));
    border: 1px solid rgba(103, 232, 249, 120);
    border-top: 1px solid rgba(190, 248, 255, 160);
}}
QPushButton[variant="primary"]:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(103, 232, 249, 95), stop:1 rgba(103, 232, 249, 50));
    border: 1px solid rgba(103, 232, 249, 180);
    border-top: 1px solid rgba(210, 252, 255, 200);
}}
QPushButton[variant="primary"]:pressed {{
    background-color: rgba(103, 232, 249, 85);
}}
QPushButton[variant="primary"]:disabled {{
    color: rgba(234, 255, 251, 80);
    background-color: rgba(103, 232, 249, 12);
    border: 1px solid rgba(103, 232, 249, 36);
}}

QPushButton[variant="danger"] {{
    color: #ffd6d6;
    background-color: rgba(248, 113, 113, 22);
    border: 1px solid rgba(248, 113, 113, 90);
    border-top: 1px solid rgba(255, 190, 190, 110);
}}
QPushButton[variant="danger"]:hover {{
    background-color: rgba(248, 113, 113, 45);
    border-color: rgba(248, 113, 113, 160);
}}
QPushButton[variant="danger"]:disabled {{
    color: rgba(255, 214, 214, 70);
    background-color: rgba(248, 113, 113, 8);
    border: 1px solid rgba(248, 113, 113, 30);
}}

QPushButton[variant="flat"] {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {C.TEXT_SECONDARY};
    padding: 6px 10px;
}}
QPushButton[variant="flat"]:hover {{
    color: {C.TEXT_PRIMARY};
    background-color: {GLASS_BG_HOVER};
}}
QPushButton[compact="true"] {{
    padding: 3px 11px;
    min-height: 20px;
}}

/* ====================== Line edits / spin boxes ====================== */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: {INPUT_BG};
    color: {C.TEXT_PRIMARY};
    border: 1px solid {GLASS_BORDER};
    border-radius: {RADIUS_MD}px;
    padding: 7px 11px;
    min-height: 20px;
    selection-background-color: {C.ACCENT_SOFT};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{
    border-color: {C.ACCENT_SOFT_BORDER};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border: 1px solid {C.ACCENT};
    background-color: {INPUT_BG_FOCUS};
}}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
    color: {C.TEXT_DISABLED};
    background-color: rgba(255, 255, 255, 4);
}}
QLineEdit[echoMode="2"] {{
    lineedit-password-character: 9679;
}}
QLineEdit[role="search"] {{
    padding-left: 12px;
    font-size: 14px;
    border-radius: 12px;
}}

QComboBox {{
    combobox-popup: 0;                 /* a scrolling list (max ~10 rows), not a screen-tall menu */
}}
QComboBox::drop-down {{
    border: none;
    width: 28px;
}}
QComboBox::down-arrow {{
    image: url("{A}/chevron_down.svg");
    width: 10px;
    height: 6px;
    margin-right: 10px;
}}
QComboBox QAbstractItemView {{
    background-color: {C.BG_RAISED};
    border: 1px solid {C.BORDER};
    border-radius: {RADIUS_SM}px;
    color: {C.TEXT_PRIMARY};
    selection-background-color: {C.ACCENT_SOFT};
    selection-color: {C.TEXT_PRIMARY};
    outline: none;
    padding: 4px;
}}

QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 16px;
    background: transparent;
    border: none;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{A}/chevron_up.svg");
    width: 9px;
    height: 6px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{A}/chevron_down.svg");
    width: 9px;
    height: 6px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: rgba(255, 255, 255, 14);
    border-radius: 4px;
}}

/* =============================== Checkboxes / radios =============================== */
QRadioButton[tile="true"] {{
    background-color: {GLASS_BG};
    border: 1px solid {GLASS_BORDER};
    border-top: 1px solid {GLASS_HILITE};
    border-radius: {RADIUS_LG}px;
    padding: 11px 14px;
    spacing: 10px;
    min-height: 22px;
}}
QRadioButton[tile="true"]:hover {{
    background-color: {GLASS_BG_HOVER};
    border-color: rgba(92, 225, 230, 90);
}}
QRadioButton[tile="true"]:checked {{
    background-color: rgba(92, 225, 230, 26);
    border: 1px solid rgba(92, 225, 230, 150);
    color: {C.TEXT_BRIGHT};
}}
QCheckBox, QRadioButton {{
    spacing: 9px;
    color: {C.TEXT_PRIMARY};
    background: transparent;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 18px;
    height: 18px;
    border: 1px solid {C.BORDER};
    background-color: {INPUT_BG};
}}
QCheckBox::indicator {{
    border-radius: 5px;
}}
QRadioButton::indicator {{
    border-radius: 9px;
}}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
    border-color: {C.ACCENT};
}}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {C.ACCENT_HOVER}, stop:1 {C.ACCENT_PRESSED});
    border-color: {C.ACCENT};
}}
QCheckBox::indicator:checked {{
    image: url("{A}/check.svg");
}}
QTableView::indicator, QListView::indicator {{
    width: 18px;
    height: 18px;
    border: 1px solid {C.BORDER};
    border-radius: 5px;
    background-color: {INPUT_BG};
}}
QTableView::indicator:hover, QListView::indicator:hover {{
    border-color: {C.ACCENT};
}}
QTableView::indicator:checked, QListView::indicator:checked {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {C.ACCENT_HOVER}, stop:1 {C.ACCENT_PRESSED});
    border-color: {C.ACCENT};
    image: url("{A}/check.svg");
}}
QCheckBox:disabled, QRadioButton:disabled {{
    color: {C.TEXT_DISABLED};
}}

/* =============================== Glass cards / group boxes =============================== */
QFrame[card="true"], QFrame[glass="true"] {{
    background-color: {GLASS_PANEL};
    border: 1px solid {GLASS_BORDER};
    border-top: 1px solid {GLASS_HILITE};
    border-radius: {RADIUS_LG}px;
}}
QFrame[glass="info"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 rgba(92, 225, 230, 38), stop:1 rgba(92, 225, 230, 10));
    border: 1px solid rgba(92, 225, 230, 70);
    border-radius: {RADIUS_MD}px;
}}
QGroupBox {{
    background-color: {GLASS_PANEL};
    border: 1px solid {GLASS_BORDER};
    border-top: 1px solid {GLASS_HILITE};
    border-radius: {RADIUS_LG}px;
    margin-top: 0px;
    padding: 32px 14px 10px 14px;
    font-size: 11px;
    font-weight: 700;
}}
QGroupBox::title {{
    subcontrol-origin: padding;
    subcontrol-position: top left;
    left: 16px;
    top: 11px;
    color: {C.ACCENT};
    background: transparent;
    letter-spacing: 1px;
}}
QGroupBox QLabel, QGroupBox QCheckBox {{
    font-size: 13px;
    font-weight: normal;
}}
QGroupBox QLabel[role="hint"] {{
    font-size: 12px;
}}

/* =============================== Sidebar =============================== */
QFrame#sidebar {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(26, 32, 41, 215), stop:1 rgba(16, 20, 26, 215));
    border: none;
    border-right: 1px solid {GLASS_BORDER};
}}
QListWidget#nav {{
    background: transparent;
    border: none;
    outline: none;
    padding: 0px;
}}

/* =============================== Tabs (segmented) =============================== */
QTabWidget::pane {{
    border: none;
    background: transparent;
    top: 4px;
}}
QTabWidget::tab-bar {{
    left: 0px;
}}
QTabBar {{
    background: transparent;
}}
QTabBar::tab {{
    background-color: {GLASS_BG};
    color: {C.TEXT_SECONDARY};
    border: 1px solid {GLASS_BORDER};
    padding: 7px 20px;
    margin-right: 6px;
    border-radius: 10px;
    font-weight: 600;
}}
QTabBar::tab:hover {{
    color: {C.TEXT_PRIMARY};
    border-color: {C.ACCENT_SOFT_BORDER};
}}
QTabBar::tab:selected {{
    color: #eafffb;
    background-color: rgba(103, 232, 249, 40);
    border: 1px solid rgba(103, 232, 249, 120);
}}

/* =============================== Tables =============================== */
QTableWidget, QTableView {{
    background-color: {TABLE_BG};
    alternate-background-color: rgba(255, 255, 255, 6);
    border: 1px solid {GLASS_BORDER};
    border-top: 1px solid {GLASS_HILITE};
    border-radius: {RADIUS_LG}px;
    gridline-color: transparent;
    color: {C.TEXT_PRIMARY};
    outline: none;
    selection-background-color: transparent;
    selection-color: {C.TEXT_BRIGHT};
    padding: 4px;
}}
QTableWidget::item, QTableView::item {{
    padding: 8px 10px;
    border: none;
}}
QTableWidget::item:selected, QTableView::item:selected {{
    background-color: rgba(92, 225, 230, 34);
    color: {C.TEXT_BRIGHT};
}}
QTableWidget::item:hover {{
    background-color: rgba(255, 255, 255, 12);
}}
QHeaderView {{
    background: transparent;
}}
QHeaderView::section {{
    background-color: transparent;
    color: {C.TEXT_MUTED};
    padding: 10px 10px 8px 10px;
    border: none;
    border-bottom: 1px solid {GLASS_BORDER};
    font-weight: 700;
    font-size: 11px;
    letter-spacing: 0.6px;
}}
QTableCornerButton::section {{
    background: transparent;
    border: none;
}}
QTableWidget QTableCornerButton::section {{ background: transparent; }}

/* =============================== Lists =============================== */
QListWidget, QListView {{
    background-color: {TABLE_BG};
    border: 1px solid {GLASS_BORDER};
    border-top: 1px solid {GLASS_HILITE};
    border-radius: {RADIUS_LG}px;
    color: {C.TEXT_PRIMARY};
    outline: none;
    padding: 6px;
}}
QListWidget::item, QListView::item {{
    padding: 8px 10px;
    border: 1px solid transparent;   /* same box as the selected row's border: no text reflow */
    border-radius: {RADIUS_MD}px;
    margin: 2px;
}}
QListWidget::item:hover, QListView::item:hover {{
    background-color: rgba(255, 255, 255, 12);
}}
QListWidget::item:selected, QListView::item:selected {{
    background-color: rgba(92, 225, 230, 34);
    color: {C.TEXT_BRIGHT};
    border: 1px solid rgba(92, 225, 230, 110);
}}
QListWidget#coverGrid::item {{
    padding: 8px 6px 6px 6px;
    margin: 4px;
}}

QListWidget#TransparentList {{
    background-color: transparent;
    border: none;
    outline: none;
    padding: 0px;
}}
QListWidget#TransparentList::item {{
    background-color: {C.BG_SURFACE};
    border: 1px solid {C.BORDER};
    border-radius: {RADIUS_MD}px;
    margin: 0px 0px 6px 0px;
    padding: 0px;
}}
QListWidget#TransparentList::item:hover {{
    background-color: {C.BG_HOVER};
    border-color: {C.ACCENT_SOFT_BORDER};
}}
QListWidget#TransparentList::item:selected {{
    background-color: {C.ACCENT_SOFT};
    border: 1px solid {C.ACCENT};
}}

/* =============================== Scrollbars =============================== */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 4px 2px 4px 0px;
}}
QScrollBar::handle:vertical {{
    background: rgba(255, 255, 255, 30);
    min-height: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: {C.ACCENT_SOFT_BORDER};
}}
QScrollBar::sub-line:vertical, QScrollBar::add-line:vertical {{
    width: 0px;
    height: 0px;
    background: none;
    border: none;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 0px 4px 2px 4px;
}}
QScrollBar::handle:horizontal {{
    background: rgba(255, 255, 255, 30);
    min-width: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {C.ACCENT_SOFT_BORDER};
}}
QScrollBar::sub-line:horizontal, QScrollBar::add-line:horizontal {{
    width: 0px;
    height: 0px;
    background: none;
    border: none;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
}}

/* =============================== Progress bars =============================== */
QProgressBar {{
    background-color: rgba(255, 255, 255, 10);
    border: none;
    border-radius: 4px;
    text-align: center;
    color: {C.TEXT_SECONDARY};
    font-size: 10px;
    font-weight: 600;
    max-height: 8px;
}}
QProgressBar::chunk {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {C.ACCENT_PRESSED}, stop:1 {C.ACCENT_HOVER});
    border-radius: 4px;
}}
QProgressBar[state="success"]::chunk {{ background-color: {C.SUCCESS}; }}
QProgressBar[state="danger"]::chunk  {{ background-color: {C.DANGER}; }}
QProgressBar[state="warning"]::chunk {{ background-color: {C.WARNING}; }}

/* =============================== Menus / menu bar / status bar =============================== */
QMenuBar {{
    background-color: transparent;
    color: {C.TEXT_SECONDARY};
    padding: 2px 6px;
}}
QMenuBar::item {{
    background: transparent;
    padding: 5px 10px;
    border-radius: {RADIUS_SM}px;
}}
QMenuBar::item:selected {{
    background-color: {GLASS_BG_HOVER};
    color: {C.TEXT_PRIMARY};
}}
QMenu {{
    background-color: {C.BG_RAISED};
    border: 1px solid {C.BORDER};
    border-radius: {RADIUS_MD}px;
    padding: 6px;
    color: {C.TEXT_PRIMARY};
}}
QMenu::item {{
    padding: 7px 24px 7px 14px;
    border-radius: {RADIUS_SM}px;
}}
QMenu::item:selected {{
    background-color: {C.ACCENT_SOFT};
    color: {C.TEXT_PRIMARY};
}}
QMenu::separator {{
    height: 1px;
    background: {C.BORDER};
    margin: 6px 8px;
}}
QStatusBar {{
    background: transparent;
    color: {C.TEXT_SECONDARY};
    border-top: 1px solid {GLASS_BORDER};
}}
QStatusBar::item {{
    border: none;
}}

QDialogButtonBox QPushButton {{
    min-width: 84px;
}}

/* =============================== Splitters =============================== */
QSplitter::handle {{
    background-color: transparent;
}}
QSplitter::handle:vertical {{
    height: 10px;
}}
QSplitter::handle:horizontal {{
    width: 10px;
}}

/* =============================== Form layout labels =============================== */
QFormLayout QLabel {{
    color: {C.TEXT_SECONDARY};
}}
"""
