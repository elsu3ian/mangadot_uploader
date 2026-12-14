# MangaDot Uploader (v3.0.0)

A multi-threaded batch uploader for [MangaDot.net](https://mangadot.net), available as a **PySide6 desktop GUI application** (`app_bundle/`) and an **interactive terminal CLI** (`mangadot.py`).

Both frontends authenticate cleanly with MangaDot Upload Tokens (plus an In-App Chromium Browser fallback in the GUI and browser cookie/CDP/debug-profile extraction in the CLI), upload `.cbz` / `.cb7` / `.cbr` / `.zip` / `.7z` / `.rar` archives up to 900 MiB in 20MB TUS chunks with byte-exact resume, support multi-group subfolders and mixed-group batches, provide title/number review and lossless CBZ optimization, and integrate with MangaBaka for creating missing series.

## Screenshots

### Desktop GUI

![Settings and Theme Selector](docs/screenshots/gui-settings-themes.jpg)
*Before-you-start Settings: manage Upload Tokens, proxies, auto-refresh, 14 live color themes, Upload History, and Dry Run mode.*

![Multi-Series Picker and Preview](docs/screenshots/gui-picker-queue.jpg)
*Manga Picker: drop or browse multi-series folders, search MangaDot titles, and inspect covers, metadata, rating, and synopsis.*

![Review Before Uploading](docs/screenshots/gui-title-review.jpg)
*Title & Number Review: inspect detected chapters across queued series, batch-clean titles, configure spreads, and reorder the queue.*

![Live Multi-Series Upload Progress](docs/screenshots/gui-upload-progress.jpg)
*Upload Progress: concurrent 20MB TUS uploads across your queued series with status filters, sorting controls, and per-chapter progress bars.*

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

## Key Features (v3.0.0)

### Authentication & Anti-Bot Resilience
- **Upload Token Primary Auth (GUI & CLI)**: Create named MangaDot Upload Tokens (`mdot_...`) with unlimited saved accounts, masked log/UI rendering, live verification, and mid-upload 401/403 recovery prompts. Tokens are persisted in SQLite (`uploader_state.db`) and shared between the GUI and CLI.
- **In-App Browser Login & Optional Auto-Refresh (GUI)**: Self-contained `QtWebEngine` login dialog lets you sign in and pass Cloudflare checks directly inside the app without reading external browser profiles. Enable optional silent session auto-refresh to renew expired in-app sessions mid-upload automatically.
- **Browser Cookie, CDP & Gecko Debug Login (CLI)**: Automatically reads active MangaDot cookies from Chrome, Firefox, Brave, Edge, Opera, Vivaldi, or Zen, with Chromium CDP mode and isolated Gecko debug-profile login (`-profile -no-remote`) for clearing Cloudflare challenges cleanly.
- **Proxy & RFC 7807 Classification**: HTTP/SOCKS proxy support with optional TLS bypass (`--proxy-no-verify`), rotating debug HTTP logs (`api_requests.log`), and smart handling of `problem+json` 403 errors (`csrf_origin_missing` retry vs Cloudflare challenge vs 401 session expiry).

### Multi-Series Queue, Archive Support & Attribution
- **Drag-and-Drop Multi-Series Queue (GUI)**: Drop a single series folder, a group-subfolder series, or an entire multi-series parent folder onto the Manga Picker. Switch between queued series, check match counts, or reorder upload sequence with the wrapping `SeriesSwitcherBar` (`◀` / `▶` controls).
- **Broader Archive Support (GUI & CLI)**: Supports `.cbz`, `.cb7`, `.cbr`, `.zip`, `.7z`, and `.rar` archives with magic-byte validation and a 900 MiB per-archive ceiling.
- **Bracket Tag & Group Subfolder Attribution**: Assigns scanlator groups automatically from `[Bracket]` tags or group subfolders (e.g., `Solo Leveling/Asura Scans [EN]/`), filters technical tags (`[1080p]`), queries `/api/groups/lookup` (with `filters=off` search fallback), and prompts cleanly for untagged chapters or unresolved folders.
- **Folder & Per-File Languages**: Reads language tags from subfolder names (`Asura Scans [EN]`, `Asura Scans (French)`, `Asura Scans - es`) or prompts interactively; override individual chapter languages or scanlator credits during review.
- **Skip Existing, Auto Volume Cover & Spread Stitching**: Pre-checks published, pending, and queued numbers on MangaDot (`--skip-existing`), auto-uploads page 1 as volume cover (`--volume-cover`), and enables double-page spread stitching (`--stitch-spreads`).

### Review, Upload Engine & Optimization
- **Pre-Upload Title & Number Review**: Sortable/editable chapter table (GUI) and interactive review menu (CLI) with live bulk find-and-replace previews, range syntax (`103-108,110,115-117`), duplicate-number highlights, and homoglyph normalization for Cyrillic/Greek look-alikes.
- **20MB Native TUS Resumable Engine & Rate Limiters**: Streams 20MB chunks with `HEAD /api/tus/{id}` offset recovery, byte-exact crash-safe resume (saving continuously during uploads and atomically tracking multi-series queues), shared `ReadRateLimiter` (`<= 30 rps`) + `WriteRateLimiter`, paced background `/complete`, and optional batched post-complete `/api/uploads/mine` verification.
- **Lossless CBZ & Image Optimizer**: Re-compresses `.cbz`/`.zip` images in-place or to `optimized/` using lossless `mozjpeg`/Pillow or bundled `pingo.exe` (with opt-in lossy quality settings).
- **MangaBaka Integration**: Search MangaBaka or paste a MangaBaka series link to prefill metadata and cover art and create missing manga titles directly on MangaDot.

### Desktop GUI Experience
- **Modern Glass Shell & 14 Live Themes**: Collapsible sidebar navigation, persistent window geometry with reset option, DPI-aware narrow-window wrapping, Unicode font fallbacks, and **14 selectable color themes**:
  - `abyss`, `crimson_forge`, `twilight_prism`, `verdant_pulse`, `ivory_daybreak`, `amoled`, `catppuccin_mocha`, `catppuccin_macchiato`, `catppuccin_latte`, `dracula`, `nord`, `tokyo_night`, `gruvbox_dark`, `rose_pine`
- **My Uploads Hub & Upload Reminders**: Two-tab `My uploads` view (accessible anytime from the sidebar or Startup Settings -> Upload History):
  - **Uploaded series**: Syncs your library and site approval/pending/rejected stats via `/api/uploads/mine/series` with a live rotating sync icon, debounced search, and 100-row pagination.
  - **Reminders**: Schedule daily, interval, or weekday upload reminders with source links and Windows tray notifications when due.
- **SQLite WAL Persistence**: History (`upload_history.db`), app state/tokens/paused uploads (`uploader_state.db`), image cache manifest (`image_manifest.db`), and reminders (`series_reminders.db`) live in SQLite WAL databases under `%LOCALAPPDATA%\MangaDotUploader\cache` (Windows) with automatic one-time migration from legacy `.json` files. **Clear cache** in Settings -> Network & App removes temporary files, and the history, reminders, settings or logins you tick.

### CLI-Specific Features
- **Rich Terminal Dashboard**: Live multi-bar progress display, animated spinners, real-time speed/ETA meters, and optional inline cover art via `chafa`.
- **Live Upload Controls**: Press `P` during an upload to pause and save exact byte offsets, or `:` to run per-file commands (`p 3`, `r 3`, `r all`, `c 4-6,9`).

## Repository Structure

- **`mangadot.py`**: Standalone terminal CLI uploader with PEP 723 metadata for zero-setup `uv run mangadot.py`.
- **`app_bundle/`**: Modular PySide6 desktop GUI source tree (`main.py`, `mangadot_app/`, `tests/`), `MangaDot Uploader.spec`, `build_exe.bat`, and bundled `pingo.exe`.
- **`tools/release.py`**: Builds and signs releases (see [Cutting a Release](#cutting-a-release)).
- **`Setup_Runtime.bat`**: 1-click provisioner that sets up `.venv` (if Python 3.12+ exists) or downloads an isolated portable Python 3.12 runtime into `runtime/` and installs CLI + GUI dependencies.
- **`Start MangaDot GUI.bat`**: 1-click launcher for the desktop GUI.
- **`Run MangaDot Uploader.bat`**: Smart launcher for the CLI (`uv` -> `runtime/` -> `.venv` -> system Python).

## Installation & Setup

### 1. 1-Click Windows Setup (No Python Required)
1. Clone or download this repository.
2. Double-click **`Start MangaDot GUI.bat`** (GUI) or **`Run MangaDot Uploader.bat`** (CLI), or run **`Setup_Runtime.bat`** directly.
3. On first launch, confirm automatic setup to create an isolated `.venv` or download a portable Python 3.12 runtime into `runtime/`.

#### Updates

The GUI looks for a new version at most once a day and shows a banner when there is one. **Update and restart** downloads it, checks that it was signed by this project, closes the uploader, replaces the program files and opens it again. If the new version does not start, the previous one is put back.

- Only program files are replaced. `runtime/`, `.venv/`, `chapters/`, your own files and `%LOCALAPPDATA%\MangaDotUploader` are left alone. The previous version's files are kept in `.update\backup`, and `.update\helper.log` says what happened.
- **What's new** in the sidebar shows the newest release and the full changelog. **Check for updates** and the switch for the daily check are in Settings -> Network & App. The check sends no token, cookie or account data, and uses the proxy you entered.
- Git checkouts (use `git pull`) and `.exe` builds only get the notice and a link.
- Version 3.0.0 and older have no updater: download the next version by hand once.

### 2. Manual Installation (Power Users / macOS / Linux)
```bash
git clone https://github.com/elsu3ian/mangadot_uploader.git
cd mangadot_uploader

# CLI only:
pip install -r requirements.txt

# Both GUI and CLI:
pip install -r requirements.txt -r app_bundle/requirements.txt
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
This creates an isolated `.venv-build`, installs `app_bundle\requirements.txt` + `pyinstaller`, and builds `app_bundle\dist\MangaDot Uploader.exe` using `MangaDot Uploader.spec` (including `PySide6.QtWebEngineCore`/`QtWebEngineWidgets`, `QtSvg`, `pingo.exe`, and `mozjpeg_lossless_optimization`).

## Usage Overview

### GUI Flow
1. Double-click **`Start MangaDot GUI.bat`** (or run `python app_bundle/main.py`).
2. **Settings (optional before login)**: Configure Upload Tokens, 14 themes, proxy/SSL debugging, optimizer defaults, or open **My uploads -> Open** straight from Settings using your active token.
3. **Sign in**: Select or add an Upload Token (`mdot_...`), or click **Sign in with In-App Browser**.
4. **Manga Picker**: Browse or drag & drop a series folder (or a multi-series parent folder), match each queued series on MangaDot (or create via MangaBaka), and configure chapter naming + spread stitching / volume cover / skip-existing options.
5. **Attribution -> Subset -> Review -> Upload -> Summary**: Assign group folders or `[Bracket]` tags, optionally filter chapter ranges, clean titles/numbers in the review grid, and upload sequentially across your queued series.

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
- Group-subfolder layouts skip `--optimize` / chained optimization with a notice; optimize individual group folders beforehand if needed.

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
| `--pingo` | Use bundled `pingo.exe` on Windows instead of Python/mozjpeg. |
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

For the project owner. Pushing a tag runs [release.yml](.github/workflows/release.yml), which tests the code and creates the GitHub release with a program zip and a signed `latest.json`, the file installed copies look for.

### One-time setup: the signing key

Installed copies only accept updates signed with your key. Until a public key is in `version.py`, releases cannot be built and the app only shows a link to the release page.

1. In a Command Prompt: `pip install cryptography`
2. `python tools/release.py keygen --out "%USERPROFILE%\mangadot-signing-key.pem"`. This saves the private key outside the project and prints the public key.
3. Put the printed `UPDATE_PUBLIC_KEYS` line in `app_bundle/mangadot_app/version.py` and commit it.
4. Back up the private key somewhere safe and offline. If you lose it, installed copies can no longer update themselves and everyone needs a manual download. If someone else gets it, they can sign updates too.
5. Give the key to GitHub, so releases are signed automatically. In the repository settings:
   - Environments -> New environment, named `release`.
   - Deployment branches and tags -> Selected branches and tags -> add a rule with ref type **Tag** and the pattern `v*`. Only release tags can then use the key.
   - Environment secrets -> add `UPDATE_SIGNING_KEY` with the whole content of the key file, including the BEGIN and END lines. Do not add it as a repository secret, which every branch could read.
   - Optional: turn on Required reviewers and add yourself, to approve each release before it is signed.

   Anyone who can push a `v*` tag can now get a release signed, so use two-factor login and be careful who gets write access. To sign on your own PC instead, leave the secret out: each release then waits as a draft (step 5 below).

### Every release

1. Set the new version in `app_bundle/mangadot_app/version.py` and in `mangadot.py` (`__version__` and the banner at the top), and update it in both README files.
2. In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD`. Users see this text under What's new.
3. Commit, then run `python tools/release.py check --tag vX.Y.Z`.
4. `git push`, then `git tag vX.Y.Z` and `git push origin vX.Y.Z`. Do not create the release on the GitHub website; the workflow does that.
5. Only without the secret, when you sign on your PC: when the workflow is done, finish the draft release (with the [GitHub CLI](https://cli.github.com)):
   ```bat
   gh release download vX.Y.Z --dir dist
   python tools/release.py sign --dir dist --key "%USERPROFILE%\mangadot-signing-key.pem"
   gh release upload vX.Y.Z dist\latest.json
   gh release edit vX.Y.Z --draft=false --latest
   ```
   Use a new, empty `dist` folder each time.

To withdraw a bad release, publish a fixed one with a higher version. Installed copies never go back to a lower version by themselves.

## Credits & License

Originally forked from [@darwin-256/mangadot_uploader](https://github.com/darwin-256/mangadot_uploader) and expanded into MangaDot Uploader v3.0.0. See [CHANGELOG.md](CHANGELOG.md) for the full release history.

Distributed under the [MIT License](LICENSE).
