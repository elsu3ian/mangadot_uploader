# Changelog

All notable changes to this project will be documented in this file.

## [3.2.1] - 2026-12-25

### Changed
- **Smaller Install (GUI):** A new install takes about 300 MB instead of 1 GB, and downloads about 110 MB instead of 270. Most of it was the browser for signing in without an Upload Token. The app offers to download it (169 MB) the first time you click Sign in with In-App Browser. If you have it already, nothing changes.
  - The packages are not kept a second time in pip's cache anymore.

## [3.2.0] - 2026-12-25

### Added
- **Start Page (GUI):** The app opens on a start page instead of the Settings window. Upload chapters, compress or convert files, resume a paused upload and see what you uploaded last. You can drop a folder on it to start right away.
  - It signs in by itself with your saved token. The sign-in window only opens when it is needed, and has a close button now.
  - "Start page" in the sidebar takes you back at any time. Your upload goes on, and one click returns to it.
  - New window (Ctrl+N) uploads another series at the same time.
- **Pick Which Pages to Stitch (GUI):** Tick "Preview and pick the pages" next to "Stitch double-page spreads" on the review screen, and you see every page before the upload. Double pages that were cut in two are found and stitched already. Click a page to stitch it to the next one, or click a pair to take it apart.
  - The reading direction, right to left or left to right, is found out by itself and can be changed.
  - Only what you picked is stitched, on your PC, and your files are never changed. With the preview off, MangaDot looks for the double pages itself, as before.
  - Works with cbz and zip, and with cbr, rar, cb7 and 7z if 7-Zip is installed. The choice is remembered, and paused uploads keep your picks.
- **MangaDot Compression (GUI & CLI):** Every chapter now goes through MangaDot's own image settings before it is uploaded: WebP at quality 82, lossless for black and white pages, metadata removed. Pages that are already WebP or AVIF are only compressed losslessly, so they never lose quality a second time. A page that wouldn't get smaller is uploaded as it is, and if the whole chapter doesn't get smaller the original file is sent. Your files are never changed.
  - It is on by default. Turn it off in Settings -> Compression, or with `--no-mangadot-compression` in the CLI.
  - Works with cbz and zip, and with cbr, rar, cb7 and 7z if 7-Zip is installed. Those four are sent as cbz.
  - Paused and interrupted uploads continue with the same compressed file.
  - The temporary copies count as "Paused upload" in Clear cache.
- **Image Compressor (GUI & CLI):** Shrink or convert any image, comic or folder without uploading or logging in. Open it from Settings -> Compression, with `Image Compressor.bat`, or with `python mangadot.py --compress <files or folders>`.
  - Four modes to make files smaller: lossless, looks the same, your own quality, or fit a file size.
  - Saves as WebP, AVIF, JPEG or PNG, or tries them and keeps the smallest. JPEG XL and HEIC work too if `pillow-jxl-plugin` or `pillow-heif` is installed.
  - A fifth mode converts any image to any other format, larger or not: also GIF, BMP, TIFF, JPEG 2000, ICO, ICNS, TGA, DDS, QOI, PPM, PCX, SGI, PDF and EPS. It opens PSD, CUR, XPM and more on top of those. With ffmpeg it also opens HEIC and writes JPEG XL without the plugins.
  - Makes videos smaller too, if ffmpeg is installed: H.264, H.265 or AV1, on the processor or the graphics card, in all four modes. You can trim them (without loss in lossless mode), cut black bars off, change the size, frames and sound, turn them into a GIF, animated WebP or JPEG XL, and save single frames.
  - JPEGs are cropped, turned and mirrored without any loss.
  - "Looks the same" has three levels, and lossless can allow differences nobody can see, which makes black and white pages 10 to 20% smaller.
  - Metadata can be removed, kept, or kept without the location.
  - Coloured letters and lines stay sharper in WebP.
  - Can also crop, turn, mirror or stretch pictures, limit the width and height, cut off plain borders and reduce the shades of black and white pages.
  - Double pages can be cut in two, in right-to-left or left-to-right reading order.
  - Smart resize shrinks scans that were enlarged to the size their own detail needs, and leaves sharp pages as they are. It has three strengths.
  - Compare shows before and after side by side or with a line you can drag, and can mark every changed pixel or only changed colours. It also compares any two files you select, videos, and pictures that were resized or cropped.
  - The list shows small pictures of the files and what was saved. You can pause, paste with Ctrl+V, remove files with Delete and drag results out.
  - History shows how much you have saved in total and on each day.
  - Turns folders of images into cbz files.
  - Results go to a `compressed` folder, or to one you choose, with the subfolders kept. Replacing the originals is possible too: it is off by default, asks first and moves the originals to the Recycle Bin.
  - `Image Compressor.bat` opens it as an app of its own, without the uploader.
  - The options are on four pages, and a dot marks the pages where you changed something. Ctrl+O adds files, Ctrl+Enter starts, Enter compares and Ctrl+1 to Ctrl+4 switch pages.
