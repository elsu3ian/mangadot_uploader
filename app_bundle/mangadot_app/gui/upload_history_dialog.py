"""Upload History dialog: displays tracked series, chapter counts, groups,
and provides direct links/API sync with MangaDot (e.g. /user/{username}/uploads).
"""
import os
import json
import logging
import webbrowser
from typing import Optional, List, Dict, Any

import shiboken6
from PySide6.QtCore import Qt, Signal, QObject, QThread, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QWidget, QFrame,
    QMessageBox, QAbstractItemView, QSpacerItem, QSizePolicy, QStackedWidget
)

from .. import config as config_mod
from .. import net
from .. import tokens
from . import glass, theme, thread_is_running, workers
from .theme import Color
from .widgets import heading, hint_label, make_flat, make_flat_link, GlassBox, StatCard, StatusPill
from .widgets import action_button, EmptyState, FooterBar, glyph_icon, icon_family, rotating_glyph_frames


class _ApiSyncWorker(QObject):
    """Background worker to pull full uploaded series library + site totals
    (/api/uploads/mine/series with /api/uploads/mine fallback) at <= 30 req/s
    and enrich missing series metadata without freezing UI."""
    progress = Signal(int, int, str)  # current, total, title
    finished = Signal(str, bool)      # status_message, had_error

    def __init__(self, series_list: List[Dict[str, Any]], session=None, username: str = ""):
        super().__init__()
        import threading
        self.series_list = list(series_list or [])
        self.session = session
        self.username = username or ""
        self._stopped = False
        self._stop_event = threading.Event()

    def stop(self):
        self._stopped = True
        self._stop_event.set()

    def run(self):
        import concurrent.futures
        import requests
        sess = self.session
        if sess is None:
            sess, _token_info = tokens.build_active_token_session()
        if sess is None:
            self.finished.emit(
                "Sync failed: Not signed in yet — add/select an Upload Token in Settings or sign in first.",
                True,
            )
            return

        self.progress.emit(0, 0, "Syncing uploaded series library & site stats from MangaDot...")
        sync_error = None
        series_records = []
        site_stats = {}

        # Step 1: Prefer cursor-paginated /api/uploads/mine/series (pulls entire library + site totals <=30 req/s)
        series_res = None
        try:
            series_res = net.fetch_my_series(sess, abort_event=self._stop_event)
        except (net.SessionExpiredError, net.ApiProblemError) as e:
            sync_error = str(e)
            logging.warning("_ApiSyncWorker: /api/uploads/mine/series auth/API error: %s", e)
        except Exception as e:
            logging.debug("_ApiSyncWorker: fetch_my_series error (will try /uploads/mine): %s", e)

        if not sync_error and not self._stopped and series_res and series_res.get("supported") and (
            series_res.get("series") or series_res.get("totals")
        ):
            site_stats = dict(series_res.get("totals") or {})
            for s in series_res.get("series") or []:
                mid = s.get("manga_id")
                if not mid:
                    continue
                last_up = str(s.get("last_upload") or "").replace("T", " ")[:19]
                series_records.append({
                    "manga_id": mid,
                    "title": s.get("title") or f"Manga #{mid}",
                    "cover_url": net.to_full_cover_url(s.get("manga_photo") or "") or "",
                    "origin": None,
                    "groups": [],
                    "chapters_pushed": [],
                    "last_uploaded_at": last_up,
                    "site_counts": {
                        "uploads": int(s.get("uploads") or 0),
                        "chapters": int(s.get("chapters") or 0),
                        "volumes": int(s.get("volumes") or 0),
                        "pending": int(s.get("pending") or 0),
                        "rejected": int(s.get("rejected") or 0),
                        "ch_min": s.get("ch_min"),
                        "ch_max": s.get("ch_max"),
                        "languages": [str(l) for l in (s.get("languages") or [])],
                    },
                })
        elif not sync_error and not self._stopped:
            # Step 1b: Full paginated fallback via /api/uploads/mine (<= 30 req/s)
            self.progress.emit(0, 0, "Querying full /api/uploads/mine pages...")
            cloud_uploads = []
            try:
                cloud_uploads = net.fetch_my_uploads(
                    sess, limit=100, max_pages=None, sort="date_desc", abort_event=self._stop_event
                )
            except (net.SessionExpiredError, net.ApiProblemError) as e:
                sync_error = str(e)
                logging.warning("_ApiSyncWorker: /api/uploads/mine auth/API error: %s", e)
            except Exception as e:
                sync_error = f"{type(e).__name__}: {e}"
                logging.debug("_ApiSyncWorker: fetch_my_uploads error: %s", e)

            if cloud_uploads and not self._stopped:
                by_manga: Dict[Any, Dict[str, Any]] = {}
                tot = {"uploads": 0, "chapters": 0, "volumes": 0, "approved": 0, "pending": 0, "rejected": 0}
                for u in cloud_uploads:
                    if not isinstance(u, dict):
                        continue
                    manga_obj = u.get("manga") if isinstance(u.get("manga"), dict) else {}
                    mid = u.get("manga_id") or manga_obj.get("id")
                    if not mid:
                        continue
                    tot["uploads"] += 1
                    is_vol = u.get("type") == "volume"
                    tot["volumes" if is_vol else "chapters"] += 1
                    st = str(u.get("status") or "approved").lower()
                    if st == "rejected":
                        tot["rejected"] += 1
                    elif st in ("pending", "processing"):
                        tot["pending"] += 1
                    else:
                        tot["approved"] += 1

                    m_entry = by_manga.setdefault(mid, {
                        "manga_id": mid,
                        "title": u.get("manga_title") or manga_obj.get("title") or f"Manga #{mid}",
                        "cover_url": net.to_full_cover_url(u.get("manga_photo") or manga_obj.get("photo") or "") or "",
                        "groups": set(),
                        "chapters": set(),
                        "languages": set(),
                        "last_upload": "",
                        "uploads": 0, "chapters_cnt": 0, "volumes_cnt": 0, "pending": 0, "rejected": 0,
                    })
                    m_entry["uploads"] += 1
                    m_entry["volumes_cnt" if is_vol else "chapters_cnt"] += 1
                    if st == "rejected":
                        m_entry["rejected"] += 1
                    elif st in ("pending", "processing"):
                        m_entry["pending"] += 1
                    grp = u.get("group_name") or u.get("scanlator_name") or u.get("scanlator")
                    if grp:
                        m_entry["groups"].add(str(grp).strip())
                    for g in (u.get("groups") or []):
                        if isinstance(g, dict) and g.get("name"):
                            m_entry["groups"].add(str(g["name"]).strip())
                        elif isinstance(g, str) and g.strip():
                            m_entry["groups"].add(g.strip())
                    if u.get("language"):
                        m_entry["languages"].add(str(u["language"]))
                    ch_num = u.get("volume_number") if is_vol else u.get("chapter_number")
                    if ch_num is not None:
                        m_entry["chapters"].add(str(ch_num))
                    dt = str(u.get("date_added") or "").replace("T", " ")[:19]
                    if dt and dt > m_entry["last_upload"]:
                        m_entry["last_upload"] = dt

                tot["series"] = len(by_manga)
                site_stats = tot
                for mid, m_data in by_manga.items():
                    series_records.append({
                        "manga_id": mid,
                        "title": m_data["title"],
                        "cover_url": m_data["cover_url"],
                        "origin": None,
                        "groups": sorted(m_data["groups"]),
                        "chapters_pushed": list(m_data["chapters"]),
                        "last_uploaded_at": m_data["last_upload"],
                        "site_counts": {
                            "uploads": m_data["uploads"],
                            "chapters": m_data["chapters_cnt"],
                            "volumes": m_data["volumes_cnt"],
                            "pending": m_data["pending"],
                            "rejected": m_data["rejected"],
                            "languages": sorted(m_data["languages"]),
                        },
                    })

        if not sync_error and not self._stopped and (series_records or site_stats):
            config_mod.db_sync_series_batch(
                series_records, site_stats=site_stats, username=self.username or None
            )

        # Step 2: Enrich series missing origin/alt_titles/cover concurrently (capped <= 30 req/s via net.READ_LIMITER)
        enriched = 0
        if not sync_error and not self._stopped:
            current_tracked = config_mod.get_all_tracked_series()
            to_enrich = [
                item for item in current_tracked
                if item.get("manga_id") and (
                    not item.get("origin")
                    or item.get("origin") == "N/A"
                    or not item.get("alt_titles")
                    or str(item.get("title") or "").startswith("Manga #")
                )
            ]
            total = len(to_enrich)
            updates_by_id = {}

            def _fetch_one(item):
                if self._stopped:
                    return item.get("manga_id"), None
                mid = item["manga_id"]
                with requests.Session() as s:
                    s.headers.update(sess.headers)
                    s.cookies.update(sess.cookies)
                    if getattr(sess, "proxies", None):
                        s.proxies.update(sess.proxies)
                    s.verify = getattr(sess, "verify", True)
                    return mid, net.fetch_manga_full_details(mid, s)

            if total > 0:
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    future_map = {pool.submit(_fetch_one, item): item for item in to_enrich}
                    done_count = 0
                    for fut in concurrent.futures.as_completed(future_map):
                        if self._stopped:
                            break
                        item = future_map[fut]
                        done_count += 1
                        self.progress.emit(done_count, total, item.get("title") or f"Manga #{item.get('manga_id')}")
                        try:
                            mid, details = fut.result()
                            if details:
                                updates_by_id[mid] = {
                                    "title": details.get("title"),
                                    "alt_titles": details.get("alt_titles") or ([details.get("alt_title")] if details.get("alt_title") else []),
                                    "origin": details.get("origin"),
                                    "cover_url": details.get("cover_url"),
                                    "mangadot_url": details.get("manga_url"),
                                }
                        except Exception as e:
                            logging.debug("Sync worker enrich error for %s: %s", item.get("manga_id"), e)

            if updates_by_id and not self._stopped:
                config_mod.db_update_series_metadata_bulk(updates_by_id)
                enriched = len(updates_by_id)

        if sync_error:
            self.finished.emit(f"Sync failed: {sync_error}", True)
        elif self._stopped:
            self.finished.emit("MangaDot sync stopped.", False)
        else:
            tot_uploads = site_stats.get("uploads") or sum(
                s.get("site_uploads") or s.get("total_chapters") or 0 for s in config_mod.get_all_tracked_series()
            )
            tot_series = site_stats.get("series") or len(series_records) or len(config_mod.get_all_tracked_series())
            app_cnt = site_stats.get("approved", 0)
            pen_cnt = site_stats.get("pending", 0)
            rej_cnt = site_stats.get("rejected", 0)
            breakdown = f" ({app_cnt:,} ok · {pen_cnt:,} pend · {rej_cnt:,} rej)" if site_stats else ""
            self.finished.emit(
                f"Synced {tot_series:,} series · {tot_uploads:,} uploads{breakdown}"
                + (f" · {enriched} enriched" if enriched else ""),
                False,
            )


