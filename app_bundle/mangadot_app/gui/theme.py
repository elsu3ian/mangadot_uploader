"""Central visual theme for the MangaDot Uploader GUI.

Single source of truth for colors, spacing, typography, and the global
QSS stylesheet. Every screen imports from here instead of hardcoding
ad-hoc setStyleSheet() calls, so the whole app reads as one consistent
product instead of a pile of default Qt widgets.

The look is "dark glass": translucent panels with a bright top hairline over
the gradient backdrop (widgets.Backdrop, two soft light spots), glossy cyan
primary buttons with a glow. The panels are tint + hairline; glass.py can make the
window behind them really see-through. Popups, menus and cell editors stay opaque on
purpose.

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
# Multi-theme palette registry (see THEMES + set_theme + apply_theme)
DEFAULT_THEME_ID = "abyss"

_DARK_SEMANTICS = {
    "SUCCESS": "#4ADE80",
    "SUCCESS_SOFT": "#173626",
    "WARNING": "#FBBF24",
    "WARNING_SOFT": "#3a2f12",
    "DANGER": "#F87171",
    "DANGER_SOFT": "#3a1c1c",
    "VIOLET": "#A78BFA",
    "VIOLET_SOFT": "#2a2145",
    "VIOLET_SOFT_BORDER": "#4c3d80",
    "CRIMSON": "#DC143C",
    "CRIMSON_HOVER": "#E8395A",
    "CRIMSON_SOFT_BORDER": "#6b2436",
}

_LIGHT_SEMANTICS = {
    "SUCCESS": "#16A34A",
    "SUCCESS_SOFT": "#DCFCE7",
    "WARNING": "#D97706",
    "WARNING_SOFT": "#FEF3C7",
    "DANGER": "#DC2626",
    "DANGER_SOFT": "#FEE2E2",
    "VIOLET": "#7C3AED",
    "VIOLET_SOFT": "#EDE9FE",
    "VIOLET_SOFT_BORDER": "#C4B5FD",
    "CRIMSON": "#E11D48",
    "CRIMSON_HOVER": "#F43F5E",
    "CRIMSON_SOFT_BORDER": "#FDA4AF",
}

THEMES = {
    "abyss": {
        "label": "Abyssal Horizon",
        "is_light": False,
        "colors": {
            "BG_APP": "#0f1216",
            "BG_BASE": "#14181e",
            "BG_SURFACE": "#1a1f27",
            "BG_RAISED": "#212832",
            "BG_HOVER": "#262e3a",
            "BG_PRESSED": "#1a2029",
            "BG_INPUT": "#171c23",
            "BORDER": "#2a323e",
            "BORDER_SOFT": "#232a34",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#e8ecf1",
            "TEXT_SECONDARY": "#9aa5b3",
            "TEXT_MUTED": "#6b7686",
            "TEXT_DISABLED": "#4c5561",
            "TEXT_ON_ACCENT": "#062328",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#5CE1E6",
            "ACCENT_HOVER": "#7CEAEE",
            "ACCENT_PRESSED": "#3FC7CC",
            "ACCENT_SOFT": "#1c3438",
            "ACCENT_SOFT_BORDER": "#2f545a",
            "ROW_ALT": "#171c23",
            "ROW_HOVER": "#1f2731",
            "ROW_SELECTED": "#233842",
            "ROW_DUPLICATE": "#3a1f24",
            "ROW_DUPLICATE_HOVER": "#452530",
        },
        "primary_text": "#eafffb",
        "backdrop_top": "#0d1117",
        "backdrop_bottom": "#0a0d11",
        "glow_primary": (92, 225, 230, 46),
        "glow_secondary": (167, 139, 250, 30),
        "sidebar_top": "rgba(26, 32, 41, 215)",
        "sidebar_bottom": "rgba(16, 20, 26, 215)",
        "glass_panel": "rgba(24, 30, 38, 165)",
        "table_bg": "rgba(16, 20, 26, 175)",
        "input_bg": "rgba(8, 11, 15, 150)",
        "input_bg_focus": "rgba(8, 11, 15, 210)",
    },
    "crimson_forge": {
        "label": "Crimson Forge",
        "is_light": False,
        "colors": {
            "BG_APP": "#111114",
            "BG_BASE": "#16161b",
            "BG_SURFACE": "#1c1c23",
            "BG_RAISED": "#24242d",
            "BG_HOVER": "#2b2b36",
            "BG_PRESSED": "#1b1b22",
            "BG_INPUT": "#18181f",
            "BORDER": "#2e2e3a",
            "BORDER_SOFT": "#252530",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#f1f1f4",
            "TEXT_SECONDARY": "#a6a6b6",
            "TEXT_MUTED": "#747486",
            "TEXT_DISABLED": "#525260",
            "TEXT_ON_ACCENT": "#ffffff",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#F43F5E",
            "ACCENT_HOVER": "#FB7185",
            "ACCENT_PRESSED": "#E11D48",
            "ACCENT_SOFT": "#381822",
            "ACCENT_SOFT_BORDER": "#6d2638",
            "ROW_ALT": "#18181f",
            "ROW_HOVER": "#23202a",
            "ROW_SELECTED": "#3b1d28",
            "ROW_DUPLICATE": "#3f1a1f",
            "ROW_DUPLICATE_HOVER": "#4c2026",
        },
        "primary_text": "#fff1f2",
        "backdrop_top": "#141218",
        "backdrop_bottom": "#0b0b0e",
        "glow_primary": (244, 63, 94, 46),
        "glow_secondary": (245, 158, 11, 26),
        "sidebar_top": "rgba(28, 28, 35, 222)",
        "sidebar_bottom": "rgba(17, 17, 20, 222)",
        "glass_panel": "rgba(28, 28, 35, 172)",
        "table_bg": "rgba(18, 18, 23, 180)",
        "input_bg": "rgba(10, 10, 14, 155)",
        "input_bg_focus": "rgba(10, 10, 14, 215)",
    },
    "twilight_prism": {
        "label": "Twilight Prism",
        "is_light": False,
        "colors": {
            "BG_APP": "#0e0f1a",
            "BG_BASE": "#131524",
            "BG_SURFACE": "#191c30",
            "BG_RAISED": "#21253e",
            "BG_HOVER": "#292e4c",
            "BG_PRESSED": "#171a2b",
            "BG_INPUT": "#151829",
            "BORDER": "#2d3252",
            "BORDER_SOFT": "#242842",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#eceefe",
            "TEXT_SECONDARY": "#a2a7cb",
            "TEXT_MUTED": "#6f759c",
            "TEXT_DISABLED": "#4d5272",
            "TEXT_ON_ACCENT": "#0f0b1e",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#A78BFA",
            "ACCENT_HOVER": "#C4B5FD",
            "ACCENT_PRESSED": "#8B5CF6",
            "ACCENT_SOFT": "#28214a",
            "ACCENT_SOFT_BORDER": "#4c3f8a",
            "ROW_ALT": "#151728",
            "ROW_HOVER": "#1f2238",
            "ROW_SELECTED": "#2d2552",
            "ROW_DUPLICATE": "#3c1f2e",
            "ROW_DUPLICATE_HOVER": "#492537",
        },
        "primary_text": "#f5f3ff",
        "backdrop_top": "#101222",
        "backdrop_bottom": "#090a12",
        "glow_primary": (167, 139, 250, 50),
        "glow_secondary": (56, 189, 248, 28),
        "sidebar_top": "rgba(25, 28, 48, 220)",
        "sidebar_bottom": "rgba(14, 15, 26, 220)",
        "glass_panel": "rgba(25, 28, 48, 170)",
        "table_bg": "rgba(16, 18, 33, 178)",
        "input_bg": "rgba(9, 10, 19, 155)",
        "input_bg_focus": "rgba(9, 10, 19, 215)",
    },
    "verdant_pulse": {
        "label": "Verdant Pulse",
        "is_light": False,
        "colors": {
            "BG_APP": "#0b1210",
            "BG_BASE": "#101916",
            "BG_SURFACE": "#15221e",
            "BG_RAISED": "#1b2c27",
            "BG_HOVER": "#223630",
            "BG_PRESSED": "#14201c",
            "BG_INPUT": "#121c19",
            "BORDER": "#263c35",
            "BORDER_SOFT": "#1e302a",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#e6f4ef",
            "TEXT_SECONDARY": "#97b6ac",
            "TEXT_MUTED": "#65857b",
            "TEXT_DISABLED": "#465f57",
            "TEXT_ON_ACCENT": "#052e1e",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#34D399",
            "ACCENT_HOVER": "#6EE7B7",
            "ACCENT_PRESSED": "#10B981",
            "ACCENT_SOFT": "#15362b",
            "ACCENT_SOFT_BORDER": "#26634f",
            "ROW_ALT": "#121c19",
            "ROW_HOVER": "#1a2823",
            "ROW_SELECTED": "#1b3d31",
            "ROW_DUPLICATE": "#3a2024",
            "ROW_DUPLICATE_HOVER": "#47262b",
        },
        "primary_text": "#ecfdf5",
        "backdrop_top": "#0d1613",
        "backdrop_bottom": "#080d0b",
        "glow_primary": (52, 211, 153, 44),
        "glow_secondary": (45, 212, 191, 26),
        "sidebar_top": "rgba(21, 34, 30, 220)",
        "sidebar_bottom": "rgba(11, 18, 16, 220)",
        "glass_panel": "rgba(21, 34, 30, 170)",
        "table_bg": "rgba(14, 23, 20, 178)",
        "input_bg": "rgba(8, 14, 12, 155)",
        "input_bg_focus": "rgba(8, 14, 12, 215)",
    },
    "ivory_daybreak": {
        "label": "Ivory Daybreak",
        "is_light": True,
        "colors": {
            "BG_APP": "#f4f6f9",
            "BG_BASE": "#edf1f5",
            "BG_SURFACE": "#ffffff",
            "BG_RAISED": "#ffffff",
            "BG_HOVER": "#e2e8f0",
            "BG_PRESSED": "#cbd5e1",
            "BG_INPUT": "#ffffff",
            "BORDER": "#cbd5e1",
            "BORDER_SOFT": "#e2e8f0",
            "TEXT_BRIGHT": "#0f172a",
            "TEXT_PRIMARY": "#1e293b",
            "TEXT_SECONDARY": "#475569",
            "TEXT_MUTED": "#64748b",
            "TEXT_DISABLED": "#94a3b8",
            "TEXT_ON_ACCENT": "#ffffff",
            "TEXT_ON_SUCCESS": "#ffffff",
            "ACCENT": "#0891B2",
            "ACCENT_HOVER": "#0E7490",
            "ACCENT_PRESSED": "#06B6D4",
            "ACCENT_SOFT": "#cffafe",
            "ACCENT_SOFT_BORDER": "#67e8f9",
            "ROW_ALT": "#f8fafc",
            "ROW_HOVER": "#e0f2fe",
            "ROW_SELECTED": "#bae6fd",
            "ROW_DUPLICATE": "#fee2e2",
            "ROW_DUPLICATE_HOVER": "#fecaca",
        },
        "primary_text": "#ffffff",
        "backdrop_top": "#f8fafc",
        "backdrop_bottom": "#e9eef5",
        "glow_primary": (8, 145, 178, 28),
        "glow_secondary": (124, 58, 237, 18),
        "sidebar_top": "rgba(255, 255, 255, 232)",
        "sidebar_bottom": "rgba(241, 245, 249, 232)",
        "glass_panel": "rgba(255, 255, 255, 215)",
        "table_bg": "rgba(255, 255, 255, 235)",
        "input_bg": "rgba(255, 255, 255, 240)",
        "input_bg_focus": "#ffffff",
    },
    "amoled": {
        "label": "AMOLED Black",
        "is_light": False,
        "colors": {
            "BG_APP": "#000000",
            "BG_BASE": "#050507",
            "BG_SURFACE": "#0b0b0f",
            "BG_RAISED": "#121218",
            "BG_HOVER": "#1a1a22",
            "BG_PRESSED": "#0e0e14",
            "BG_INPUT": "#07070a",
            "BORDER": "#22222c",
            "BORDER_SOFT": "#17171f",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#f1f5f9",
            "TEXT_SECONDARY": "#94a3b8",
            "TEXT_MUTED": "#64748b",
            "TEXT_DISABLED": "#475569",
            "TEXT_ON_ACCENT": "#021822",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#38BDF8",
            "ACCENT_HOVER": "#7DD3FC",
            "ACCENT_PRESSED": "#0284C7",
            "ACCENT_SOFT": "#0c2536",
            "ACCENT_SOFT_BORDER": "#1e4d6b",
            "ROW_ALT": "#07070a",
            "ROW_HOVER": "#111824",
            "ROW_SELECTED": "#0f2c3f",
            "ROW_DUPLICATE": "#2b1218",
            "ROW_DUPLICATE_HOVER": "#3a1820",
        },
        "primary_text": "#f0f9ff",
        "backdrop_top": "#000000",
        "backdrop_bottom": "#000000",
        "glow_primary": (56, 189, 248, 0),
        "glow_secondary": (0, 0, 0, 0),
        "sidebar_top": "#000000",
        "sidebar_bottom": "#000000",
        "glass_panel": "#0a0a0d",
        "table_bg": "#050507",
        "input_bg": "#08080b",
        "input_bg_focus": "#0e0e13",
    },
    "catppuccin_mocha": {
        "label": "Catppuccin Mocha",
        "is_light": False,
        "colors": {
            "BG_APP": "#11111b",
            "BG_BASE": "#181825",
            "BG_SURFACE": "#1e1e2e",
            "BG_RAISED": "#313244",
            "BG_HOVER": "#45475a",
            "BG_PRESSED": "#27273a",
            "BG_INPUT": "#181825",
            "BORDER": "#45475a",
            "BORDER_SOFT": "#313244",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#cdd6f4",
            "TEXT_SECONDARY": "#a6adc8",
            "TEXT_MUTED": "#7f849c",
            "TEXT_DISABLED": "#585b70",
            "TEXT_ON_ACCENT": "#11111b",
            "TEXT_ON_SUCCESS": "#11111b",
            "ACCENT": "#CBA6F7",
            "ACCENT_HOVER": "#D9BEFA",
            "ACCENT_PRESSED": "#B48EF0",
            "ACCENT_SOFT": "#2f2645",
            "ACCENT_SOFT_BORDER": "#5b4986",
            "ROW_ALT": "#181825",
            "ROW_HOVER": "#28283d",
            "ROW_SELECTED": "#372e54",
            "ROW_DUPLICATE": "#3e222c",
            "ROW_DUPLICATE_HOVER": "#4d2a36",
        },
        "primary_text": "#f5e0dc",
        "backdrop_top": "#181825",
        "backdrop_bottom": "#11111b",
        "glow_primary": (203, 166, 247, 36),
        "glow_secondary": (137, 180, 250, 24),
        "sidebar_top": "rgba(24, 24, 37, 235)",
        "sidebar_bottom": "rgba(17, 17, 27, 235)",
        "glass_panel": "rgba(30, 30, 46, 210)",
        "table_bg": "rgba(24, 24, 37, 215)",
        "input_bg": "rgba(17, 17, 27, 195)",
        "input_bg_focus": "#181825",
    },
    "catppuccin_macchiato": {
        "label": "Catppuccin Macchiato",
        "is_light": False,
        "colors": {
            "BG_APP": "#181926",
            "BG_BASE": "#1e2030",
            "BG_SURFACE": "#24273a",
            "BG_RAISED": "#363a4f",
            "BG_HOVER": "#494d64",
            "BG_PRESSED": "#2c3047",
            "BG_INPUT": "#1e2030",
            "BORDER": "#494d64",
            "BORDER_SOFT": "#363a4f",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#cad3f5",
            "TEXT_SECONDARY": "#a5adcb",
            "TEXT_MUTED": "#8087a2",
            "TEXT_DISABLED": "#5b6078",
            "TEXT_ON_ACCENT": "#181926",
            "TEXT_ON_SUCCESS": "#181926",
            "ACCENT": "#8AADF4",
            "ACCENT_HOVER": "#A6C1F7",
            "ACCENT_PRESSED": "#6E95EB",
            "ACCENT_SOFT": "#27334f",
            "ACCENT_SOFT_BORDER": "#4b6294",
            "ROW_ALT": "#1e2030",
            "ROW_HOVER": "#2d3147",
            "ROW_SELECTED": "#2e3d5e",
            "ROW_DUPLICATE": "#40242e",
            "ROW_DUPLICATE_HOVER": "#502c38",
        },
        "primary_text": "#eff4ff",
        "backdrop_top": "#1e2030",
        "backdrop_bottom": "#181926",
        "glow_primary": (138, 173, 244, 36),
        "glow_secondary": (198, 160, 246, 24),
        "sidebar_top": "rgba(30, 32, 48, 235)",
        "sidebar_bottom": "rgba(24, 25, 38, 235)",
        "glass_panel": "rgba(36, 39, 58, 210)",
        "table_bg": "rgba(30, 32, 48, 215)",
        "input_bg": "rgba(24, 25, 38, 195)",
        "input_bg_focus": "#1e2030",
    },
    "catppuccin_latte": {
        "label": "Catppuccin Latte",
        "is_light": True,
        "colors": {
            "BG_APP": "#e6e9ef",
            "BG_BASE": "#eff1f5",
            "BG_SURFACE": "#ffffff",
            "BG_RAISED": "#ffffff",
            "BG_HOVER": "#dce0e8",
            "BG_PRESSED": "#ccd0da",
            "BG_INPUT": "#ffffff",
            "BORDER": "#bcc0cc",
            "BORDER_SOFT": "#ccd0da",
            "TEXT_BRIGHT": "#1e1e2e",
            "TEXT_PRIMARY": "#4c4f69",
            "TEXT_SECONDARY": "#5c5f77",
            "TEXT_MUTED": "#6c6f85",
            "TEXT_DISABLED": "#9ca0b0",
            "TEXT_ON_ACCENT": "#ffffff",
            "TEXT_ON_SUCCESS": "#ffffff",
            "ACCENT": "#8839EF",
            "ACCENT_HOVER": "#7328D6",
            "ACCENT_PRESSED": "#9E5BF4",
            "ACCENT_SOFT": "#ede2fc",
            "ACCENT_SOFT_BORDER": "#c4a0f7",
            "ROW_ALT": "#f4f6fa",
            "ROW_HOVER": "#ede9fe",
            "ROW_SELECTED": "#ddd6fe",
            "ROW_DUPLICATE": "#fee2e2",
            "ROW_DUPLICATE_HOVER": "#fecaca",
        },
        "primary_text": "#ffffff",
        "backdrop_top": "#eff1f5",
        "backdrop_bottom": "#e6e9ef",
        "glow_primary": (136, 57, 239, 24),
        "glow_secondary": (30, 102, 245, 18),
        "sidebar_top": "rgba(255, 255, 255, 232)",
        "sidebar_bottom": "rgba(230, 233, 239, 232)",
        "glass_panel": "rgba(255, 255, 255, 220)",
        "table_bg": "rgba(255, 255, 255, 235)",
        "input_bg": "rgba(255, 255, 255, 240)",
        "input_bg_focus": "#ffffff",
    },
    "dracula": {
        "label": "Dracula",
        "is_light": False,
        "colors": {
            "BG_APP": "#21222c",
            "BG_BASE": "#282a36",
            "BG_SURFACE": "#303341",
            "BG_RAISED": "#3b3e4f",
            "BG_HOVER": "#44475a",
            "BG_PRESSED": "#2c2e3b",
            "BG_INPUT": "#21222c",
            "BORDER": "#44475a",
            "BORDER_SOFT": "#363848",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#f8f8f2",
            "TEXT_SECONDARY": "#bdbfc9",
            "TEXT_MUTED": "#6272a4",
            "TEXT_DISABLED": "#4d5678",
            "TEXT_ON_ACCENT": "#21222c",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#BD93F9",
            "ACCENT_HOVER": "#D1B3FF",
            "ACCENT_PRESSED": "#A370F7",
            "ACCENT_SOFT": "#362b52",
            "ACCENT_SOFT_BORDER": "#634c99",
            "ROW_ALT": "#252732",
            "ROW_HOVER": "#343746",
            "ROW_SELECTED": "#3d335c",
            "ROW_DUPLICATE": "#44232c",
            "ROW_DUPLICATE_HOVER": "#552b36",
        },
        "primary_text": "#f8f8f2",
        "backdrop_top": "#282a36",
        "backdrop_bottom": "#1d1e27",
        "glow_primary": (189, 147, 249, 40),
        "glow_secondary": (255, 121, 198, 26),
        "sidebar_top": "rgba(40, 42, 54, 232)",
        "sidebar_bottom": "rgba(33, 34, 44, 232)",
        "glass_panel": "rgba(48, 51, 65, 200)",
        "table_bg": "rgba(33, 34, 44, 210)",
        "input_bg": "rgba(25, 26, 34, 195)",
        "input_bg_focus": "#1e1f29",
    },
    "nord": {
        "label": "Nord",
        "is_light": False,
        "colors": {
            "BG_APP": "#242933",
            "BG_BASE": "#2e3440",
            "BG_SURFACE": "#3b4252",
            "BG_RAISED": "#434c5e",
            "BG_HOVER": "#4c566a",
            "BG_PRESSED": "#333947",
            "BG_INPUT": "#272c36",
            "BORDER": "#4c566a",
            "BORDER_SOFT": "#3b4252",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#eceff4",
            "TEXT_SECONDARY": "#d8dee9",
            "TEXT_MUTED": "#8b97ad",
            "TEXT_DISABLED": "#616e88",
            "TEXT_ON_ACCENT": "#242933",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#88C0D0",
            "ACCENT_HOVER": "#9FD0DE",
            "ACCENT_PRESSED": "#6FB0C4",
            "ACCENT_SOFT": "#2d434f",
            "ACCENT_SOFT_BORDER": "#4f778c",
            "ROW_ALT": "#2b303b",
            "ROW_HOVER": "#394150",
            "ROW_SELECTED": "#334d5c",
            "ROW_DUPLICATE": "#45282e",
            "ROW_DUPLICATE_HOVER": "#573239",
        },
        "primary_text": "#eceff4",
        "backdrop_top": "#2e3440",
        "backdrop_bottom": "#222730",
        "glow_primary": (136, 192, 208, 34),
        "glow_secondary": (129, 161, 193, 24),
        "sidebar_top": "rgba(46, 52, 64, 235)",
        "sidebar_bottom": "rgba(36, 41, 51, 235)",
        "glass_panel": "rgba(59, 66, 82, 200)",
        "table_bg": "rgba(36, 41, 51, 210)",
        "input_bg": "rgba(30, 35, 44, 195)",
        "input_bg_focus": "#242933",
    },
    "tokyo_night": {
        "label": "Tokyo Night",
        "is_light": False,
        "colors": {
            "BG_APP": "#16161e",
            "BG_BASE": "#1a1b26",
            "BG_SURFACE": "#24283b",
            "BG_RAISED": "#292e42",
            "BG_HOVER": "#333952",
            "BG_PRESSED": "#1f2335",
            "BG_INPUT": "#16161e",
            "BORDER": "#3b4261",
            "BORDER_SOFT": "#292e42",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#c0caf5",
            "TEXT_SECONDARY": "#9aa5ce",
            "TEXT_MUTED": "#6c769e",
            "TEXT_DISABLED": "#565f89",
            "TEXT_ON_ACCENT": "#15161e",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#7AA2F7",
            "ACCENT_HOVER": "#9BB9FA",
            "ACCENT_PRESSED": "#5B8AF5",
            "ACCENT_SOFT": "#222c4a",
            "ACCENT_SOFT_BORDER": "#445a94",
            "ROW_ALT": "#191b26",
            "ROW_HOVER": "#24283b",
            "ROW_SELECTED": "#283457",
            "ROW_DUPLICATE": "#3d2029",
            "ROW_DUPLICATE_HOVER": "#4f2934",
        },
        "primary_text": "#ecf2ff",
        "backdrop_top": "#1a1b26",
        "backdrop_bottom": "#13131a",
        "glow_primary": (122, 162, 247, 42),
        "glow_secondary": (187, 154, 247, 26),
        "sidebar_top": "rgba(26, 27, 38, 232)",
        "sidebar_bottom": "rgba(22, 22, 30, 232)",
        "glass_panel": "rgba(36, 40, 59, 195)",
        "table_bg": "rgba(22, 22, 30, 205)",
        "input_bg": "rgba(17, 18, 26, 190)",
        "input_bg_focus": "#16161e",
    },
    "gruvbox_dark": {
        "label": "Gruvbox Dark",
        "is_light": False,
        "colors": {
            "BG_APP": "#1d2021",
            "BG_BASE": "#282828",
            "BG_SURFACE": "#32302f",
            "BG_RAISED": "#3c3836",
            "BG_HOVER": "#504945",
            "BG_PRESSED": "#2c2a29",
            "BG_INPUT": "#1d2021",
            "BORDER": "#504945",
            "BORDER_SOFT": "#3c3836",
            "TEXT_BRIGHT": "#fbf1c7",
            "TEXT_PRIMARY": "#ebdbb2",
            "TEXT_SECONDARY": "#d5c4a1",
            "TEXT_MUTED": "#a89984",
            "TEXT_DISABLED": "#7c6f64",
            "TEXT_ON_ACCENT": "#1d2021",
            "TEXT_ON_SUCCESS": "#1d2021",
            "ACCENT": "#FE8019",
            "ACCENT_HOVER": "#FA9E4B",
            "ACCENT_PRESSED": "#D65D0E",
            "ACCENT_SOFT": "#452a16",
            "ACCENT_SOFT_BORDER": "#8a4d22",
            "ROW_ALT": "#242424",
            "ROW_HOVER": "#3c3836",
            "ROW_SELECTED": "#4d321c",
            "ROW_DUPLICATE": "#45201e",
            "ROW_DUPLICATE_HOVER": "#592825",
        },
        "primary_text": "#fbf1c7",
        "backdrop_top": "#282828",
        "backdrop_bottom": "#18191a",
        "glow_primary": (254, 128, 25, 36),
        "glow_secondary": (250, 189, 47, 22),
        "sidebar_top": "rgba(40, 40, 40, 235)",
        "sidebar_bottom": "rgba(29, 32, 33, 235)",
        "glass_panel": "rgba(50, 48, 47, 210)",
        "table_bg": "rgba(29, 32, 33, 215)",
        "input_bg": "rgba(24, 26, 27, 200)",
        "input_bg_focus": "#1d2021",
    },
    "rose_pine": {
        "label": "Rosé Pine",
        "is_light": False,
        "colors": {
            "BG_APP": "#191724",
            "BG_BASE": "#1f1d2e",
            "BG_SURFACE": "#26233a",
            "BG_RAISED": "#2e2a45",
            "BG_HOVER": "#393552",
            "BG_PRESSED": "#211f32",
            "BG_INPUT": "#191724",
            "BORDER": "#403d52",
            "BORDER_SOFT": "#2a273f",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#e0def4",
            "TEXT_SECONDARY": "#908caa",
            "TEXT_MUTED": "#6e6a86",
            "TEXT_DISABLED": "#524f67",
            "TEXT_ON_ACCENT": "#191724",
            "TEXT_ON_SUCCESS": "#191724",
            "ACCENT": "#EBBCBA",
            "ACCENT_HOVER": "#F2CECC",
            "ACCENT_PRESSED": "#D89A97",
            "ACCENT_SOFT": "#3b2c37",
            "ACCENT_SOFT_BORDER": "#755264",
            "ROW_ALT": "#1d1b2b",
            "ROW_HOVER": "#2a2640",
            "ROW_SELECTED": "#3f2e3d",
            "ROW_DUPLICATE": "#45222d",
            "ROW_DUPLICATE_HOVER": "#572b38",
        },
        "primary_text": "#fff5f5",
        "backdrop_top": "#1f1d2e",
        "backdrop_bottom": "#15131f",
        "glow_primary": (235, 188, 186, 38),
        "glow_secondary": (196, 167, 231, 26),
        "sidebar_top": "rgba(31, 29, 46, 232)",
        "sidebar_bottom": "rgba(25, 23, 36, 232)",
        "glass_panel": "rgba(38, 35, 58, 200)",
        "table_bg": "rgba(25, 23, 36, 205)",
        "input_bg": "rgba(20, 18, 30, 190)",
        "input_bg_focus": "#191724",
    },
    "aquatic_glass": {
        "label": "Aquatic Glass",
        "is_light": False,
        "glass": "acrylic",         # see glass.py; Settings can choose another one or none
        "colors": {
            "BG_APP": "#0a1a26",
            "BG_BASE": "#0d202e",
            "BG_SURFACE": "#112838",
            "BG_RAISED": "#173346",
            "BG_HOVER": "#1c3d53",
            "BG_PRESSED": "#112a3b",
            "BG_INPUT": "#0e2231",
            "BORDER": "#24485f",
            "BORDER_SOFT": "#1b394c",
            "TEXT_BRIGHT": "#ffffff",
            "TEXT_PRIMARY": "#e6f6fb",
            "TEXT_SECONDARY": "#a9c9d6",
            "TEXT_MUTED": "#86a8b7",
            "TEXT_DISABLED": "#55727f",
            "TEXT_ON_ACCENT": "#04222c",
            "TEXT_ON_SUCCESS": "#052e16",
            "ACCENT": "#4FD8F7",
            "ACCENT_HOVER": "#7CE5FB",
            "ACCENT_PRESSED": "#2FBBDC",
            "ACCENT_SOFT": "#143d4f",
            "ACCENT_SOFT_BORDER": "#2a6179",
            "ROW_ALT": "#0e2231",
            "ROW_HOVER": "#163247",
            "ROW_SELECTED": "#1a435a",
            "ROW_DUPLICATE": "#3a1f2a",
            "ROW_DUPLICATE_HOVER": "#472634",
        },
        "primary_text": "#ecfcff",
        "backdrop_top": "#0a2233",
        "backdrop_bottom": "#061420",
        "glow_primary": (79, 216, 247, 44),
        "glow_secondary": (45, 212, 191, 34),
        "sidebar_top": "rgba(10, 32, 47, 150)",
        "sidebar_bottom": "rgba(6, 20, 31, 150)",
        "glass_panel": "rgba(12, 36, 52, 120)",
        "table_bg": "rgba(6, 22, 34, 130)",
        "input_bg": "rgba(4, 18, 28, 140)",
        "input_bg_focus": "rgba(4, 18, 28, 210)",
    },
}


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = str(hex_color or "").lstrip("#")
    if len(h) != 6:
        return (92, 225, 230)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def accent_rgba(alpha: int) -> str:
    r, g, b = _hex_to_rgb(Color.ACCENT)
    return f"rgba({r}, {g}, {b}, {int(alpha)})"


def accent_qcolor(alpha: int = 255) -> QColor:
    r, g, b = _hex_to_rgb(Color.ACCENT)
    return QColor(r, g, b, int(alpha))


def available_themes() -> list[tuple[str, str]]:
    """Returns ordered [(theme_id, display_name)] pairs."""
    return [(tid, spec["label"]) for tid, spec in THEMES.items()]


_ACTIVE_THEME_ID = DEFAULT_THEME_ID

GLASS_BG         = "rgba(255, 255, 255, 10)"
GLASS_BG_HOVER   = "rgba(255, 255, 255, 20)"
GLASS_BG_PRESSED = "rgba(255, 255, 255, 6)"
GLASS_BORDER     = "rgba(255, 255, 255, 20)"
GLASS_HILITE     = "rgba(255, 255, 255, 38)"
GLASS_PANEL      = "rgba(24, 30, 38, 165)"
SIDEBAR_TOP      = "rgba(26, 32, 41, 215)"
SIDEBAR_BOTTOM   = "rgba(16, 20, 26, 215)"
TABLE_BG         = "rgba(16, 20, 26, 175)"
INPUT_BG         = "rgba(8, 11, 15, 150)"
INPUT_BG_FOCUS   = "rgba(8, 11, 15, 210)"
PRIMARY_TEXT     = "#eafffb"
SUBTLE_BG        = "rgba(255, 255, 255, 5)"
SUBTLE_BORDER    = "rgba(255, 255, 255, 10)"
SCROLL_HANDLE    = "rgba(255, 255, 255, 30)"
ROW_ALT_TINT     = "rgba(255, 255, 255, 6)"

# Backdrop gradient + the two soft light spots behind the glass
BACKDROP_TOP     = "#0d1117"
BACKDROP_BOTTOM  = "#0a0d11"
GLOW_PRIMARY     = (92, 225, 230, 46)
GLOW_SECONDARY   = (167, 139, 250, 30)
GLOW_CYAN        = GLOW_PRIMARY
GLOW_VIOLET      = GLOW_SECONDARY


def get_theme_id() -> str:
    return _ACTIVE_THEME_ID


def is_light_theme(theme_id: str | None = None) -> bool:
    tid = theme_id or _ACTIVE_THEME_ID
    spec = THEMES.get(tid) or THEMES[DEFAULT_THEME_ID]
    return bool(spec.get("is_light"))


def set_theme(theme_id: str | None) -> str:
    """Switches active palette colors and module-level theme tokens."""
    global _ACTIVE_THEME_ID
    global GLASS_BG, GLASS_BG_HOVER, GLASS_BG_PRESSED, GLASS_BORDER, GLASS_HILITE
    global GLASS_PANEL, SIDEBAR_TOP, SIDEBAR_BOTTOM, TABLE_BG, INPUT_BG, INPUT_BG_FOCUS
    global PRIMARY_TEXT, SUBTLE_BG, SUBTLE_BORDER, SCROLL_HANDLE, ROW_ALT_TINT
    global BACKDROP_TOP, BACKDROP_BOTTOM, GLOW_PRIMARY, GLOW_SECONDARY, GLOW_CYAN, GLOW_VIOLET

    tid = str(theme_id or DEFAULT_THEME_ID).strip()
    if tid not in THEMES:
        tid = DEFAULT_THEME_ID
    spec = THEMES[tid]
    is_light = bool(spec.get("is_light"))
    sem = _LIGHT_SEMANTICS if is_light else _DARK_SEMANTICS

    merged = dict(sem)
    merged.update(spec["colors"])
    merged["BORDER_FOCUS"] = merged["ACCENT"]
    merged["INFO"] = merged["ACCENT"]
    for attr, val in merged.items():
        setattr(Color, attr, val)

    _ACTIVE_THEME_ID = tid
    PRIMARY_TEXT = spec["primary_text"]
    BACKDROP_TOP = spec["backdrop_top"]
    BACKDROP_BOTTOM = spec["backdrop_bottom"]
    GLOW_PRIMARY = spec["glow_primary"]
    GLOW_SECONDARY = spec["glow_secondary"]
    GLOW_CYAN = GLOW_PRIMARY
    GLOW_VIOLET = GLOW_SECONDARY
    SIDEBAR_TOP = spec["sidebar_top"]
    SIDEBAR_BOTTOM = spec["sidebar_bottom"]
    GLASS_PANEL = spec["glass_panel"]
    TABLE_BG = spec["table_bg"]
    INPUT_BG = spec["input_bg"]
    INPUT_BG_FOCUS = spec["input_bg_focus"]

    if is_light:
        GLASS_BG         = "rgba(15, 23, 42, 10)"
        GLASS_BG_HOVER   = "rgba(15, 23, 42, 22)"
        GLASS_BG_PRESSED = "rgba(15, 23, 42, 34)"
        GLASS_BORDER     = "rgba(15, 23, 42, 34)"
        GLASS_HILITE     = "rgba(255, 255, 255, 210)"
        SUBTLE_BG        = "rgba(15, 23, 42, 8)"
        SUBTLE_BORDER    = "rgba(15, 23, 42, 20)"
        SCROLL_HANDLE    = "rgba(15, 23, 42, 55)"
        ROW_ALT_TINT     = "rgba(15, 23, 42, 8)"
    else:
        GLASS_BG         = "rgba(255, 255, 255, 10)"
        GLASS_BG_HOVER   = "rgba(255, 255, 255, 20)"
        GLASS_BG_PRESSED = "rgba(255, 255, 255, 6)"
        GLASS_BORDER     = "rgba(255, 255, 255, 20)"
        GLASS_HILITE     = "rgba(255, 255, 255, 38)"
        SUBTLE_BG        = "rgba(255, 255, 255, 5)"
        SUBTLE_BORDER    = "rgba(255, 255, 255, 10)"
        SCROLL_HANDLE    = "rgba(255, 255, 255, 30)"
        ROW_ALT_TINT     = "rgba(255, 255, 255, 6)"

    return tid


_APPLYING_THEME = False


def apply_theme(app=None, theme_id: str | None = None, *, persist: bool = False) -> str:
    """Applies `theme_id` to `QApplication` (palette + QSS) and refreshes open widgets."""
    global _APPLYING_THEME
    import shiboken6
    from PySide6.QtWidgets import QApplication
    from .. import config as config_mod

    install_font_fallbacks()
    if theme_id is None:
        theme_id = config_mod.get_theme()
    resolved = set_theme(theme_id)
    if persist:
        config_mod.set_theme(resolved)

    qapp = app or QApplication.instance()
    if qapp is not None and not _APPLYING_THEME:
        _APPLYING_THEME = True
        try:
            qapp.setPalette(dark_palette())
            qapp.setStyleSheet(stylesheet())
            for w in list(qapp.allWidgets()):
                if not shiboken6.isValid(w):
                    continue
                refresh_fn = getattr(w, "apply_theme_colors", None)
                if callable(refresh_fn):
                    try:
                        refresh_fn()
                    except Exception:
                        pass
                elif shiboken6.isValid(w) and w.metaObject().className() == "Backdrop":
                    w.update()
        finally:
            _APPLYING_THEME = False
        from . import glass
        glass.refresh()
    return resolved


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


_FONT_FALLBACKS_INSTALLED = False

_WINDOWS_UI_FALLBACKS = [
    "Segoe UI",
    "Nirmala UI",
    "Ebrima",
    "Gadugi",
    "MV Boli",
    "Sylfaen",
    "Leelawadee UI",
    "Yu Gothic UI",
    "Malgun Gothic",
    "Microsoft YaHei UI",
    "Segoe UI Emoji",
    "Segoe UI Symbol",
]


def install_font_fallbacks() -> None:
    """Register Unicode fallback faces for Windows UI fonts so Indic, Ethiopic,
    Thaana, Canadian Syllabics, and CJK alt-titles never fall back to legacy
    .fon bitmap fonts like 8514oem under DirectWrite."""
    global _FONT_FALLBACKS_INSTALLED
    if _FONT_FALLBACKS_INSTALLED:
        return
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        return
    _FONT_FALLBACKS_INSTALLED = True
    try:
        available = set(QFontDatabase.families())
        subs = [f for f in _WINDOWS_UI_FALLBACKS if f in available]
        if subs:
            for primary in ("Segoe UI Variable", "Segoe UI"):
                QFont.insertSubstitutions(primary, [f for f in subs if f != primary])
    except Exception:
        pass


def base_font() -> QFont:
    """App-wide default font. Falls back gracefully through a short list
    of common, clean UI faces so this looks intentional on Windows,
    macOS, and Linux alike without bundling a font file."""
    install_font_fallbacks()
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
    """The app-wide QSS: glass panels over the gradient backdrop (see widgets.Backdrop).

    Nothing paints an opaque background by default: pages, stacks and scroll areas are
    transparent so the backdrop shows through, and every surface that must be solid
    (dialogs, menus, popups, tooltips) gets its own background below."""
    C = Color
    A = ASSETS.as_posix()
    light = is_light_theme()
    ar, ag, ab = _hex_to_rgb(C.ACCENT)
    hr, hg, hb = _hex_to_rgb(C.ACCENT_HOVER)
    dr, dg, db = _hex_to_rgb(C.DANGER)

    p_top = f"rgba({ar}, {ag}, {ab}, {230 if light else 70})"
    p_bot = f"rgba({ar}, {ag}, {ab}, {195 if light else 30})"
    p_bdr = f"rgba({ar}, {ag}, {ab}, {245 if light else 120})"
    p_top_hi = f"rgba({min(255, hr + 40)}, {min(255, hg + 40)}, {min(255, hb + 40)}, {200 if light else 160})"
    p_hov_top = f"rgba({hr}, {hg}, {hb}, {245 if light else 95})"
    p_hov_bot = f"rgba({hr}, {hg}, {hb}, {215 if light else 50})"
    p_hov_bdr = f"rgba({hr}, {hg}, {hb}, {255 if light else 180})"
    p_hov_hi = f"rgba({min(255, hr + 55)}, {min(255, hg + 55)}, {min(255, hb + 55)}, {230 if light else 200})"
    p_press = f"rgba({ar}, {ag}, {ab}, {210 if light else 85})"
    p_dis_fg = "rgba(255, 255, 255, 175)" if light else f"rgba(234, 255, 251, 80)"
    p_dis_bg = f"rgba({ar}, {ag}, {ab}, {70 if light else 12})"
    p_dis_bdr = f"rgba({ar}, {ag}, {ab}, {90 if light else 36})"

    d_fg = "#991b1b" if light else "#ffd6d6"
    d_bg = f"rgba({dr}, {dg}, {db}, {26 if light else 22})"
    d_bdr = f"rgba({dr}, {dg}, {db}, {130 if light else 90})"
    d_top_hi = f"rgba(255, 210, 210, {180 if light else 110})"
    d_hov_bg = f"rgba({dr}, {dg}, {db}, {46 if light else 45})"
    d_hov_bdr = f"rgba({dr}, {dg}, {db}, {200 if light else 160})"
    d_dis_fg = "rgba(153, 27, 27, 110)" if light else "rgba(255, 214, 214, 70)"
    d_dis_bg = f"rgba({dr}, {dg}, {db}, 8)"
    d_dis_bdr = f"rgba({dr}, {dg}, {db}, 35)"

    tab_sel_bg = f"rgba({ar}, {ag}, {ab}, {215 if light else 40})"
    tab_sel_fg = PRIMARY_TEXT
    tab_sel_bdr = f"rgba({ar}, {ag}, {ab}, {245 if light else 120})"
    sel_bg = f"rgba({ar}, {ag}, {ab}, {42 if light else 34})"
    sel_bdr = f"rgba({ar}, {ag}, {ab}, {150 if light else 110})"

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
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {C.BG_SURFACE}, stop:1 {C.BG_APP});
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
    background-color: {SUBTLE_BG};
    border-color: {SUBTLE_BORDER};
}}
QPushButton:focus {{
    border: 1px solid {C.ACCENT_SOFT_BORDER};
}}

QPushButton[variant="primary"] {{
    color: {PRIMARY_TEXT};
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {p_top}, stop:1 {p_bot});
    border: 1px solid {p_bdr};
    border-top: 1px solid {p_top_hi};
}}
QPushButton[variant="primary"]:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {p_hov_top}, stop:1 {p_hov_bot});
    border: 1px solid {p_hov_bdr};
    border-top: 1px solid {p_hov_hi};
}}
QPushButton[variant="primary"]:pressed {{
    background-color: {p_press};
}}
QPushButton[variant="primary"]:disabled {{
    color: {p_dis_fg};
    background-color: {p_dis_bg};
    border: 1px solid {p_dis_bdr};
}}

QPushButton[variant="danger"] {{
    color: {d_fg};
    background-color: {d_bg};
    border: 1px solid {d_bdr};
    border-top: 1px solid {d_top_hi};
}}
QPushButton[variant="danger"]:hover {{
    background-color: {d_hov_bg};
    border-color: {d_hov_bdr};
}}
QPushButton[variant="danger"]:disabled {{
    color: {d_dis_fg};
    background-color: {d_dis_bg};
    border: 1px solid {d_dis_bdr};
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
    background-color: {SUBTLE_BG};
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
    background-color: {GLASS_BG_HOVER};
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
    border-color: rgba({ar}, {ag}, {ab}, 100);
}}
QRadioButton[tile="true"]:checked {{
    background-color: rgba({ar}, {ag}, {ab}, 28);
    border: 1px solid rgba({ar}, {ag}, {ab}, 160);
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
        stop:0 rgba({ar}, {ag}, {ab}, 38), stop:1 rgba({ar}, {ag}, {ab}, 10));
    border: 1px solid rgba({ar}, {ag}, {ab}, 85);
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
        stop:0 {SIDEBAR_TOP}, stop:1 {SIDEBAR_BOTTOM});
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
    color: {tab_sel_fg};
    background-color: {tab_sel_bg};
    border: 1px solid {tab_sel_bdr};
}}

/* =============================== Tables =============================== */
QTableWidget, QTableView {{
    background-color: {TABLE_BG};
    alternate-background-color: {ROW_ALT_TINT};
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
    background-color: {sel_bg};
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
    background-color: {GLASS_BG};
}}
QListWidget::item:selected, QListView::item:selected {{
    background-color: {sel_bg};
    color: {C.TEXT_BRIGHT};
    border: 1px solid {sel_bdr};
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
    background: {SCROLL_HANDLE};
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
    background: {SCROLL_HANDLE};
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
    background-color: {SUBTLE_BORDER};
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