- **Glass Windows (GUI):** Windows can show what is behind them, blurred. Choose Blur, Acrylic, Mica or Mica Alt under Settings -> Appearance. It works with every color theme and needs Windows 11.
- **Aquatic Glass Theme (GUI):** A deep sea theme that comes with acrylic glass.

### Changed
- **New Look (GUI):** Every screen matches the start page now: open pages with thin lines between the parts instead of boxes inside boxes, plain titles, flat buttons and tables that are easier to read. A long line sets the sidebar apart from the page. Everything is still where it was.
- **Profile Page (GUI):** Shown once after signing in, before your first upload, with your cover, picture, level and numbers. Click your name on the start page to open it at any time. Turn it off with "Show my profile after signing in" under Settings -> Account. If you had it off, it stays off.
- **New Settings Window (GUI):** Five pages with a list on the left: Account, Appearance, Compression, Network, and Updates and data. Themes and glass are pictures you click. Everything is saved at once, only a proxy waits for Done.
- **Preview Without Uploading (GUI):** The new name for Dry run. It ends on the start page.
- **Paused Uploads (GUI):** Resume, delete it, or choose "Not now" and keep it.
- **Automatic Setup (GUI & CLI):** The launchers check your PC for Python and every package. If anything is missing they install it all into the `runtime` folder without asking, and leave your PC's own Python alone.
- **One Compression Tab (GUI):** Replaces the CBZ Optimizer tab in Settings. The compressor does what the optimizer did, for more kinds of files.
- **CLI Optimizer:** `--optimize` and `--optimize-only` use the new compressor, so PNG and WebP pages can come out smaller than before.
- **Saved Uploads (GUI):** Every window saves its own upload, also when you open the program twice. The start page offers the newest one that no window has open.
- **Upload Tokens (GUI & CLI):** On Windows, saved tokens can only be read by your own Windows account. Older versions of the uploader on the same PC can't read them any more, so add your token there again if you still use one.
- **Update Check (GUI & CLI):** The uploader looks for a new version every time you open it, not once a day.
- **Compressor Output (GUI & CLI):** A `compressed` folder is never taken for a scanlator group.

### Removed
- **Pingo (GUI & CLI):** The built-in compressor makes files as small or smaller, so `pingo.exe` is gone and the download is about 1 MB smaller. `--pingo` is still accepted and uses the built-in compressor.

### Fixed
- **Paused Chapters Counted as Uploaded (GUI):** Pause and then Done marked every chapter as uploaded, and the app later offered to skip the ones that were missing. The summary now shows how many are uploaded and how many are saved for later.
- **Expired Login (GUI):** When the login expired during an upload, the chapters still waiting were dropped without a word. They are uploaded after you sign in again, or saved if you don't. In a queue the next series no longer overwrites them.
- **Wrong Manga (GUI):** With two windows open, pausing and resuming in one could send its chapters to the manga of the other, and finishing one deleted the saved upload of the other.
- **Changed Files (GUI & CLI):** A chapter that was changed during a pause was uploaded as a mix of the old and the new file. It starts over now. One that changes while it is being sent fails and tells you why, and one that got shorter is no longer called uploaded when only a part was sent.
- **Lost Tokens and Settings (GUI & CLI):** If the saved tokens or settings couldn't be read for a moment, the next change wiped the rest.
- **Cancelled Chapters (GUI & CLI):** A cancelled chapter was uploaded anyway after a pause. In the CLI, one was recorded as uploaded after you retried another.
- **Single Paused Chapters (GUI):** A chapter you paused on its own was lost when the others finished.
- **Broken Pages (GUI & CLI):** MangaDot leaves out pages that are no real pictures, and never shows a chapter that has nothing else, but the uploader called both uploaded. Broken pages are named before the upload now. A chapter that MangaDot doesn't show after it was sent counts as failed, and trying it again is safe: if it was only late, it is found as already there.
- **Frozen Window in Big Uploads (GUI):** With 100 chapters or more the upload screen could freeze for up to 3 seconds at a time.
- **Damaged JPEGs (GUI & CLI):** Some damaged JPEGs closed the whole program while compressing. They are left as they are now.
- **Login Sent to Other Sites (GUI & CLI):** The token was also sent when a cover or profile picture was on another site. Only MangaDot gets it now.
- **Back During a Resumed Upload (GUI):** The window got stuck. Back leads to the start page now, and in a queue to the review or the summary. After a cancel or a pause, the review leaves out what is already uploaded.
- **Skip Files Already on MangaDot (GUI):** The button never showed up.
- **Queue Summary (GUI):** After cancelling a queue, chapters that were never sent were counted as uploaded.
- **Language of the Last Folder (GUI):** After a folder with a language in its name, the next folder without one got the same language. Folders called No, It or my are no longer taken for languages (GUI & CLI).
- **Chapter Numbers (GUI & CLI):** `12 - Step 3.cbz` was read as chapter 3 and `12 - Sleep 2.cbz` as chapter 2. If you change a number on the review screen, "Chapter 1" in the title follows it (GUI).
- **Rejected Chapters in Big Uploads (GUI & CLI):** In uploads of more than 100 files, only the newest 100 were checked. The others were shown as uploaded even if MangaDot had refused them.
- **Damaged cb7 and cbr Files (GUI & CLI):** They are reported before the upload.
- **Several Groups in One Folder (GUI):** The upload history mixed them up, so chapter 5 of one group could count as chapter 5 of another.
- **Unfinished Batches (GUI & CLI):** After an unexpected error the next batch waited forever. After a cancel (GUI) or an expired login, MangaDot is told that the chapters already sent are complete.
- **Proxy Passwords (GUI & CLI):** They could show up in error messages.
- **Leftover Sign-in Browsers (GUI & CLI):** They stayed open on PCs without `wmic`.
- **Setup (GUI & CLI):** `Setup_Runtime.bat` works in folders with an apostrophe in their name, and checks that the Python it downloads is signed by the Python Software Foundation.
- **Cut Off Buttons (GUI):** The buttons in the sign-in window, in the list of upload reminders and in the upload table were cut off at the edge.
- **Logo (GUI):** The white part of the logo could not be seen in light themes.
- **Theme Switch (GUI):** Button icons and two titles in Settings could not be seen after switching from a dark to a light theme.
- **Animated Pages (GUI & CLI):** The optimizer cut animated WebP and PNG pages down to one frame. They are left alone now.

