"""Offline unit and Qt widget tests for the live multi-theme engine."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP_BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_BUNDLE))

from mangadot_app import config as config_mod
from mangadot_app.gui import glass, theme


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
                "aquatic_glass": "Aquatic Glass",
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

    def test_button_icons_follow_the_theme(self):
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication
        from mangadot_app.gui.widgets import action_button, glyph_icon
        app = QApplication.instance() or QApplication([])
        theme.apply_theme(app, "abyss")
        button, other = action_button("Open", glyph="open"), action_button("Busy", glyph="open")
        self.addCleanup(button.close)
        self.addCleanup(other.close)
        other.setIcon(QIcon())
        if button.icon().isNull():
            self.skipTest("the icon font is not available")
        theme.apply_theme(app, "ivory_daybreak")
        self.assertEqual(button.icon().cacheKey(), glyph_icon("open", theme.Color.TEXT_PRIMARY, 16).cacheKey())
        self.assertTrue(other.icon().isNull())


class GlassTest(unittest.TestCase):
    """What can be tested without a real desktop: which glass is used and what a window is told."""

    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self._patch(config_mod, "CONFIG_PATH", Path(tmp.name) / "config.json")
        self.addCleanup(theme.apply_theme, self.app, theme.get_theme_id())
        theme.apply_theme(self.app, "abyss")

    def _patch(self, owner, name, value):
        p = patch.object(owner, name, value)
        p.start()
        self.addCleanup(p.stop)

    def _windows(self, build, transparency=True):
        self._patch(glass, "supported", lambda: build >= 22000)
        self._patch(glass, "_windows_setting", lambda _name: transparency)
        self._patch(glass.sys, "getwindowsversion", lambda: SimpleNamespace(build=build))

    def test_settings_come_before_the_theme(self):
        self.assertEqual(glass.chosen(), "")
        theme.set_theme("aquatic_glass")
        self.assertEqual(glass.chosen(), "acrylic")
        for kind, wanted in (("mica", "mica"), ("off", ""), ("nonsense", ""), ("", "acrylic")):
            config_mod.set_window_glass(kind)
            self.assertEqual(glass.chosen(), wanted)

    def test_only_what_this_windows_can_show(self):
        for build, transparency, wanted in ((22631, True, "mica"), (22000, True, "old_acrylic"), (19045, True, ""), (22631, False, "")):
            with self.subTest(build=build, transparency=transparency):
                config_mod.set_window_glass("mica")
                self._windows(build, transparency)
                self.assertEqual(glass.current(), wanted)

    def test_a_window_becomes_glass_and_back(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from mangadot_app.gui.widgets import Backdrop
        self._patch(glass._Glass, "_ask_windows", lambda _self: None)
        window = QWidget()
        glass.attach(window)
        backdrop = Backdrop()
        QVBoxLayout(window).addWidget(backdrop)
        window.resize(200, 200)
        window.show()
        self.assertEqual(window.grab().toImage().pixelColor(2, 2).alpha(), 255)
        self._windows(22631)
        closed = []
        self.app.lastWindowClosed.connect(lambda: closed.append(1))
        config_mod.set_window_glass("blur")
        glass.refresh()
        self.app.processEvents()
        self.assertTrue(glass.is_glass(backdrop) and window.testAttribute(Qt.WA_TranslucentBackground) and window.isVisible())
        config_mod.set_window_glass("off")
        glass.refresh()
        self.app.processEvents()
        self.assertFalse(glass.is_glass(backdrop) or window.testAttribute(Qt.WA_TranslucentBackground))
        self.assertTrue(window.isVisible() and self.app.quitOnLastWindowClosed())
        count = len(glass._windows)
        window.close()
        window.deleteLater()
        self.app.sendPostedEvents(None, 52)         # DeferredDelete
        self.assertEqual(len(glass._windows), count - 1)

    def test_the_choice_in_settings_is_saved(self):
        from mangadot_app.gui.settings_dialog import StartupSettingsDialog
        dialog = StartupSettingsDialog()
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.glass_combo.currentData(), "")
        dialog.glass_combo.setCurrentIndex(dialog.glass_combo.findData("mica_alt"))
        self.assertEqual(config_mod.get_window_glass(), "mica_alt")


if __name__ == "__main__":
    unittest.main()