class UploadHistoryPanel(QWidget):
    """The upload history (stats, search, series table, MangaDot sync) as a
    widget: shown in UploadHistoryDialog and on the My uploads page.

    row_action: optional (label, glyph, tooltip, callback(series_dict)) for an
    extra button on every row (the page uses it for 'Remind')."""
    status_changed = Signal(str)

    def __init__(self, parent=None, session=None, username: Optional[str] = None,
                 show_heading: bool = True, row_action=None):
        super().__init__(parent)
        self.session = session
        self.username = username or ""
        self._show_heading = show_heading
        self._row_action = row_action

        self._dark_input_style = theme.dark_input_style()
        self._all_series: List[Dict[str, Any]] = []
        self._filtered_series: List[Dict[str, Any]] = []
        self._page_size = 100
        self._page_index = 0

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(self._apply_filter)

        self._sync_thread: Optional[QThread] = None
        self._sync_worker: Optional[_ApiSyncWorker] = None
        self._sync_spin_frames = []
        self._sync_spin_index = 0
        self._sync_spin_timer = QTimer(self)
        self._sync_spin_timer.setInterval(50)
        self._sync_spin_timer.timeout.connect(self._advance_sync_spinner)

        self._build_ui()
        self._load_data()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        # 1. Header
        if self._show_heading:
            outer.addWidget(heading(
                "Upload History & Cloud Sync",
                "View recorded series, check uploaded chapters, and manage your releases on MangaDot."
            ))

        # 2. Stat Cards Row
        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)

        self.stat_series = StatCard("0", "Series Tracked", kind="accent", glyph="library", clickable=False)
        self.stat_chapters = StatCard("0", "Chapters Uploaded", kind="success", glyph="upload", clickable=False)

        self.stat_user = StatCard(self.username or "Not signed in", "Active Account", kind="neutral", glyph="person")
        self.stat_user.setToolTip("Open your uploads on MangaDot")
        self.stat_user.clicked.connect(self._on_open_user_uploads)

        stats_row.addWidget(self.stat_series, 1)
        stats_row.addWidget(self.stat_chapters, 1)
        stats_row.addWidget(self.stat_user, 1)
        outer.addLayout(stats_row)

        # Site stats breakdown bar (populated from /api/uploads/mine/series totals)
        self.site_stats_bar = QFrame()
        self.site_stats_bar.setProperty("glass", "true")
        ss_row = QHBoxLayout(self.site_stats_bar)
        ss_row.setContentsMargins(10, 6, 10, 6)
        ss_row.setSpacing(8)
        self.pill_approved = StatusPill("0 approved", "success")
        self.pill_pending = StatusPill("0 pending", "warning")
        self.pill_rejected = StatusPill("0 rejected", "danger")
        self.pill_volumes = StatusPill("0 volumes", "info")
        self.synced_at_lbl = hint_label("Click Sync from MangaDot to pull live site totals.")
        for w in (self.pill_approved, self.pill_pending, self.pill_rejected, self.pill_volumes):
            ss_row.addWidget(w)
        ss_row.addStretch(1)
        ss_row.addWidget(self.synced_at_lbl)
        self.site_stats_bar.setVisible(False)
        outer.addWidget(self.site_stats_bar)

        # 3. Filter & Action Bar
        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by title, alt title, manga ID, or group…")
        self.search_input.setStyleSheet(self._dark_input_style)
        self.search_input.setMinimumHeight(38)
        self.search_input.setClearButtonEnabled(True)
        if icon_family():
            self.search_input.addAction(glyph_icon("search", Color.TEXT_MUTED, 16), QLineEdit.LeadingPosition)
        self.search_input.textChanged.connect(self._on_search_text_changed)
        action_row.addWidget(self.search_input, 1)

        self.btn_open_uploads = action_button("My uploads on MangaDot", "secondary", "globe")
        self.btn_open_uploads.clicked.connect(self._on_open_user_uploads)
        action_row.addWidget(self.btn_open_uploads)

        self.btn_sync = action_button("Sync from MangaDot", "primary", "sync",
                                      "Fetch your uploads from MangaDot and refresh series details")
        self.btn_sync.clicked.connect(self._on_sync_from_api)
        action_row.addWidget(self.btn_sync)

        outer.addLayout(action_row)

        # 4. Main Data Table
        self.table = QTableWidget()
        self.table.setColumnCount(7)
        self.table.setHorizontalHeaderLabels([
            "Origin", "Title & Alt Titles", "Manga ID", "Groups", "Chapters", "Last Uploaded", "Actions"
        ])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)  # Origin
        self.table.setColumnWidth(0, 85)

        header.setSectionResizeMode(1, QHeaderView.Stretch)  # Title
        
        header.setSectionResizeMode(2, QHeaderView.Fixed)  # Manga ID
        self.table.setColumnWidth(2, 95)

        header.setSectionResizeMode(3, QHeaderView.Fixed)  # Groups
        self.table.setColumnWidth(3, 140)

        header.setSectionResizeMode(4, QHeaderView.Fixed)  # Chapters
        self.table.setColumnWidth(4, 110)

        header.setSectionResizeMode(5, QHeaderView.Fixed)  # Uploaded At
        self.table.setColumnWidth(5, 145)

        header.setSectionResizeMode(6, QHeaderView.Fixed)  # Actions
        self.table.setColumnWidth(6, 230 if self._row_action else 215)
        if self._row_action:
            # on the My uploads page: room for the title and the extra button
            # (the ID is still searchable; the upload time is in the title tooltip)
            self.table.setColumnHidden(2, True)
            self.table.setColumnHidden(5, True)

        # the table, or a hint while nothing is recorded yet
        self._table_stack = QStackedWidget()
        self._empty = EmptyState("history", "No uploads recorded yet",
                                 "Series you upload show up here. Sync from MangaDot to pull in earlier uploads.")
        self._table_stack.addWidget(self._empty)
        self._table_stack.addWidget(self.table)
        outer.addWidget(self._table_stack, 1)

        # Pagination bar (shown whenever filtered results span more than one page)
        self._pager_row = QWidget()
        pager_layout = QHBoxLayout(self._pager_row)
        pager_layout.setContentsMargins(0, 0, 0, 0)
        pager_layout.setSpacing(8)
        self.btn_prev_page = action_button("Prev", "secondary", "back")
        self.btn_prev_page.setProperty("compact", "true")
        self.btn_prev_page.setFixedHeight(28)
        self.btn_prev_page.clicked.connect(lambda: self._go_to_page(self._page_index - 1))
        self.page_info_label = hint_label("")
        self.btn_next_page = action_button("Next", "secondary", "forward")
        self.btn_next_page.setProperty("compact", "true")
        self.btn_next_page.setFixedHeight(28)
        self.btn_next_page.clicked.connect(lambda: self._go_to_page(self._page_index + 1))
        pager_layout.addStretch(1)
        pager_layout.addWidget(self.btn_prev_page)
        pager_layout.addWidget(self.page_info_label)
        pager_layout.addWidget(self.btn_next_page)
        pager_layout.addStretch(1)
        self._pager_row.setVisible(False)
        outer.addWidget(self._pager_row)

        # 5. status line (the dialog / page put it in their footer)
        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")

    def _set_status(self, text: str):
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def apply_theme_colors(self):
        self._dark_input_style = theme.dark_input_style()
        self.search_input.setStyleSheet(self._dark_input_style)
        if hasattr(self, "synced_at_lbl"):
            self.synced_at_lbl.setStyleSheet(
                f"color: {Color.TEXT_MUTED}; font-size: 11px; padding-left: 4px;"
            )
        # Update visible cell widgets/items in-place without calling setRowCount(0)
        # while theme.apply_theme() is iterating QApplication.allWidgets().
        for row in range(self.table.rowCount()):
            title_widget = self.table.cellWidget(row, 1)
            if title_widget is not None:
                for lbl in title_widget.findChildren(QLabel):
                    role = lbl.property("historyRole")
                    if role == "title":
                        lbl.setStyleSheet(f"color: {Color.ACCENT}; font-weight: 700; font-size: 13px;")
                    elif role == "alt":
                        lbl.setStyleSheet(f"color: {Color.TEXT_MUTED}; font-size: 11px; font-style: italic;")
            for col, fg in ((2, Color.TEXT_SECONDARY), (3, Color.TEXT_SECONDARY), (5, Color.TEXT_MUTED)):
                it = self.table.item(row, col)
                if it is not None:
                    it.setForeground(QColor(fg))

    def _load_data(self):
        """Loads all tracked series + site-wide totals from storage and populates the table."""
        self._all_series = config_mod.get_all_tracked_series()
        site_stats = config_mod.get_site_stats()

        # Sort newest uploads / highest activity first when timestamps exist
        self._all_series.sort(
            key=lambda s: str(s.get("last_uploaded_at") or ""),
            reverse=True,
        )

        local_chapters = sum(
            s.get("site_uploads") or s.get("total_chapters") or len(s.get("uploaded_chapters") or [])
            for s in self._all_series
        )
        site_series = int(site_stats.get("series") or 0) if site_stats else 0
        site_uploads = int(site_stats.get("uploads") or 0) if site_stats else 0

        self.stat_series.set_value(f"{max(len(self._all_series), site_series):,}")
        self.stat_chapters.set_value(f"{max(local_chapters, site_uploads):,}")
        self.stat_chapters.caption_label.setText("SITE UPLOADS" if site_stats else "CHAPTERS UPLOADED")

        if site_stats:
            self.pill_approved.setText(f"{site_stats.get('approved', 0):,} approved")
            self.pill_pending.setText(f"{site_stats.get('pending', 0):,} pending")
            self.pill_rejected.setText(f"{site_stats.get('rejected', 0):,} rejected")
            self.pill_volumes.setText(f"{site_stats.get('volumes', 0):,} vol · {site_stats.get('chapters', 0):,} ch")
            synced_at = site_stats.get("synced_at") or ""
            self.synced_at_lbl.setText(f"Site totals synced {synced_at}" if synced_at else "Site totals synced")
            self.site_stats_bar.setVisible(True)
        else:
            self.site_stats_bar.setVisible(False)

        # Auto-detect username if we don't have it yet
        if not self.username:
            for s in self._all_series:
                if s.get("username"):
                    self.username = s["username"]
                    break
        self.stat_user.set_value(self.username or "Not signed in")
        # no account known: there is no 'my uploads' page to open
        self.btn_open_uploads.setEnabled(bool(self.username))
        self.stat_user.setToolTip("Open your uploads on MangaDot" if self.username else "")

        self._apply_filter()

    def _on_search_text_changed(self, _text: str = ""):
        if len(self._all_series) <= 500:
            self._filter_timer.stop()
            self._apply_filter()
        else:
            self._filter_timer.start()

    def _go_to_page(self, page_idx: int):
        total = len(self._filtered_series)
        total_pages = max(1, (total + self._page_size - 1) // self._page_size)
        clamped = max(0, min(page_idx, total_pages - 1))
        if clamped != self._page_index:
            self._page_index = clamped
            self._populate_table()

    def _apply_filter(self):
        self._page_index = 0
        query = self.search_input.text().strip().lower()
        if not query:
            self._filtered_series = list(self._all_series)
        else:
            filtered = []
            for s in self._all_series:
                title = str(s.get("title") or "").lower()
                mid = str(s.get("manga_id") or "").lower()
                alts = " ".join(str(a) for a in (s.get("alt_titles") or [])).lower()
                groups = " ".join(str(g) for g in (s.get("groups") or [])).lower()
                origin = str(s.get("origin") or "").lower()

                if query in title or query in mid or query in alts or query in groups or query in origin:
                    filtered.append(s)
            self._filtered_series = filtered

        self._populate_table()

    def _populate_table(self):
        total = len(self._filtered_series)
        total_pages = max(1, (total + self._page_size - 1) // self._page_size)
        self._page_index = max(0, min(self._page_index, total_pages - 1))
        start = self._page_index * self._page_size
        end = min(total, start + self._page_size)
        page_rows = self._filtered_series[start:end]

        self.table.setRowCount(0)
        self.table.setRowCount(len(page_rows))

        for row, s in enumerate(page_rows):
            mid = s.get("manga_id")
            title = s.get("title") or f"Manga #{mid}"
            alt_titles = s.get("alt_titles") or []
            origin = (s.get("origin") or "N/A").upper()
            groups = s.get("groups") or []
            total_chs = s.get("total_chapters") or len(s.get("uploaded_chapters") or [])
            timestamp = s.get("last_uploaded_at") or "-"
            uploaded_chs = s.get("uploaded_chapters") or []

            # Column 0: Origin Pill
            origin_kind = "neutral"
            flag = ""
            if origin in ("KR", "KOREA", "KOREAN"):
                origin_kind = "violet"
            elif origin in ("JP", "JAPAN", "JAPANESE"):
                origin_kind = "danger"
            elif origin in ("CN", "CHINA", "CHINESE"):
                origin_kind = "warning"
            elif origin in ("EN", "ENGLISH"):
                origin_kind = "info"

            origin_pill = StatusPill(f"{flag}{origin}", kind=origin_kind)
            origin_container = self._center_widget(origin_pill)
            self.table.setCellWidget(row, 0, origin_container)

            # Column 1: Title & Alt Titles
            title_widget = QWidget()
            t_layout = QVBoxLayout(title_widget)
            t_layout.setContentsMargins(8, 6, 8, 6)
            t_layout.setSpacing(2)

            title_lbl = QLabel(title)
            title_lbl.setProperty("historyRole", "title")
            title_lbl.setStyleSheet(f"color: {Color.ACCENT}; font-weight: 700; font-size: 13px;")
            title_lbl.setWordWrap(True)
            t_layout.addWidget(title_lbl)

            if alt_titles:
                alt_txt = ", ".join(str(a) for a in alt_titles[:3])
                if len(alt_titles) > 3:
                    alt_txt += f" (+{len(alt_titles) - 3} more)"
                alt_lbl = QLabel(alt_txt)
                alt_lbl.setProperty("historyRole", "alt")
                alt_lbl.setStyleSheet(f"color: {Color.TEXT_MUTED}; font-size: 11px; font-style: italic;")
                alt_lbl.setWordWrap(True)
                t_layout.addWidget(alt_lbl)

            self.table.setCellWidget(row, 1, title_widget)

            # Column 2: Manga ID
            id_item = QTableWidgetItem(str(mid))
            id_item.setTextAlignment(Qt.AlignCenter)
            id_item.setForeground(QColor(Color.TEXT_SECONDARY))
            self.table.setItem(row, 2, id_item)

            # Column 3: Groups
            group_txt = ", ".join(str(g) for g in groups) if groups else "-"
            grp_item = QTableWidgetItem(group_txt)
            grp_item.setTextAlignment(Qt.AlignCenter)
            grp_item.setForeground(QColor(Color.TEXT_SECONDARY))
            self.table.setItem(row, 3, grp_item)

            # Column 4: Chapters / Site Counts Pill
            site_up = int(s.get("site_uploads") or 0)
            site_ch = int(s.get("site_chapters") or 0)
            site_vol = int(s.get("site_volumes") or 0)
            site_pend = int(s.get("site_pending") or 0)
            site_rej = int(s.get("site_rejected") or 0)
            display_cnt = site_up or total_chs
            if site_vol and site_ch:
                ch_txt = f"{site_ch} ch · {site_vol} vol"
            elif site_vol:
                ch_txt = f"{site_vol} vol"
            else:
                ch_txt = f"{display_cnt} ch"
            pill_kind = "success" if display_cnt > 0 else "neutral"
            if site_rej:
                pill_kind = "danger"
            elif site_pend:
                pill_kind = "warning"
            ch_pill = StatusPill(ch_txt, kind=pill_kind)
            tip_lines = []
            if site_up:
                tip_lines.append(f"Site uploads: {site_up} ({site_ch} ch, {site_vol} vol)")
                if site_pend or site_rej:
                    tip_lines.append(f"Pending: {site_pend} · Rejected: {site_rej}")
                cmin, cmax = s.get("ch_min"), s.get("ch_max")
                if cmin is not None and cmax is not None:
                    tip_lines.append(f"Chapter range: {cmin:g} – {cmax:g}" if isinstance(cmin, (int, float)) and isinstance(cmax, (int, float)) else f"Chapter range: {cmin} – {cmax}")
            if uploaded_chs:
                summary_preview = ", ".join(str(c) for c in uploaded_chs[:20])
                if len(uploaded_chs) > 20:
                    summary_preview += f" ... (+{len(uploaded_chs) - 20} more)"
                tip_lines.append(f"Recorded locally ({total_chs}): {summary_preview}")
            if tip_lines:
                ch_pill.setToolTip("\n".join(tip_lines))
            ch_container = self._center_widget(ch_pill)
            self.table.setCellWidget(row, 4, ch_container)

            # Column 5: Last Uploaded
            time_item = QTableWidgetItem(str(timestamp))
            time_item.setTextAlignment(Qt.AlignCenter)
            time_item.setForeground(QColor(Color.TEXT_MUTED))
            self.table.setItem(row, 5, time_item)
            if self._row_action:                    # those two columns are hidden here
                title_widget.setToolTip(f"Manga ID {mid} - last uploaded {timestamp}")

            # Column 6: Action Buttons
            act_widget = QWidget()
            act_layout = QHBoxLayout(act_widget)
            act_layout.setContentsMargins(6, 4, 6, 4)
            act_layout.setSpacing(6)

            compact = bool(self._row_action)          # icon-only next to the extra button
            btn_page = action_button("" if compact else "Series", "secondary", "book", "Open the series page on MangaDot")
            btn_page.setProperty("compact", "true")
            btn_page.setFixedHeight(28)
            btn_page.clicked.connect(lambda _, m=mid: webbrowser.open(f"https://mangadot.net/manga/{m}"))
            act_layout.addWidget(btn_page)

            btn_manage = action_button("" if compact else "Manage", "secondary", "edit", "Your uploads of this series on MangaDot")
            btn_manage.setProperty("compact", "true")
            btn_manage.setFixedHeight(28)
            if self.username:
                btn_manage.clicked.connect(
                    lambda _, u=self.username, m=mid: webbrowser.open(f"https://mangadot.net/user/{u}/uploads?series={m}")
                )
            else:
                btn_manage.setEnabled(False)
                btn_manage.setToolTip("Sign in to manage your uploads")
            act_layout.addWidget(btn_manage)

            if self._row_action:
                label, glyph, tip, callback = self._row_action
                btn_extra = action_button(label, "secondary", glyph, tip)
                btn_extra.setProperty("compact", "true")
                btn_extra.setFixedHeight(28)
                btn_extra.clicked.connect(lambda _, ser=dict(s): callback(ser))
                act_layout.addWidget(btn_extra)

            self.table.setCellWidget(row, 6, act_widget)
            self.table.setRowHeight(row, 56 if alt_titles else 48)

        if hasattr(self, "_pager_row"):
            show_pager = total_pages > 1
            self._pager_row.setVisible(show_pager)
            if show_pager:
                self.page_info_label.setText(
                    f"Page {self._page_index + 1} of {total_pages}  ({start + 1}\u2013{end} of {total:,})"
                )
                self.btn_prev_page.setEnabled(self._page_index > 0)
                self.btn_next_page.setEnabled(self._page_index + 1 < total_pages)

        if total > len(page_rows):
            self._set_status(
                f"Showing {start + 1}\u2013{end} of {total:,} matching series ({len(self._all_series):,} tracked)"
            )
        else:
            self._set_status(f"Showing {len(self._filtered_series)} of {len(self._all_series)} tracked series")
        if hasattr(self, "_table_stack"):
            self._table_stack.setCurrentIndex(1 if self._all_series else 0)

    def _center_widget(self, widget: QWidget) -> QWidget:
        wrap = QWidget()
        lay = QHBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignCenter)
        lay.addWidget(widget)
        return wrap

    def _on_open_user_uploads(self):
        if not self.username:
            return
        webbrowser.open(f"https://mangadot.net/user/{self.username}/uploads")

    def reload(self):
        self._load_data()

    def _start_sync_spinner(self):
        self._sync_spin_frames = rotating_glyph_frames("sync", Color.ACCENT, 16, frames=12)
        self._sync_spin_index = 0
        self.btn_sync.setEnabled(False)
        self.btn_sync.setText("Syncing\u2026")
        if self._sync_spin_frames:
            self.btn_sync.setIcon(self._sync_spin_frames[0])
        self._sync_spin_timer.start()

    def _advance_sync_spinner(self):
        if not shiboken6.isValid(self) or not self._sync_spin_frames:
            return
        self._sync_spin_index = (self._sync_spin_index + 1) % len(self._sync_spin_frames)
        self.btn_sync.setIcon(self._sync_spin_frames[self._sync_spin_index])

    def _stop_sync_spinner(self):
        if hasattr(self, "_sync_spin_timer") and shiboken6.isValid(self._sync_spin_timer):
            self._sync_spin_timer.stop()
        if hasattr(self, "btn_sync") and shiboken6.isValid(self.btn_sync):
            self.btn_sync.setText("Sync from MangaDot")
            ic = glyph_icon("sync", theme.PRIMARY_TEXT, 16)
            if not ic.isNull():
                self.btn_sync.setIcon(ic)

    def _set_authenticated_identity(self, sess, username: Optional[str]):
        self.session = sess
        uname = (username or "").strip()
        if uname and not self.username:
            self.username = uname
            self.stat_user.set_value(uname)
            self.btn_open_uploads.setEnabled(True)
            self.stat_user.setToolTip("Open your uploads on MangaDot")

    def _ensure_sync_session(self):
        """Return an authenticated MangaDot session before starting _ApiSyncWorker.

        Never falls back to a bare requests.Session() (which triggers HTTP 403
        Cloudflare challenges on /api/uploads/mine/series).
        """
        if self.session is not None:
            return self.session, ""

        sess, token_info = tokens.build_active_token_session()
        if sess is not None:
            self._set_authenticated_identity(sess, (token_info or {}).get("username"))
            return sess, ""

        try:
            from . import web_login_dialog
            if web_login_dialog.is_webengine_available() and web_login_dialog.has_saved_web_session():
                self._set_status("Refreshing saved In-App Browser session\u2026")
                browser_sess = net.create_base_session()
                winner, _reason = web_login_dialog.try_silent_web_refresh(
                    browser_sess, timeout_ms=5000, parent=self
                )
                if winner:
                    self._set_authenticated_identity(browser_sess, winner.get("username"))
                    return browser_sess, ""
        except Exception as e:
            logging.debug("Silent web session refresh during Upload History sync failed: %s", e)

        return None, (
            "Not signed in yet \u2014 add/select an Upload Token in Settings or sign in first before syncing."
        )

    def _on_sync_from_api(self):
        if self._sync_thread is not None and thread_is_running(self._sync_thread):
            QMessageBox.information(self, "Sync in Progress", "Metadata sync is already running in background.")
            return

        sess, auth_err = self._ensure_sync_session()
        if sess is None:
            self._set_status(auth_err)
            QMessageBox.information(self, "Sign In Required", auth_err)
            return

        self._start_sync_spinner()
        self._set_status("Starting API sync with MangaDot...")

        worker = _ApiSyncWorker(self._all_series, session=sess, username=self.username)
        worker.progress.connect(self._on_sync_progress)
        self._sync_thread, self._sync_worker = workers.run_worker(
            worker, on_finished=self._on_sync_finished, owner=self
        )

    def _on_sync_progress(self, current: int, total: int, title: str):
        if not shiboken6.isValid(self):
            return
        if total > 0:
            self._set_status(f"Syncing [{current}/{total}]: {title[:40]}...")
        else:
            self._set_status(title)

    def _on_sync_finished(self, status_message: str = "", had_error: bool = False):
        if not shiboken6.isValid(self):
            return
        self._stop_sync_spinner()
        self.btn_sync.setEnabled(True)
        msg = status_message or "MangaDot sync finished."
        self._set_status(msg)

        self._sync_thread = None
        self._sync_worker = None

        # Reload table with updated metadata
        self._load_data()
        if status_message:
            self._set_status(msg)
        if had_error:
            QMessageBox.warning(self, "MangaDot Sync Failed", msg)

    def stop_background_work(self):
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()
        self._stop_sync_spinner()
        worker = self._sync_worker
        if worker is not None and shiboken6.isValid(worker):
            worker.stop()
        thread = self._sync_thread
        if thread is not None and thread_is_running(thread):
            thread.quit()
            thread.wait(1500)


class UploadHistoryDialog(QDialog):
    """Upload History in its own window (from the settings screen)."""

    def __init__(self, parent=None, session=None, username: Optional[str] = None):
        super().__init__(parent)
        glass.attach(self)
        self.setWindowTitle("MangaDot Uploader \u2014 Upload History")
        self.resize(1080, 680)
        self.setMinimumSize(920, 520)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(14)
        self.panel = UploadHistoryPanel(self, session=session, username=username)
        outer.addWidget(self.panel, 1)
        footer = FooterBar("")
        footer.note.deleteLater()
        footer.note = self.panel.status_label
        footer._row.insertWidget(0, self.panel.status_label, 1)
        self.close_btn = action_button("Close", "secondary")
        self.close_btn.setMinimumWidth(100)
        self.close_btn.clicked.connect(self.accept)
        footer.addWidget(self.close_btn)
        outer.addWidget(footer)

    def __getattr__(self, name):
        # table, search_input, stat_* ... live on the panel
        panel = self.__dict__.get("panel")
        if panel is not None and not name.startswith("__"):
            return getattr(panel, name)
        raise AttributeError(name)

    def done(self, result):
        self.panel.stop_background_work()
        super().done(result)

    def closeEvent(self, event):
        self.panel.stop_background_work()
        super().closeEvent(event)