## [3.1.0] - 2026-12-18

### Added
- **In-App Updates (GUI):** The uploader checks GitHub for a new version once a day and shows a banner. Click Update and restart and it downloads the new version, checks the signature, swaps the files and opens again. If the new version doesn't start, the old one comes back.
  - Your chapters, settings, `runtime/` and `.venv/` are not touched. It won't update while an upload or the optimizer is running.
  - Git checkouts and `.exe` builds only get the notice and a link.
  - 3.0.0 and older don't have the updater, so you need to download this version by hand once.
- **What's New (GUI):** New button above My uploads. Shows what changed in the newest release, and Full changelog shows every version. It also opens once after an update.
- **Clear Cache (GUI):** No need to find the cache folder and delete it yourself anymore. Go to Settings -> Network & App -> Clear cache and tick what you want gone: temporary files, paused upload, upload history, reminders, settings or saved logins. Only temporary files are ticked by default.
- **Update Notice (CLI):** Prints one line at startup when a new version is out.

### Fixed
- **Uploads Stopping to Ask for a Token (GUI & CLI):** One 401/403 (like a Cloudflare block page) used to stop the whole upload and mark your token invalid. Now it checks if your login still works, waits a bit, uses fewer threads and tries again. You only get asked for a token when the login is really dead or Cloudflare won't stop blocking. If the login is fine but uploads keep getting refused, the upload pauses and you can resume with the same token.
- **Batch Completion (GUI & CLI):** The last "complete" call is tried again after a 401/403 instead of being dropped.
- **Optimizer Freeze (GUI):** Optimizing before an upload could get stuck on the last archive with Continue locked. Fixed. One broken archive also doesn't stop the rest anymore (GUI & CLI).
- **Pingo (GUI & CLI):** Archives with hundreds of pages don't fail with "filename or extension is too long" anymore. Archive paths can't write outside the temp folder, and a pingo crash shows as an error instead of "Skipped".
- **Choices Not Saved (GUI):** The manga picker forgot Upload as, chapter naming mode, custom regex, the bracket option, verify timeout and Skip verification. They are saved now, as soon as you change them. A language guessed from a folder name doesn't replace your own choice, and each series in a queue keeps its own type and language.
- **Stitch Double-Page Spreads (GUI):** The checkbox on the review screen is saved now. Before, saving it failed with an error.
- **Title Picker (GUI):** If you apply a title to only some files, the row now shows the new title and how many files changed. Sometimes it kept showing the old one.
- **Title Column (GUI):** On the upload screen, the Title column disappeared in a normal-size window. It stays visible now.

## [3.0.0] - 2026-12-03

