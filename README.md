# MangaDot Uploader (v3.2.1)

A multi-threaded batch uploader for [MangaDot.net](https://mangadot.net), available as a **PySide6 desktop GUI application** (`app_bundle/`) and an **interactive terminal CLI** (`mangadot.py`).

Both frontends authenticate cleanly with MangaDot Upload Tokens (plus an In-App Chromium Browser fallback in the GUI and browser cookie/CDP/debug-profile extraction in the CLI), upload `.cbz` / `.cb7` / `.cbr` / `.zip` / `.7z` / `.rar` archives up to 900 MiB in 20MB TUS chunks with byte-exact resume, support multi-group subfolders and mixed-group batches, provide title/number review and lossless compression, and integrate with MangaBaka for creating missing series.

## Screenshots

### Desktop GUI

![Start Page](docs/screenshots/gui-start-page.jpg)
*Start page: upload chapters, compress files, or go on with what you did last.*

![Profile](docs/screenshots/gui-profile.jpg)
*Profile: shown once after you sign in. Click your name on the start page to see it again.*

![Settings](docs/screenshots/gui-settings-themes.jpg)
*Settings: 15 color themes and window glass. Tokens, compression, proxy and updates are here too.*

![Multi-Series Picker and Preview](docs/screenshots/gui-picker-queue.jpg)
*Manga Picker: drop one or more series folders, search MangaDot and check the cover and details before you continue.*

![Review Before Uploading](docs/screenshots/gui-title-review.jpg)
*Review: fix titles and numbers for every series and change the upload order.*

![Pick the Pages to Stitch](docs/screenshots/gui-stitch-pages.jpg)
*Stitch pages: double pages that were cut in two are found for you. Click a page to stitch it to the next one, or a pair to take it apart.*

![Live Multi-Series Upload Progress](docs/screenshots/gui-upload-progress.jpg)
*Upload: every chapter has its own progress bar, speed and pause button.*

![Summary of a Paused Upload](docs/screenshots/gui-summary.jpg)
*Summary: what is uploaded, and what is saved for later.*

![Image Compressor](docs/screenshots/gui-compressor.jpg)
*Image compressor: make images, comics and videos smaller, or convert them. No account needed.*

![What's New](docs/screenshots/gui-whats-new.jpg)
*What's new: the latest release, with the full changelog one click away.*

![Clear Cache](docs/screenshots/gui-clear-cache.jpg)
*Clear cache: tick what you want to remove.*

### Terminal CLI

![CLI Interactive Setup and Cover Preview](docs/screenshots/cli-setup-dashboard.jpg)
*Interactive CLI (`mangadot.py`): shares the same Upload Token store, renders inline cover art via `chafa`, and guides series/group setup.*

## Which Version Should I Use?

| Feature / Role | Desktop GUI App (`app_bundle/`) | Terminal CLI (`mangadot.py`) |
|:---|:---|:---|
| **Best For** | Windows desktop workflows & visual queueing | Power users, scripting, headless servers, macOS/Linux |
| **Install / Run** | `Start MangaDot GUI.bat` or build `.exe` via `build_exe.bat` | `Run MangaDot Uploader.bat`, `uv run mangadot.py`, or `python mangadot.py` |
| **Authentication** | Upload Tokens + In-App QtWebEngine Browser (with optional silent refresh) | Upload Tokens (shared SQLite store) + Browser cookies / CDP / Gecko profile |
| **Multi-Series** | Drag-and-drop multi-series parent folders with queue bar & reorder arrows | `--library DIR` interactive picker + single-series batch flow |
| **Storage** | SQLite WAL databases in `%LOCALAPPDATA%\MangaDotUploader\cache` | Shared `uploader_state.db` tokens + `~/.mangadot_*.json` CLI state |

## Key Features (v3.2.1)

### Authentication & Anti-Bot Resilience
- **Upload Token Primary Auth (GUI & CLI)**: Create named MangaDot Upload Tokens (`mdot_...`) with unlimited saved accounts, masked log/UI rendering, live verification, and mid-upload 401/403 recovery prompts. One refused request doesn't stop the upload: it checks your login, slows down and tries again. Tokens are saved in SQLite (`uploader_state.db`) and shared between the GUI and CLI. On Windows only your own Windows account can read them, and they are only ever sent to MangaDot.
- **In-App Browser Login & Optional Auto-Refresh (GUI)**: Self-contained `QtWebEngine` login dialog lets you sign in and pass Cloudflare checks directly inside the app without reading external browser profiles. Enable optional silent session auto-refresh to renew expired in-app sessions mid-upload automatically.
- **Browser Cookie, CDP & Gecko Debug Login (CLI)**: Automatically reads active MangaDot cookies from Chrome, Firefox, Brave, Edge, Opera, Vivaldi, or Zen, with Chromium CDP mode and isolated Gecko debug-profile login (`-profile -no-remote`) for clearing Cloudflare challenges cleanly.
- **Proxy & RFC 7807 Classification**: HTTP/SOCKS proxy support with optional TLS bypass (`--proxy-no-verify`), rotating debug HTTP logs (`api_requests.log`), and smart handling of `problem+json` 403 errors (`csrf_origin_missing` retry vs Cloudflare challenge vs 401 session expiry).

### Multi-Series Queue, Archive Support & Attribution
- **Drag-and-Drop Multi-Series Queue (GUI)**: Drop a single series folder, a group-subfolder series, or an entire multi-series parent folder onto the Manga Picker. Switch between queued series, check match counts, or reorder upload sequence with the wrapping `SeriesSwitcherBar` (`◀` / `▶` controls).
- **Broader Archive Support (GUI & CLI)**: Supports `.cbz`, `.cb7`, `.cbr`, `.zip`, `.7z`, and `.rar` archives with magic-byte validation and a 900 MiB per-archive ceiling. Damaged archives are reported before the upload.
- **Bracket Tag & Group Subfolder Attribution**: Assigns scanlator groups automatically from `[Bracket]` tags or group subfolders (e.g., `Solo Leveling/Asura Scans [EN]/`), filters technical tags (`[1080p]`), queries `/api/groups/lookup` (with `filters=off` search fallback), and prompts cleanly for untagged chapters or unresolved folders.
- **Folder & Per-File Languages**: Reads language tags from subfolder names (`Asura Scans [EN]`, `Asura Scans (French)`, `Asura Scans - es`) or prompts interactively; override individual chapter languages or scanlator credits during review.
- **Skip Existing, Auto Volume Cover & Spread Stitching**: Pre-checks published, pending, and queued numbers on MangaDot (`--skip-existing`), auto-uploads page 1 as volume cover (`--volume-cover`), and enables double-page spread stitching (`--stitch-spreads`). In the GUI you can see every page first and pick which ones are stitched.

### Review, Upload Engine & Compression
- **Pre-Upload Title & Number Review**: Sortable/editable chapter table (GUI) and interactive review menu (CLI) with live bulk find-and-replace previews, range syntax (`103-108,110,115-117`), duplicate-number highlights, and homoglyph normalization for Cyrillic/Greek look-alikes.
- **20MB Native TUS Resumable Engine & Rate Limiters**: Streams 20MB chunks with `HEAD /api/tus/{id}` offset recovery, byte-exact crash-safe resume (saving continuously during uploads and atomically tracking multi-series queues), shared `ReadRateLimiter` (`<= 30 rps`) + `WriteRateLimiter`, paced background `/complete`, and optional batched post-complete `/api/uploads/mine` verification.
- **Pause, Resume & Several Windows**: Pause an upload or a single chapter and go on later, even after a crash or an expired login. In the GUI every window saves its own upload (Ctrl+N opens another one), and the start page offers to resume it. A chapter that you changed in the meantime starts over, so old and new pages are never mixed.
- **MangaDot Compression (on by default)**: Before a chapter is uploaded, its pages go through MangaDot's own image settings (WebP quality 82, lossless for black and white). Pages that are already WebP or AVIF are only compressed losslessly. Pages or chapters that wouldn't get smaller are uploaded as they are, and your files are never changed. `.cbr`, `.rar`, `.cb7` and `.7z` are included when 7-Zip is installed, and are sent as `.cbz`. Turn it off in Settings -> Compression or with `--no-mangadot-compression`.
- **Image Compressor & Converter**: Shrink any image, comic, video or folder without logging in, or convert images from any format to any other. Lossless, "looks the same", your own quality or a target file size. Crop, turn, mirror, stretch or smart resize, cut double pages in two, compare before and after side by side, and see what you have saved so far. Videos need [ffmpeg](https://ffmpeg.org/) (`winget install Gyan.FFmpeg`). Open it from Settings, with `Image Compressor.bat`, or with `--compress` in the CLI.
- **MangaBaka Integration**: Search MangaBaka or paste a MangaBaka series link to prefill metadata and cover art and create missing manga titles directly on MangaDot.

### Desktop GUI Experience
- **Modern Glass Shell & 15 Live Themes**: Collapsible sidebar navigation, persistent window geometry with reset option, DPI-aware narrow-window wrapping, Unicode font fallbacks, and **15 selectable color themes**:
  - `abyss`, `crimson_forge`, `twilight_prism`, `verdant_pulse`, `ivory_daybreak`, `amoled`, `catppuccin_mocha`, `catppuccin_macchiato`, `catppuccin_latte`, `dracula`, `nord`, `tokyo_night`, `gruvbox_dark`, `rose_pine`, `aquatic_glass`
- **Start Page**: Upload, compress, preview or resume from one place. It signs in with your saved token in the background, and you can come back to it during an upload. Your name opens your MangaDot profile, which is also shown once after signing in (Settings -> Account turns that off).
- **Glass Windows**: On Windows 11 every theme can be see-through: Blur, Acrylic, Mica or Mica Alt, under Settings -> Appearance.
- **My Uploads Hub & Upload Reminders**: Two-tab `My uploads` view (accessible anytime from the start page or the sidebar):
  - **Uploaded series**: Syncs your library and site approval/pending/rejected stats via `/api/uploads/mine/series` with a live rotating sync icon, debounced search, and 100-row pagination.
  - **Reminders**: Schedule daily, interval, or weekday upload reminders with source links and Windows tray notifications when due.
- **SQLite WAL Persistence**: History (`upload_history.db`), app state/tokens/paused uploads (`uploader_state.db`), and reminders (`series_reminders.db`) live in SQLite WAL databases under `%LOCALAPPDATA%\MangaDotUploader\cache` (Windows) with automatic one-time migration from legacy `.json` files.
- **Saved Choices**: The manga picker and review screen remember what you picked last time (type, language, threads, naming mode, verification, spread stitching and its preview).
- **In-App Updates & What's New**: Tells you when a new version is out and can install it for you. What's new above `My uploads` shows the latest release and the full changelog.
- **Clear Cache**: Settings -> Updates and data -> Clear cache. Pick what to remove: temporary files, paused uploads, upload history, reminders, settings or saved logins.

### CLI-Specific Features
- **Rich Terminal Dashboard**: Live multi-bar progress display, animated spinners, real-time speed/ETA meters, and optional inline cover art via `chafa`.
- **Live Upload Controls**: Press `P` during an upload to pause and save exact byte offsets, or `:` to run per-file commands (`p 3`, `r 3`, `r all`, `c 4-6,9`).

## Repository Structure

- **`mangadot.py`**: Standalone terminal CLI uploader with PEP 723 metadata for zero-setup `uv run mangadot.py`.
- **`app_bundle/`**: Modular PySide6 desktop GUI source tree (`main.py`, `mangadot_app/`, `tests/`), `compressor_app.py` (the compressor alone), `MangaDot Uploader.spec`, and `build_exe.bat`.
- **`tools/release.py`**: Builds and signs releases (see [Cutting a Release](#cutting-a-release)).
- **`Setup_Runtime.bat`**: Sets everything up by hand: a `.venv` if Python 3.12+ exists, otherwise a portable Python 3.12 in `runtime/`, with the CLI and GUI packages. The launchers run it by themselves when needed.
- **`Start MangaDot GUI.bat`**: 1-click launcher for the desktop GUI.
- **`Image Compressor.bat`**: Opens only the image compressor, without the uploader or a login. You can drop files on it.
- **`Run MangaDot Uploader.bat`**: Smart launcher for the CLI (`uv` -> `runtime/` -> `.venv` -> the PC's Python).

## Installation & Setup

### 1. 1-Click Windows Setup (No Python Required)
1. Clone or download this repository.
2. Double-click **`Start MangaDot GUI.bat`** (GUI) or **`Run MangaDot Uploader.bat`** (CLI), or run **`Setup_Runtime.bat`** directly.
3. The launchers first look for Python 3.12+ and every package on your PC. If it is all there, the app just opens. If anything is missing, a portable Python with all packages is installed into `runtime/`, once and without asking (about 110 MB to download, 300 MB on disk). Your PC's own Python isn't changed.
4. The browser for **Sign in with In-App Browser** is not part of that. The app offers to download it (169 MB, 460 MB on disk) the first time you use it. With an Upload Token you never need it.

#### Updates

The GUI checks for a new version every time you open it and shows a banner when there is one. Click **Update and restart** and it does the rest. If the new version doesn't start, the old one comes back.

- Your chapters, settings, `runtime/`, `.venv/` and your own files are not touched. The old program files are kept in `.update\backup`, and the log is in `.update\helper.log`.
- You can check by hand or turn off the automatic check in Settings -> Updates and data. No token, cookie or account data is sent, and it uses the proxy you entered.
- If you cloned with git, use `git pull`. `.exe` builds only show a link to the new version.
- 3.0.0 and older don't have the updater. Download 3.1.0 or newer by hand once.

### 2. Manual Installation (Power Users / macOS / Linux)
```bash
git clone https://github.com/elsu3ian/mangadot_uploader.git
cd mangadot_uploader

# CLI only:
pip install -r requirements.txt

# Both GUI and CLI:
pip install -r requirements.txt -r app_bundle/requirements.txt

# The same with the in-app sign-in browser:
pip install -r requirements.txt -r app_bundle/requirements.txt PySide6
```
> **Tip:** With [uv](https://docs.astral.sh/uv/), run `uv run mangadot.py` with zero manual environment setup.

*(Optional)* Install `chafa` for terminal cover art preview:
- Windows: `winget install hpjansson.Chafa`
- macOS: `brew install chafa`
- Linux: `sudo apt install chafa`

### 3. Build a Standalone Windows `.exe` (Optional)
If you want a single-file GUI executable without distributing Python:
```bat
cd app_bundle
build_exe.bat
```
This creates an isolated `.venv-build`, installs `app_bundle\requirements.txt` + `PySide6` + `pyinstaller`, and builds `app_bundle\dist\MangaDot Uploader.exe` using `MangaDot Uploader.spec` (including `PySide6.QtWebEngineCore`/`QtWebEngineWidgets`, `QtSvg`, `oxipng`, and `mozjpeg_lossless_optimization`).

## Usage Overview

### GUI Flow
1. Double-click **`Start MangaDot GUI.bat`** (or run `python app_bundle/main.py`).
2. **Start page**: Click **Upload chapters** or drop a folder on it. **Preview without uploading** shows how your files are read without an account. Themes, tokens, proxy and compression are under **Settings**.
3. **Sign in**: Happens by itself with a saved Upload Token. The first time, add one (`mdot_...`) or click **Sign in with In-App Browser**.
4. **Manga Picker**: Browse or drag & drop a series folder (or a multi-series parent folder), match each queued series on MangaDot (or create via MangaBaka), and configure chapter naming + spread stitching / volume cover / skip-existing options.
5. **Attribution -> Subset -> Review -> Upload -> Summary**: Assign group folders or `[Bracket]` tags, optionally filter chapter ranges, clean titles/numbers in the review grid, pick the double pages to stitch if you want, and upload sequentially across your queued series. If you pause, resume from the start page.

### Uploading Several Groups at Once

Put each group's chapters in a subfolder named after the group, then select the manga folder itself:

```text
Solo Leveling/
├── Asura Scans [EN]/      -> group "Asura Scans", English
├── Toomics [es]/          -> group "Toomics", Spanish
├── Official/              -> group "Official", prompts for language
├── EN/                    -> treated as a language folder, not a group
├── ch0001.cbz             -> loose chapters: prompts for group and language
└── ch0003.cbz
```

- Exact subfolder matches resolve automatically against MangaDot's group directory; language suffixes like `[EN]`, `(French)`, or ` - es` are stripped before lookup.
- Identical chapter numbers across different group subfolders are allowed (not flagged as duplicates).
- Group-subfolder layouts skip `--optimize` with a notice; optimize individual group folders beforehand if needed.

## Complete CLI Options Table

| Flag | Description |
|:---|:---|
| `-h`, `--help` | Show command-line help menu. |
| `--dry-run` | Scan directory and parse chapter numbers without uploading. |
| `--library <DIR>` | Open interactive manga picker inside a parent library directory. |
| `--optimize [DIR]` | Losslessly optimize images in `.cbz`/`.zip` archives, then continue into upload. |
| `--optimize-only [DIR]` | Optimize archives standalone without logging in or uploading. |
| `--optimize-replace` | Overwrite original archives in place (requires confirmation) instead of saving to `optimized/`. |
| `--optimize-lossy` | Opt-in lossy mode for higher compression (modifies pixel data). |
| `--optimize-jpeg-quality <1-95>` | JPEG quality for lossy mode (default: 85). |
| `--optimize-webp-quality <1-100>` | WebP quality for lossy mode (default: 85). |
| `--optimize-threads <N>` | Number of archives to optimize in parallel (default: 4). |
| `--mangadot-compression` / `--no-mangadot-compression` | Compress chapters with MangaDot's settings before uploading (default: on; remembered across runs). |
| `--compress <PATHS...>` | Compress or convert images, comics and folders without uploading. `--compress --help` lists its options. |
| `--skip-existing` / `--no-skip-existing` | Skip (or keep) chapters/volumes already on MangaDot without prompting. |
| `--stitch-spreads` / `--no-stitch-spreads` | Toggle double-page spread stitching (remembered across runs). |
| `--volume-cover` / `--no-volume-cover` | For volumes, set page 1 of each archive as the volume cover. |
| `--verify-timeout <SECONDS>` | Timeout for post-complete verification confirmation (default: 60s). |
| `--skip-verification` / `--no-verify` | Skip post-upload batched verification polling. |
| `--verify` | Enable post-upload batched verification polling (default). |
| `--proxy <URL>` | Tunnel HTTP/HTTPS traffic through an HTTP/SOCKS proxy. |
| `--proxy-no-verify` | Disable SSL certificate verification for TLS-intercepting proxies. |
| `--debug` | Log HTTP request/response traffic to rotating `api_requests.log`. |
| `--refresh-uv-cache` | Clear `uv`'s cached environment and re-resolve PEP 723 dependencies. |

## Cutting a Release

Only for the repo owner. Push a `v*` tag and [release.yml](.github/workflows/release.yml) runs the tests, builds the zip, signs it and makes the GitHub release.

### One-time setup: the signing key

The app only installs updates signed with your key.

1. In a Command Prompt: `pip install cryptography`
2. `python tools/release.py keygen --out "%USERPROFILE%\mangadot-signing-key.pem"`. The private key is saved there and the public key is printed.
3. Put the printed `UPDATE_PUBLIC_KEYS` line in `app_bundle/mangadot_app/version.py` and commit it.
4. Back up the private key somewhere offline. If you lose it, nobody can update from the app anymore. If someone steals it, they can sign updates as you.
5. Add the key to GitHub, in the repo settings:
   - Environments -> New environment, name it `release`.
   - Deployment branches and tags -> Selected branches and tags -> add a **Tag** rule with the pattern `v*`.
   - Environment secrets -> add `UPDATE_SIGNING_KEY` and paste the whole key file, with the BEGIN and END lines. Don't add it as a repository secret, every branch can read those.
   - Optional: turn on Required reviewers and add yourself, then you approve each release before it gets signed.

Anyone who can push a `v*` tag can get a release signed, so turn on two-factor login and be careful who gets write access. If you want to sign on your own PC, skip the secret. The release then stays a draft until you do step 5 below.

### Every release

1. Change the version in `app_bundle/mangadot_app/version.py`, `mangadot.py` (`__version__` and the banner at the top) and both README files.
2. In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD`. Users see this text in What's new.
3. Commit, then run `python tools/release.py check --tag vX.Y.Z`.
4. `git push`, then `git tag vX.Y.Z` and `git push origin vX.Y.Z`. Don't make the release on the GitHub website, the workflow does it.
5. Only if you sign on your PC: wait for the workflow, then run this with the [GitHub CLI](https://cli.github.com). Use a new empty `dist` folder each time.
   ```bat
   gh release download vX.Y.Z --dir dist
   python tools/release.py sign --dir dist --key "%USERPROFILE%\mangadot-signing-key.pem"
   gh release upload vX.Y.Z dist\latest.json
   gh release edit vX.Y.Z --draft=false --latest
   ```

If a release is bad, put out a fixed one with a higher version. The app never goes back to a lower version.

## 🤝 Credits & Acknowledgments

This project began as a fork of the original single-file CLI uploader created by [@darwin-256](https://github.com/darwin-256/mangadot_uploader). Their original script established the core approach this tool still builds on: browser-cookie session cloning, User-Agent spoofing to bypass Cloudflare, and resumable chunked uploads over the TUS protocol.

Since then, the project has been substantially rewritten and extended: a full interactive terminal dashboard, mixed-group batching, ghost-chapter verification, homoglyph-safe filename parsing, an interactive title/number review pass, CDP-based cookie extraction for Chromium browsers, and a standalone desktop GUI application, among many other changes documented in the [changelog](https://github.com/elsu3ian/mangadot_uploader/blob/main/CHANGELOG.md).

## License

Distributed under the [MIT License](LICENSE).
