# MangaDot Uploader: Desktop GUI (`app_bundle`)

Modular PySide6 desktop GUI for MangaDot Uploader **v3.2.1**.

## Setup & Running

Install GUI dependencies (or run `..\Start MangaDot GUI.bat` from the repo root for zero-config setup):
```bash
pip install -r requirements.txt
python main.py
```

### Building a Standalone Windows `.exe`
Run `build_exe.bat` inside this folder. It provisions an isolated `.venv-build`, installs `requirements.txt` + `PySide6` + `pyinstaller`, and builds `dist\MangaDot Uploader.exe` from `MangaDot Uploader.spec` (collecting `PySide6.QtWebEngineCore`, `PySide6.QtWebEngineWidgets`, `PySide6.QtSvg`, `PySide6.QtSvgWidgets`, `PySide6.QtNetwork`, `mangadot_app/assets`, `oxipng`, and `mozjpeg_lossless_optimization`).

## Runtime Data Location
All persistent GUI state lives in the per-user app-data directory (`%LOCALAPPDATA%\MangaDotUploader\cache` on Windows; `$XDG_DATA_HOME/MangaDotUploader/cache` or `~/.local/share/MangaDotUploader/cache` on Linux; `~/Library/Application Support/MangaDotUploader/cache` on macOS) in SQLite WAL databases with automatic one-time migration from legacy `.json` files:
- `uploader_state.db`: app settings, window geometry, paused upload resume & queue state, and Upload Tokens (shared with CLI `mangadot.py`).
- `upload_history.db`: synced uploaded series history and per-series upload buckets.
- `series_reminders.db`: recurring series reminders and notification lock state.

To delete any of it, use Settings -> Updates and data -> Clear cache.

## Running Tests
From `app_bundle/`:
```bash
python -m unittest discover -s tests -t .
```
The update tests also need `pip install cryptography`. For headless/CI environments, set `QT_QPA_PLATFORM=offscreen` and `PYTHONUTF8=1`. The tests use a temporary app-data folder, so your own settings are not touched.

## Architecture (`mangadot_app/`)
- **Core modules:** `auth.py`, `batch_job.py`, `compressor.py` (image compressor and MangaDot compression, shared with the CLI), `compressor_jpeg.py` (lossless crop, turn and mirror of JPEGs), `compressor_video.py` (videos, through ffmpeg), `compressor_stitch.py` (finds and joins double pages), `compressor_history.py`, `config.py`, `debugging.py`, `net.py`, `parser.py`, `reminders.py`, `secret_store.py` (keeps tokens unreadable on disk, shared with the CLI), `storage.py` (Clear cache), `tokens.py`, `uploader.py`, `util.py`.
- **Updates:** `version.py` (the version, and the public key updates must be signed with), `updates.py` (check, download, verify, unpack), `ed25519.py` (signature check without extra packages), `update_helper.py` (the separate process that swaps the files while the app is closed, with rollback), `gui/update_ui.py` (banner and What's new).
- **GUI screens & widgets (`mangadot_app/gui/`):**
  - `theme.py` (glass QSS + 15 live themes + Unicode font registration), `glass.py` (see-through windows on Windows 11), `widgets.py` (`Card`, `FlowLayout`, `SeriesSwitcherBar`, `StatCard`, `rotating_glyph_frames`, etc.)
  - `home_page.py` (the start page), `profile_page.py` (your MangaDot profile after signing in), `settings_dialog.py` (Settings: Account, Appearance, Compression, Network, Updates and data), `clear_cache_dialog.py`, `compressor_window.py` (also an app of its own, `compressor_app.py`), `compressor_dialogs.py`, `stitch_dialog.py` (pick the pages to stitch)
  - `login_screen.py` & `web_login_dialog.py` (Upload Token primary auth + In-App `QtWebEngine` login & silent session refresh)
  - `browser_setup.py` & `../browser_part.py` (download the browser for that login when it is first needed)
  - `picker_screen.py` & `multi_step_hosts.py` (single/multi-series folder browsing & drag-and-drop, MangaBaka creation, multi-series wizard hosts)
  - `group_config_dialog.py`, `folder_language_dialog.py`, `subset_picker_screen.py`, `title_review_screen.py`
  - `upload_progress_screen.py`, `summary_screen.py`
  - `my_uploads_screen.py`, `upload_history_dialog.py`, `reminder_notifier.py`
- **`main.py`:** Wires the main wizard stack, single/multi-series queue advancement, the start page and background sign-in, the preview without uploading, crash/thread lifecycle hooks, and tray reminder alerts.