### Added
- **Upload Token Primary Auth & Multi-Token Manager (GUI & CLI):** Authenticate with named MangaDot Upload Tokens (`mdot_...`) stored in the shared `uploader_state.db` SQLite store (`%LOCALAPPDATA%\MangaDotUploader\cache` on Windows). Tokens are masked in logs/UI, verified live, and support unlimited named accounts selectable from Login or the 3-tab Settings dialog, plus mid-upload 401/403 recovery prompts.
- **In-App Browser Login & Optional Silent Refresh (GUI):** Self-contained `QtWebEngine` Chromium login replaces fragile desktop browser cookie scraping in the GUI, with an opt-in setting to silently refresh expired in-app sessions mid-upload.
- **Multi-Series Queue & Folder Drag-and-Drop (GUI):** Drop or browse a single series folder, a group-subfolder series, or a multi-series parent folder straight onto the Manga Picker. Includes a wrapping `SeriesSwitcherBar` with `◀` / `▶` reorder arrows, unified multi-series wizard hosts, automatic queue advancement, and atomic per-series queue resume state.
- **Archive Format Expansion (GUI & CLI):** Added `.cb7`, `.cbr`, `.7z`, and `.rar` archive support alongside `.cbz`/`.zip` (using magic-byte detection and a 900 MiB per-archive ceiling).
- **14 Live Color Themes (GUI):** Expanded the glass UI with a live multi-theme switcher (`abyss`, `crimson_forge`, `twilight_prism`, `verdant_pulse`, `ivory_daybreak`, `amoled`, `catppuccin_mocha`, `catppuccin_macchiato`, `catppuccin_latte`, `dracula`, `nord`, `tokyo_night`, `gruvbox_dark`, `rose_pine`).
- **My uploads page (GUI):** "Upload History" in the sidebar is now "My uploads", a page with two views: your upload reminders, and your uploaded series (synced via `/api/uploads/mine/series` with site approval totals, debounced search, 100-row pagination, and a rotating sync spinner). Back returns to the screen you were on.
- **Upload reminders (GUI):** Set a reminder for a series you upload regularly, with its source link: daily, every few days, or on chosen weekdays, at a set time. Add one from the page or with "Remind" on an uploaded series.
  - While the uploader is open, a Windows notification shows when one comes due; clicking it opens My uploads. A reminder that came due while the uploader was closed shows as due the next time you open it (one notice, not one per missed day).
  - Due reminders are listed at the top of the page with "Open source" and "Done", and the sidebar shows how many are due.
  - Reminders are kept in SQLite (`series_reminders.db`) in the uploader's cache folder with concurrent lock safety.
- **Window & Font Resilience (GUI):** Added persistent window geometry + reset button, Unicode font fallback registration, and narrow-window responsive wrapping across wizard bars.

### Changed
- **SQLite WAL Persistence (GUI):** Migrated upload history (`upload_history.db`), app state/settings/tokens/paused-upload (`uploader_state.db`), image cache manifest (`image_manifest.db`), and reminders (`series_reminders.db`) to SQLite WAL databases with automatic one-time migration from legacy `.json` files.
- **New look (GUI):** Every screen is redesigned in a translucent "glass" style over a gradient backdrop with glowing primary buttons, stat tiles, and a collapsible left navigation sidebar.
  - Settings is now a 3-tab dialog (Accounts & Tokens, Upload & Optimizer, Network & Debugging), while sign-in, picker, group credit, chapter picker, title review, upload progress, summary, optimizer, folder language, and My uploads all use the shared card layout.
- **API & Upload Hardening (GUI & CLI):** Added shared `ReadRateLimiter` (`<= 30 rps`) and `WriteRateLimiter`, `filters=off` search query support, batched post-complete verification, and `json={}` serialization on batch `/complete`.
- **GUI Packaging:** Dropped the `rookiepy` requirement from `app_bundle` (kept in root CLI `requirements.txt`), added QtWebEngine/QtSvg/QtNetwork `hiddenimports` to `MangaDot Uploader.spec`, and pointed `build_exe.bat` at the `.spec` file.

### Fixed
- **Settings -> My Uploads Cloud Sync (GUI):** Opening Upload History directly from startup Settings now builds an authenticated session from the active Upload Token and proxy settings (or silent in-app session fallback) instead of falling back to a bare `requests.Session()` that triggered Cloudflare 403 challenges.
- **Upload Protocol & Error Classification (GUI & CLI):** Properly classify RFC 7807 `problem+json` 403 responses (`csrf_origin_missing` auto-retry vs Cloudflare challenge vs HTTP 401 session expiry) and handle 409/pagination cleanly.
- **Worker & Lifecycle Hardening (GUI):** Fixed thread teardown waits, timer cleanup, mid-upload pause/Back state, Python GC confined to the GUI thread, `FIND THE GROUP` pill wrapping, `SeriesSwitcherBar` arrow clipping, and Startup Settings label/formatting glitches.

## [2.2.0] - 2026-11-13

### Added
- **Group Subfolders (GUI & CLI):** Select a manga folder that holds one subfolder per group (e.g. `Solo Leveling/Asura Scans/`, `Solo Leveling/Official/`) and each subfolder's chapters are credited to that group.
  - Folders whose name exactly matches a MangaDot group are assigned automatically.
  - Any other folder can be matched by search, credited to a scanlator name instead, or skipped (CLI: a per-folder menu; GUI: folder buttons on the group screen).
  - Chapters sitting directly in the manga folder, next to the group folders, go through the usual "untagged files" group step.
  - The same chapter number in two different group folders is no longer flagged as a duplicate.
