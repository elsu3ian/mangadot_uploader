"""Offline unit and Qt widget tests for the live multi-theme engine."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

APP_BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_BUNDLE))

from mangadot_app import config as config_mod
from mangadot_app.gui import theme


class MultiThemeEngineTest(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self._orig_theme = theme.get_theme_id()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg_path = Path(self._tmp.name) / ".mangadot_uploader.json"

    def tearDown(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        theme.apply_theme(app, self._orig_theme or theme.DEFAULT_THEME_ID, persist=False)

    def test_custom_theme_registry_and_names(self):
        avail = dict(theme.available_themes())
        self.assertEqual(
            avail,
            {
                "abyss": "Abyssal Horizon",
                "crimson_forge": "Crimson Forge",
                "twilight_prism": "Twilight Prism",
                "verdant_pulse": "Verdant Pulse",
                "ivory_daybreak": "Ivory Daybreak",
                "amoled": "AMOLED Black",
                "catppuccin_mocha": "Catppuccin Mocha",
                "catppuccin_macchiato": "Catppuccin Macchiato",
                "catppuccin_latte": "Catppuccin Latte",
                "dracula": "Dracula",
                "nord": "Nord",
                "tokyo_night": "Tokyo Night",
                "gruvbox_dark": "Gruvbox Dark",
                "rose_pine": "Rosé Pine",
            },
        )
        self.assertGreaterEqual(len(avail), 12)
        # Ensure every registered theme activates and renders valid QSS/QPalette
        for tid in avail:
            resolved = theme.set_theme(tid)
            self.assertEqual(resolved, tid)
            qss = theme.stylesheet()
            self.assertIn(theme.Color.BG_APP, qss)
            pal = theme.dark_palette()
            self.assertEqual(pal.window().color().name().lower(), theme.Color.BG_APP.lower())

        # Ensure unknown theme id falls back cleanly to default
        self.assertEqual(theme.set_theme("nonexistent_theme"), theme.DEFAULT_THEME_ID)
        self.assertEqual(theme.get_theme_id(), "abyss")

    def test_set_theme_updates_palette_qss_and_removes_stale_cyan(self):
        theme.set_theme("crimson_forge")
        self.assertEqual(theme.Color.ACCENT, "#F43F5E")
        self.assertFalse(theme.is_light_theme())
        qss_dark = theme.stylesheet()
        self.assertIn("244, 63, 94", qss_dark)
        self.assertNotIn("92, 225, 230", qss_dark)
        self.assertNotIn("103, 232, 249", qss_dark)
        self.assertNotIn("#151b23", qss_dark)

        inp_qss = theme.dark_input_style()
        self.assertIn("#111114", inp_qss)
        self.assertIn("#F43F5E", inp_qss)

        # Light theme uses crisp light palette + contrasting teal accent
        theme.set_theme("ivory_daybreak")
        self.assertTrue(theme.is_light_theme())
        self.assertEqual(theme.Color.BG_APP, "#f4f6f9")
        self.assertEqual(theme.Color.ACCENT, "#0891B2")
        qss_light = theme.stylesheet()
        self.assertIn("8, 145, 178", qss_light)
        self.assertNotIn("92, 225, 230", qss_light)
        self.assertNotIn("103, 232, 249", qss_light)
        pal = theme.dark_palette()
        self.assertEqual(pal.window().color().name().lower(), "#f4f6f9")

    def test_live_apply_theme_updates_open_widgets_and_persists_config(self):
        from PySide6.QtWidgets import QApplication
        from mangadot_app.gui.settings_dialog import StartupSettingsDialog
        from mangadot_app.gui.widgets import GlowButton, StatusPill, StatCard, Backdrop

        app = QApplication.instance() or QApplication([])

        with patch.object(config_mod, "CONFIG_PATH", self.cfg_path):
            self.assertEqual(config_mod.get_theme(), "abyss")

            backdrop = Backdrop()
            pill = StatusPill("Pending", "info")
            btn = GlowButton("Upload")
            card = StatCard("12", "Tracked", kind="accent")
            dlg = StartupSettingsDialog()
            self.addCleanup(backdrop.close)
            self.addCleanup(pill.close)
            self.addCleanup(btn.close)
            self.addCleanup(card.close)
            self.addCleanup(dlg.close)

            emitted = []
            dlg.theme_changed.connect(emitted.append)

            # Switch via the Settings combo box to Crimson Forge
            idx = dlg.theme_combo.findData("crimson_forge")
            self.assertGreaterEqual(idx, 0)
            dlg.theme_combo.setCurrentIndex(idx)

            self.assertEqual(emitted, ["crimson_forge"])
            self.assertEqual(config_mod.get_theme(), "crimson_forge")
            self.assertEqual(theme.get_theme_id(), "crimson_forge")
            self.assertIn("#F43F5E", pill.styleSheet())
            self.assertIn("#F43F5E", card.value_label.styleSheet())
            self.assertEqual(btn._glow.color().red(), 244)
            self.assertIn("#F43F5E", dlg._dark_input_style)

            # Switch directly via apply_theme to Ivory Daybreak (light mode)
            theme.apply_theme(app, "ivory_daybreak", persist=True)
            self.assertEqual(config_mod.get_theme(), "ivory_daybreak")
            self.assertTrue(theme.is_light_theme())
            self.assertIn("#0891B2", pill.styleSheet())
            self.assertEqual(btn._glow.color().red(), 8)
            self.assertIn("#0891B2", app.styleSheet())

            # Rapidly cycle through every theme while widgets are open and some are deleted
            pill.deleteLater()
            for tid, _label in theme.available_themes():
                idx = dlg.theme_combo.findData(tid)
                self.assertGreaterEqual(idx, 0)
                dlg.theme_combo.setCurrentIndex(idx)
                app.processEvents()
            self.assertEqual(theme.get_theme_id(), theme.available_themes()[-1][0])


if __name__ == "__main__":
    unittest.main()