- **Folder Language Tags:** A language tag in a group folder's name sets that folder's language: `Asura Scans [EN]`, `Asura Scans (French)`, `Asura Scans - es`. The tag is left out of the group search, so `Asura Scans [EN]` still matches the group "Asura Scans". A file's own tag (e.g. `Chapter 5 [fr].cbz`) still wins over its folder's.
- **Folder Language Question:** When group folders, or the loose chapters next to them, have no language tag, you're asked which language they're in: a menu in the CLI ("All in the upload language" or one per folder) and a popup with a dropdown per folder in the GUI. Folders whose name has a language tag aren't asked about.
- **Auto Volume Cover (GUI & CLI):** Volume uploads can set page 1 of each archive as the volume's cover automatically. The cover is uploaded after the volume is created, retried while MangaDot is still preparing the volume, skipped for volumes that already exist, and a failure is shown instead of being hidden in the debug log. CLI: `--volume-cover` / `--no-volume-cover`.
- **Double-Page Spread Stitching (GUI & CLI):** Ask MangaDot to stitch two-page spreads automatically. The choice is remembered across runs. CLI: `--stitch-spreads` / `--no-stitch-spreads`.
- **Skip Chapters Already on MangaDot (GUI & CLI):** Before uploading, the uploader checks which chapter/volume numbers already exist on MangaDot (published, pending or in your upload queue) and offers to skip them. CLI: `--skip-existing` / `--no-skip-existing`.
- **Live Upload Controls (CLI):** Pause, resume or cancel individual files or the whole batch while it uploads.
- **Per-File Language and Scanlator Overrides (CLI):** The review menu can now upload chosen files in a different language or credit them to a scanlator name instead of the group.

### Changed
- **CLI Upload Engine Brought to GUI Parity:** Progress is now shown per byte instead of per 20MB chunk, verification slots scale with the thread count, and `/api/uploads/mine` is read across all pages.
- **Crash-Safe Resume (GUI & CLI):** Upload progress is now saved continuously while uploading (the GUI saves every 5 seconds), including each file's exact byte position. A crash, a closed window or a power cut now resumes mid-file instead of restarting files from 0%. Re-logging in or retrying failed files also continues saved uploads. Resumed batches keep their per-file language, spread stitching and volume cover settings.
- **Batch Start Retries (GUI & CLI):** Starting a batch is retried on rate limits (HTTP 429), server errors and network drops instead of failing the whole group of files.

### Fixed
- **False "Session Expired" Prompt (CLI):** The CLI asked you to log in again after every upload, successful or not, and never reached the upload summary.
- **Crash When Closing a Batch (GUI & CLI):** Fixed a `CookieConflictError` that could abort the batch-complete call when the browser had the same cookie name on two domains.
- **Uncredited Untagged Files (CLI):** In mixed-group batches, files without a group tag could upload with no group credit.
- **Stale User-Agent (CLI):** The cached browser User-Agent now refreshes every 24 hours instead of never expiring.
- **Proxy Check (CLI):** Working proxies were sometimes reported as unreachable.
- **Episode Drift Ordering (CLI):** Files are re-sorted after episode-number drift is corrected.
- **Optimizer Safety (CLI):** Archives with paths that try to escape the extraction folder ("zip-slip") are rejected, and `--optimize` on a folder with nothing to optimize now stops with an error instead of continuing.
- **Volume Titles (CLI):** Volume uploads now send the volume title to MangaDot.
- **Closed Input (CLI):** The CLI exits cleanly instead of crashing when input is closed (Ctrl+Z / Ctrl+D).
- **Relative Upload URLs (GUI):** Uploads no longer fail when the server answers with a relative upload location.

### Notes
- Folders with group subfolders aren't optimized by `--optimize` or the GUI's chained optimizer, because the optimizer only processes archives directly inside the selected folder; you'll see a notice and the upload continues. Optimize each group folder on its own first if you want them optimized.

---

## [2.1.0] - 2026-11-08

### Added
- **20 MB Native TUS Engine:** Upgraded default chunk size from 5MB to 20MB (matching MangaDot's official web uploader), reducing HTTP round-trip requests by 73% and eliminating Cloudflare edge throttling.
- **TUS Offset Resync on Retry:** Added automatic `HEAD /api/tus/{id}` offset recovery on retryable edge errors (HTTP 429, 500, 502, 504, 524) to eliminate HTTP 409 Conflict retries.
- **Decoupled Background Batch Completion:** `POST /api/uploads/batch/{id}/complete` is now dispatched to an asynchronous daemon thread with cross-worker rate-limit pacing (`_pace_batch_complete`, 2.5s minimum interval), removing serialization bottlenecks so the upload queue and UI never stall.
- **Authoritative Fast Verification (`/api/uploads/mine`):** Replaced slow 10-page public chapter list loop with direct `GET /api/uploads/mine` verification (supporting `pending`, `processing`, and `approved` moderation statuses) for instant ~1-second verification.
- **Thread Ceiling & Safe Zones:** Defaulted GUI thread picker safe ceiling to 12 threads with an **Unlock max (90)** power-user override.
- **1-Click Zero-Config Runtime (`Setup_Runtime.bat`):** Added automated environment provisioner that downloads portable standalone Python 3.12 and sets up dependencies with zero user configuration.
- **Full Site Update Compatibility:** Upgraded to 100% compliance with MangaDot's latest API update:
  - **Batch Init (`/api/uploads/batch/init`):** Adapted to accept `batch_id` directly on HTTP 200 without requiring `"success": true`.
  - **MangaBaka Prefill (`/api/manga/fetch-mangabaka`):** Added URL normalization, adapted to HTTP 200 `{"data": ...}`, and added RFC 7807 problem details parsing on HTTP 409 Conflict for existing titles.
  - **Group Directory Lookup (`/api/groups/lookup`):** Enforced required `Referer: https://mangadot.net/` header to natively pass Cloudflare WAF checks, with safe integer casting for group IDs.
  - **Chapter Title Fallback:** Empty or whitespace-only chapter titles automatically fall back to `Chapter {num}` to satisfy strict server-side non-empty string constraints.
- **Modular Desktop GUI Source Code (`app_bundle/`):** Imported the full, clean PySide6 desktop GUI source code into the repository, replacing the legacy zip archive.
- **Smart Launchers:** Added `Start MangaDot GUI.bat` and upgraded `Run MangaDot Uploader.bat` with auto-detection for `uv`, `py -3.12`, or `python`.

### Fixed
- **Attribution Screen False Warning:** Fixed a bug in `group_config_dialog.py` where untagged files with a group selected in the search picker triggered a false "Untagged chapters without group" modal warning.
- **Continue Without Group Support:** Ensured selecting "Continue without group" properly clears assigned group IDs to guarantee 100% genuine zero-attribution uploads.

### Removed
- **Repository Bloat:** Purged `MangaDot Uploder GUI source code.zip` and obsolete `mangadot_v1.1.3.py`.

---

## [2.0.0] - 2026-07-18

### Added
- **Desktop GUI App:** A full PySide6 desktop application, distributed as a standalone Windows `.exe` (no Python install required). It walks through the same login → folder/manga picker → group attribution → title review → upload flow as the CLI, plus:
  - A sortable, editable table for reviewing detected chapter/volume numbers and titles before upload, with inline renaming, per-row number overrides, and duplicate-number highlighting.
  - A right-click "Remove word/phrase" dialog with a live before/after preview, scoped to all rows or a selection.
  - A post-upload summary screen with manga cover art, metadata, and a double-clickable table of uploaded chapters that opens each one directly on MangaDot.
  - A startup settings dialog for proxy URL, SSL verification, and debug logging — no command-line flags needed.
- **Interactive Title & Number Review Pass (CLI):** After scanning, the CLI now shows a review menu before upload instead of going straight to confirmation. From here you can:
  - Remove a word/phrase from every detected title at once, with a live preview of affected titles before committing.
  - Remove a word/phrase from a specific number range (e.g. `103-108,110`) or a single file found by filename search.
  - Redo the auto-detected title for an entire group of similarly-named files in one action.
  - Manually override the detected chapter/volume number for a specific file, with duplicate-number warnings.
- **Flexible Number-Range Input:** Ranges like `103-108,110,115-117` are now accepted anywhere the uploader asks which chapters/volumes to target, with invalid or out-of-batch numbers reported individually instead of rejecting the whole input.
- **Cyrillic/Greek Homoglyph Normalization:** Filenames containing visually-identical Cyrillic or Greek characters (e.g. a Cyrillic С standing in for a Latin C) now match chapter/episode/volume label patterns correctly instead of silently failing to parse.
- **Advanced Auto-Detect Naming Options:** The naming-format prompt now has a dedicated "Advanced" mode exposing custom regex extraction and bracket/parenthesis-group stripping as independent, combinable toggles instead of separate top-level choices.
- **Leading-Zero Title Cleanup:** Standalone zero-padded numbers inside detected titles (e.g. `Episode 001`) are automatically normalized to their plain form (`Episode 1`) without touching adjacent alphanumeric tokens like `S002`.
- **Virtualenv-Aware Auto-Installer:** The dependency auto-installer now detects whether it's running inside a venv/virtualenv/conda environment and adjusts its install behavior accordingly, instead of always assuming a system-wide Python install.
- **Dedicated Batch-Init Error Type:** Batch initialization failures now raise a specific `BatchInitError` instead of being caught by a broad generic exception handler, giving clearer log output when a batch fails to start.
- **Log Redaction Helpers:** Home directory paths and proxy credentials are now consistently scrubbed from log output and error messages through dedicated redaction helpers, rather than being handled ad hoc at each call site.

### Changed
- **Project Versioning:** Bumped to v2.0.0 to reflect the GUI release alongside the CLI, and to mark the point where this project is being published as a public, independent fork rather than a personal script.
- **Repository Structure:** `mangadot.py` is now the sole maintained CLI script going forward; the legacy ANSI-console build is kept only as an archived reference (see [Repository Structure](README.md#repository-structure) in the README).

---

## [1.3.0] - 2026-07-12

### Added
- **Zen Browser Support:** Session cookies can now be read directly from the Zen browser's Gecko-based profile store, with automatic profile discovery and a WAL/SHM-safe copy fallback if the live database is locked.
- **CDP Fallback for Chromium Browsers:** Chrome, Edge, Brave, Vivaldi, and Opera now have a Chrome DevTools Protocol option (`Browser (CDP)`) that launches an isolated debug profile and reads cookies over a WebSocket connection, bypassing the OS-level encrypted cookie store that normally blocks direct extraction from these browsers.
- **Auto-Scan Login:** Login no longer defaults to a single browser (previously Firefox). The uploader now scans every supported browser automatically for a valid MangaDot session and stops at the first hit; a manual picker (including the new CDP options) still appears if none succeed.
- **Dynamic Title Picker:** Auto-detect naming now always presents a labeled picker of candidate titles (e.g. "Full title as detected," "Without episode label," "Without season tag," "Bare title only," "Minimal") built dynamically from the filename's structure, memoized per detected filename "shape" so it only has to be answered once per batch.
- **Episode/Chapter Number Drift Correction:** When chapter numbers and episode labels disagree within a batch, numbering is now reconciled and interpolated across the run instead of trusting whichever value was parsed first.
- **Manual Group-ID Fallback:** If a scanlator group name can't be resolved through search (fuzzy or otherwise), you can now type in its numeric MangaDot Group ID directly instead of the file being dropped from the group mapping.
- **Unverified-Upload Warning State:** Files in a group upload that don't resolve to any specific group now upload with an explicit `⚠️ Uploaded (Unverified — no group)` status instead of silently reusing the generic "uploaded" success label.
- **`websocket-client` Dependency:** Added to support the new CDP cookie-retrieval path.

### Changed
- **Higher Thread Ceiling:** Parallel upload threads raised from a 1–10 cap (default 3) to 1–30 (default 5), with an on-screen warning about Cloudflare rate-limiting before you commit to a high count.
- **Shared Upload Connection Pool:** Worker threads now share one pooled `requests.Session` (32 connections) for the whole run instead of each opening and tearing down its own session per chunk.
- **Ghost Chapter Verification Pagination:** The post-upload verification check now pages through the server's chapter/volume listing instead of trusting only the first page, closing a gap where a match on a later page could be missed and falsely reported as a Ghost Chapter conflict.
- **Group Name Detection Across Mixed Batches:** Filename group-tag detection now collects every unique group name seen across the batch instead of only surfacing the single most-frequent group's names.
- **Natural Sort Hyphen Fix:** Numeric sorting no longer treats a leading `-` used as a filename separator (e.g. `Chapter-5`) as part of the number; true negative numbers are still sorted correctly via value inversion.
- **Interruptible Retry Waits:** All inter-retry sleeps (chunk retries, verification polling, batch-complete retries) now check the abort signal every 100ms instead of blocking for the full delay, so `Ctrl+C` and session-expiry aborts land immediately instead of after the current backoff finishes.
- **TUS Offset Recovery:** If the server returns a 204 on a chunk PATCH without an `Upload-Offset` header, the uploader now falls back to an explicit `HEAD` offset check instead of guessing the new offset from the chunk size.

### Fixed
- **Dead `ctypes` Import:** Removed an unused, unconditionally-imported `ctypes` module left over from earlier Windows-specific code.
- **Stale CDP Process Safety:** Before relaunching a browser for CDP mode, the uploader now verifies a previously tracked PID still belongs to the expected browser executable before killing it, preventing an unrelated process from being terminated if the PID was recycled.
- **`--verify-timeout` Validation:** The flag now requires a positive integer and rejects zero, negative, or non-numeric values with a clear error instead of accepting them silently.

---

## [1.2.3] - 2026-06-30

### Added
- **Ownership-Aware Labeling:** The uploader now fetches your MangaDot user ID at login and compares it against the uploader of any chapter flagged as a duplicate, distinguishing your own prior uploads (`✅ Already Uploaded`) from someone else's (`✅ Already Exists`).
- **Persistent User-Agent Cache:** Resolved browser/User-Agent strings are now cached in `~/.mangadot_uploader.json`, avoiding repeated registry/plist/CLI probes on every launch.
- **Verification Concurrency Limiter:** Added a semaphore capping simultaneous server-side verification checks at 3, preventing large batches from hammering the API with parallel polling requests.
- **Fuzzy Group Search:** Scanlator group lookups now retry with camelCase-split and progressively spaced variations of the entered name (e.g. `GroupName` → `Group Name`) to find matches that wouldn't surface from an exact-string query.

### Fixed
- **Mixed-Group Batching Bug:** Files that didn't resolve to an explicit group in a mixed-group run no longer silently inherit the combined group list of every *other* resolved group in the batch.
- **Create-Conflict Ghost Chapters:** An HTTP 409 on the initial upload creation call (meaning the chapter already exists) now falls through to full Ghost Chapter verification instead of being trusted as an automatic success, closing a gap where someone else's pre-existing chapter could be miscounted as yours.
- **Case-Sensitive Scanlator Matching:** Scanlator name verification is now case-insensitive, preventing false negatives from minor capitalization differences.
- **Search Query Encoding:** Manga and group search requests now use `requests`'s `params=` encoding instead of raw f-string concatenation, fixing failures on queries containing special characters.
- **Localized API Fields:** Manga title, status, description, and alt-titles are now safely unpacked when the API returns them as localized objects (e.g. `{"en": ...}`) instead of plain strings, preventing blank or crashed confirmation screens.
- **Batch Completion Call:** The batch-complete API call is now skipped if a batch chunk had zero successful uploads, avoiding incorrect "complete" signals to the server.
- **ID Input Parsing:** Manga ID and Group ID prompts now use safe integer parsing instead of `.isdigit()`, correctly handling malformed input without crashing.
- **Proxy Health Check Rework:** Replaced the `1.1.1.1` Cloudflare-DNS probe with a dedicated no-content endpoint (`google.com/generate_204`) and wired the `--proxy-no-verify` flag through to the health check itself, so it now properly respects your SSL verification setting.
- **Sub-1KB File Sizes:** Files smaller than 1KB now display in bytes (e.g. `512 B`) instead of a misleading fractional KB value like `0.05 KB`.

### Changed
- **Genres Display:** The manga confirmation screen now shows a dedicated "Genres" line alongside "Tags".
- **Color Theme Sync:** Finished syncing the cyan/amber color scheme across the Cover Art, MangaDot, and MangaBaka links in the confirmation panel.
- **Directory & Archive Scanning:** Switched from `os.listdir` to `os.scandir` for faster directory traversal, added zero-byte file detection, and hardened `.cbz`/`.zip` validation against corrupt archives (`BadZipFile`).
- **Bracket/Title Extraction:** Group-tag and title stripping now uses match-position slicing instead of `str.replace()`, preventing accidental removal of duplicate substrings elsewhere in a filename.
- **Worker Session Lifecycle:** Each upload worker thread now opens its `requests.Session` as a context manager and inherits the parent session's SSL verification setting, ensuring sockets are cleaned up properly and `--proxy-no-verify` is honored on every worker.
- **Graceful Ctrl+C Feedback:** Added an explicit status message while in-flight uploads finish during a `KeyboardInterrupt` abort.
- Internal: `finished_order` upload-history tracking switched from a list to a `deque` for O(1) trimming at high throughput.

---

## [1.2.2] - 2026-06-26

### Added
- CLI flags `--proxy` and `--proxy-no-verify` for custom network routing and SSL bypass.
- Initial pre-flight proxy health check, routed against `1.1.1.1` with a spoofed User-Agent, to catch obviously dead proxies before a batch starts.

### Fixed
- `UnicodeDecodeError` crash during Chromium version detection on non-UTF-8 Linux locales.
- Unnecessary 60-second verification loop hang when uploading exclusively under a Scanlator Name.
- Dictionary key lookup misses for mixed-group mapping caused by Windows vs. Linux slash direction mismatches.

### Changed
- Added explicit thread cancellation on `KeyboardInterrupt` for clean terminal exits.
- Implemented proactive warning triggers for undetectable API search schema changes.
- Added exception handling for Windows temp file locking during `chafa` rendering to prevent execution crashes.
- Reworked human-readable file size formatting to use tiered GB/MB/KB units instead of a flat KB-only display.

---

## [1.2.0] - 2026-06-25

### Added
- **Interactive UI Engine:** Integrated `rich` and `questionary` to replace the outdated manual ANSI escape sequences with an interactive terminal dashboard featuring clear drop-down picker menus.
- **Auto-Dependency Installer:** Added an automated system setup pipeline that screens for required packages on boot and runs a sub-process `pip install --upgrade` automatically if things are missing.
- **Inline Image Rendering:** Enabled automated vertical terminal cover art display strings triggered through local integrations with `chafa`.
- **Persistent Local State:** Created an automated local JSON configuration engine (`~/.mangadot_uploader.json`) to remember root manga library paths and interface histories. Exposed via `--library <path>` CLI flag.
- **Dynamic Group Extraction:** Built regex parsing loops to scrape scanlator names directly from filename `[Bracket]` tags while systematically parsing out resolution asset metrics.
- **Mixed-Group Batching:** Rewrote the upload payload structure to support chapters from different scanlator groups in a single execution queue, each mapping to their own group profile automatically.
- **HTTP 409 Conflict Resolution:** Added a `HEAD` request check (`_tus_offset`) to recover from byte-offset mismatches caused by partial chunk landings during network hiccups.
- **Advanced User-Agent Spoofing:** Implemented an automated registry, plist, and CLI probe pipeline to look up the actual installed browser version and generate accurate User-Agent signatures for Cloudflare bypass.
- **High-Capacity Thread Pooling:** Each concurrent worker thread now mounts an isolated `HTTPAdapter` with `pool_connections=10` and `pool_maxsize=25` to prevent socket starvation under aggressive multi-threading.

### Changed
- **Robust Log Rotation:** Converted standard `--debug` output file logging into a thread-safe rolling handler limited to 10MB across a 3-file automated backup queue.
- **Lowered Version Constraints:** Dropped strict minimal environment build constraints for standard tracking packages to increase backwards execution compatibility.

### Removed
- **Dead Dependency Purge:** Wiped old manual layout coloring modules (`colorama`) and redundant sub-packages (`urllib3`) from the explicit requirements registry.
- **Lenient Verification Loops:** Permanently deleted the unsafe number-only post-upload verification layer to eliminate platform ingestion false-positives.

### Fixed
- **Anti-Bot Scraping Integrity:** Hardened verification tracking to strictly demand absolute matches against live Session Group IDs or Scanlator Names, completely blocking nameless automated site rips from hijacking clean upload batches.
