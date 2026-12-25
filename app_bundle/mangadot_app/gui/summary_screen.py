"""Post-upload summary screen."""
import html
import os
import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QAbstractItemView, QHeaderView, QSizePolicy, QButtonGroup,
    QScrollArea, QFrame, QGridLayout
)
from PySide6.QtGui import QPixmap
from PySide6.QtSvgWidgets import QSvgWidget

from .. import parser as parser_mod
from ..parser import norm_filepath
from .. import util
from .widgets import heading, StatCard, hint_label, make_flat_link
from .widgets import (action_button, align_headers, FooterBar, TitledCard, SegmentedToggle)
from .theme import Color

COL_NUMBER = 0
COL_TITLE = 1
COL_GROUP = 2


def _format_origin(code):
    # Single source of truth for the country table lives in util.py -
    # this module used to carry its own verbatim copy that could drift.
    return util.format_origin(code)


class SummaryScreen(QWidget):
    done_requested = Signal()
    upload_again_requested = Signal()

    def __init__(self, manga_id, upload_type, username, group_label,
                 all_files, failed_set, elapsed, per_file_group_map=None,
                 per_file_scanlator_map=None, is_group_upload=None,
                 batch_group_ids=None, parent=None, saved_set=(), cancelled=False):
        """failed_set: every file that isn't uploaded. saved_set: those of them that can
        be resumed later. cancelled: the user stopped it."""
        super().__init__(parent)
        self.saved_set = set(saved_set) & set(failed_set)
        self.cancelled = cancelled
        self.manga_id = manga_id
        self.upload_type = upload_type
        self.username = username
        self.group_label = group_label
        self.all_files = all_files
        self.failed_set = failed_set
        self.elapsed = elapsed
        self.chapter_map = {}
        self.per_file_group_map = per_file_group_map or {}
        self.per_file_scanlator_map = per_file_scanlator_map or {}
        self.is_group_upload = is_group_upload
        self.batch_group_ids = batch_group_ids or []

        # Table sort order for the uploaded-chapters list below - mirrors
        # the site's own Newest/Oldest toggle (see the chapter list on a
        # manga page). "newest" = highest chapter/volume number first
        # (matches the old hardcoded behavior); "oldest" = chapter-number
        # ascending, i.e. natural reading order.
        self._sort_order = "newest"

        self._cover_pixmap_source = None

        self._build_ui()

    def _attribution_display_for(self, f):
        """What to show in the Group column for one successfully-uploaded
        file - reflecting what was actually attributed on upload, not
        just what the filename happened to contain.

        f["groups"] is the raw bracket-tag text extracted from the
        filename at parse time (e.g. "[SomeGroup]") and is never updated
        to reflect whether that tag actually resolved to a real group on
        the site. Showing it directly (the old behavior) meant a file
        whose tag failed to resolve - and which the user explicitly
        chose to upload without a group for - would still display that
        original tag text in the summary, looking exactly like a
        successful attribution. This checks the actual per-file
        resolution data from the group-config step instead.
        """
        if self.is_group_upload is False:
            # Individual scanlator mode: one name applies to everything,
            # unless a specific file had a per-file override set during
            # review. Never affected by the bracket-tag resolution bug -
            # there's no auto-detection step to silently fail here.
            norm_path = norm_filepath(f["filepath"]) if f.get("filepath") else None
            if norm_path and norm_path in self.per_file_scanlator_map:
                return self.per_file_scanlator_map[norm_path]
            return self.group_label or "-"

        if self.is_group_upload is True:
            norm_path = norm_filepath(f["filepath"]) if f.get("filepath") else None
            scanlator = (
                (self.per_file_scanlator_map.get(norm_path) if norm_path else None)
                or f.get("scanlator")
            )
            if scanlator:
                return f"Scanlator: {scanlator}"
            has_per_file_override = bool(norm_path and self.per_file_group_map.get(norm_path))
            has_batch_group = bool(self.batch_group_ids)
            if has_per_file_override:
                # This file was explicitly re-pointed at a different group
                # during review (see title_review_screen._on_change_group_
                # selected), which sets f["groups"] and f["group_id"]
                # together from the same resolved dialog result - so
                # f["groups"] is trustworthy here, unlike the raw
                # filename-parsed bracket tag the docstring above warns
                # about. Show the file's own group rather than the
                # whole-batch label, since they can now legitimately
                # differ within one upload.
                if f.get("groups"):
                    return ", ".join(f["groups"])
                return self.group_label or "-"
            if has_batch_group:
                # No per-file override: this file correctly inherits the
                # uniform whole-batch group that applies to every
                # unoverridden file (see uploader.py's process_uploads,
                # which unions batch-level group_ids into every chunk).
                return self.group_label or "-"
            # No per-file override AND no batch-level group at all: this
            # file genuinely uploaded with no group attribution.
            return "No group (unresolved)"

        # is_group_upload is None: caller didn't pass the new attribution
        # data (e.g. an older/unmigrated call site). Fall back to the
        # previous behavior rather than mislabel every row.
        return ", ".join(f["groups"]) if f.get("groups") else (self.group_label or "-")

    def _build_sort_toggle(self):
        """Newest/Oldest switch for the uploaded-chapters table (the same
        order choice as the site's own chapter list)."""
        row = QHBoxLayout()
        row.setSpacing(0)
        self.sort_toggle = SegmentedToggle([("newest", "Newest"), ("oldest", "Oldest")], current=self._sort_order)
        self.sort_toggle.changed.connect(self._on_sort_changed)
        row.addWidget(self.sort_toggle)
        return row

    def _on_sort_changed(self, order):
        if order == self._sort_order:
            return
        self._sort_order = order
        self._populate_uploaded_table()

    def _populate_uploaded_table(self):
        """(Re)fills the uploaded-chapters table from self._successful_files
        in the currently-selected sort order. Safe to call again after the
        toggle changes - just rebuilds the rows in place."""
        ordered = sorted(
            self._successful_files,
            key=lambda x: x["number"],
            reverse=(self._sort_order == "newest"),
        )

        self.uploaded_table.setRowCount(len(ordered))
        for row, f in enumerate(ordered):
            unit = "Ch." if self.upload_type == "chapter" else "Vol."
            num_str = f"{unit} {parser_mod.fmt_num(f['number'])}"
            group_str = self._attribution_display_for(f)

            item_num = QTableWidgetItem(num_str)
            item_num.setData(Qt.UserRole, float(f["number"]))
            self.uploaded_table.setItem(row, COL_NUMBER, item_num)
            self.uploaded_table.setItem(row, COL_TITLE, QTableWidgetItem(f["title"]))
            self.uploaded_table.setItem(row, COL_GROUP, QTableWidgetItem(group_str))

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        root.addWidget(scroll, 1)
        content = QWidget()
        scroll.setWidget(content)

        outer = QVBoxLayout(content)
        outer.setContentsMargins(14, 10, 14, 12)
        outer.setSpacing(12)

        total = len(self.all_files)
        uploaded = total - len(self.failed_set)
        all_ok = not self.failed_set

        successful_files = [f for f in self.all_files if f["filename"] not in self.failed_set]
        self._successful_files = successful_files

        total_bytes = sum(f.get("size", 0) for f in self._successful_files)
        avg_speed = (total_bytes / self.elapsed) if self.elapsed > 0 else 0
        speed_str = f"{util.fmt_size(int(round(avg_speed)))}/s"

        unit = "volume" if self.upload_type == "volume" else "chapter"
        lost = set(self.failed_set) - self.saved_set
        outer.addWidget(heading(
            "Upload complete" if all_ok else "Upload paused" if self.saved_set
            else "Upload cancelled" if self.cancelled else "Upload finished with some failures",
            f"{uploaded} of {total} {unit}(s) processed in {util.fmt_duration(self.elapsed)}.",
            glyph="check" if all_ok else "warning",
        ))

        # ---- the numbers ----
        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)
        stats_row.addWidget(StatCard(str(uploaded), "Uploaded", kind="success", glyph="check", clickable=False), 1)
        if self.saved_set:
            stats_row.addWidget(StatCard(str(len(self.saved_set)), "Saved for later", kind="warning", glyph="pause",
                                         clickable=False), 1)
        if lost:
            stats_row.addWidget(StatCard(str(len(lost)), "Not uploaded" if self.cancelled else "Failed", kind="danger", glyph="error",
                                         clickable=False), 1)
        stats_row.addWidget(StatCard(util.fmt_duration(self.elapsed), "Time taken", kind="accent", glyph="clock",
                                     clickable=False), 1)
        stats_row.addWidget(StatCard(speed_str, "Avg speed", kind="neutral", glyph="speed", clickable=False), 1)
        outer.addLayout(stats_row)

        if self.saved_set:
            saved_label = QLabel("The rest is saved. Resume it from the start page.")
            saved_label.setProperty("role", "muted")
            outer.addWidget(saved_label)
        if lost:
            names = sorted(os.path.basename(f) for f in lost)
            fail_label = QLabel(
                f"<b>{'Not uploaded' if self.cancelled else 'Failed'}:</b> " + ", ".join(names[:10]) +
                (f"  (+{len(names) - 10} more)" if len(names) > 10 else "")
            )
            fail_label.setWordWrap(True)
            fail_label.setToolTip("\n".join(sorted(lost)))
            fail_label.setProperty("notice", "danger")
            outer.addWidget(fail_label)

        # ---- the manga: cover, details, links ----
        manga_card = TitledCard("Manga", "mangaCard")
        cover_meta_hbox = QHBoxLayout()
        cover_meta_hbox.setSpacing(16)

        self.cover_label = QLabel()
        self.cover_label.setFixedSize(96, 136)
        self.cover_label.setScaledContents(False)
        self.cover_label.setAlignment(Qt.AlignCenter)
        self.cover_label.setProperty("role", "picture")
        self.cover_label.setText("Loading…")
        cover_meta_hbox.addWidget(self.cover_label, 0, Qt.AlignTop)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(3)
        meta_col.setAlignment(Qt.AlignTop)

        self.title_label = QLabel("Fetching manga details…")
        self.title_label.setProperty("role", "muted")
        self.title_label.setWordWrap(True)
        meta_col.addWidget(self.title_label)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.genre_label = QLabel("")
        self.genre_label.setWordWrap(True)
        self.origin_label = QLabel("")
        self.origin_label.setWordWrap(True)
        self.author_label = QLabel("")
        self.author_label.setWordWrap(True)
        self.artist_label = QLabel("")
        self.artist_label.setWordWrap(True)
        self.rating_label = QLabel("")
        self.rating_label.setWordWrap(True)
        self.attribution_label = QLabel(f"<b><i>Attribution:</i></b> {html.escape(self.group_label or '-')}")
        self.attribution_label.setWordWrap(True)

        # details in two columns so the card stays short
        details_grid = QGridLayout()
        details_grid.setHorizontalSpacing(24)
        details_grid.setVerticalSpacing(3)
        for i, lb in enumerate((self.status_label, self.genre_label, self.origin_label,
                                self.author_label, self.artist_label, self.rating_label)):
            details_grid.addWidget(lb, i // 2, i % 2)
        details_grid.addWidget(self.attribution_label, 3, 0, 1, 2)
        details_grid.setColumnStretch(0, 1)
        details_grid.setColumnStretch(1, 1)
        meta_col.addLayout(details_grid)

        self.synopsis_label = QLabel("")
        self.synopsis_label.setWordWrap(True)
        self.synopsis_label.setProperty("role", "muted")
        meta_col.addWidget(self.synopsis_label)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.open_manga_button = action_button("Open manga page", "primary", "open")
        self.open_manga_button.clicked.connect(
            lambda: webbrowser.open(f"https://mangadot.net/manga/{self.manga_id}")
        )
        button_row.addWidget(self.open_manga_button)
        self.edit_manga_button = action_button("Edit uploads", "secondary", "edit",
                                               "Your uploads of this series on MangaDot")
        self.edit_manga_button.clicked.connect(
            lambda: webbrowser.open(f"https://mangadot.net/user/{self.username}/uploads?series={self.manga_id}")
        )
        button_row.addWidget(self.edit_manga_button)
        button_row.addStretch(1)
        meta_col.addSpacing(4)
        meta_col.addLayout(button_row)

        cover_meta_hbox.addLayout(meta_col, 1)
        manga_card.addLayout(cover_meta_hbox)
        outer.addWidget(manga_card)

        # ---- what went up ----
        list_card = TitledCard(f"Uploaded {unit}s", "uploadedCard")
        list_header_row = QHBoxLayout()
        list_header_row.addWidget(hint_label("Double-click a row to open it on MangaDot."), 1)
        list_header_row.addLayout(self._build_sort_toggle())
        list_card.addLayout(list_header_row)

        self.uploaded_table = QTableWidget()
        self.uploaded_table.setColumnCount(3)
        self.uploaded_table.setHorizontalHeaderLabels(["Number", "Title", "Group"])
        align_headers(self.uploaded_table, left=(COL_NUMBER, COL_TITLE, COL_GROUP))
        self.uploaded_table.verticalHeader().setVisible(False)
        self.uploaded_table.verticalHeader().setDefaultSectionSize(34)
        self.uploaded_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.uploaded_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.uploaded_table.setShowGrid(False)
        self.uploaded_table.setMinimumHeight(180)
        self.uploaded_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        header = self.uploaded_table.horizontalHeader()
        header.setSectionResizeMode(COL_NUMBER, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_TITLE, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_GROUP, QHeaderView.ResizeToContents)
        header.setHighlightSections(False)

        self._populate_uploaded_table()

        self.uploaded_table.itemDoubleClicked.connect(self._on_row_double_clicked)
        list_card.addWidget(self.uploaded_table)
        outer.addWidget(list_card, 1)

        # ---- footer ----
        self.footer = FooterBar("Upload another folder, or close the uploader.")
        self.upload_again_button = action_button("Upload again", "secondary", "refresh")
        self.upload_again_button.clicked.connect(self.upload_again_requested.emit)
        self.footer.add_left(self.upload_again_button)
        self.close_button = action_button("Done", "primary", "check")
        self.close_button.setMinimumWidth(120)
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.done_requested.emit)
        self.footer.addWidget(self.close_button)
        self.footer_wrap = QWidget()
        footer_wrap = QHBoxLayout(self.footer_wrap)
        footer_wrap.setContentsMargins(14, 0, 14, 10)
        footer_wrap.addWidget(self.footer)
        root.addWidget(self.footer_wrap)

    def set_footer_visible(self, visible: bool):
        if hasattr(self, "footer_wrap"):
            self.footer_wrap.setVisible(bool(visible))

    def set_details(self, details, cover_bytes, chapter_map):
        self.chapter_map = chapter_map

        if not details:
            self.title_label.setText("Could not load details for this manga.")
            self.cover_label.setText("No cover")
            return

        from html import escape

        accent = Color.ACCENT
        title_html = f"<span style='font-size:15px; font-weight:700; color:{accent};'>{escape(details['title'])}</span>"
        if details.get("alt_title"):
            title_html += f"<br><i style='color:{Color.TEXT_MUTED};'>{escape(details['alt_title'])}</i>"
        self.title_label.setText(title_html)

        self.status_label.setText(f"<b><i>Status:</i></b> <span style='color:{Color.SUCCESS};'>{escape(str(details['status']).upper())}</span>")

        if details.get("genres"):
            self.genre_label.setText("<b><i>Genres:</i></b> " + escape(", ".join(details["genres"])))
        else:
            self.genre_label.setText(f"<b><i>Genres:</i></b> <span style='color:{Color.TEXT_MUTED};'>(not found: genres)</span>")

        if details.get("origin"):
            self.origin_label.setText(f"<b><i>Origin:</i></b> {escape(_format_origin(details['origin']))}")
        else:
            self.origin_label.setText(f"<b><i>Origin:</i></b> <span style='color:{Color.TEXT_MUTED};'>(not found: origin)</span>")

        if details.get("authors"):
            self.author_label.setText(f"<b><i>Author:</i></b> {escape(details['authors'])}")
        else:
            self.author_label.setText(f"<b><i>Author:</i></b> <span style='color:{Color.TEXT_MUTED};'>(not found: author)</span>")

        if details.get("artists"):
            self.artist_label.setText(f"<b><i>Artist:</i></b> {escape(details['artists'])}")
        else:
            self.artist_label.setText(f"<b><i>Artist:</i></b> <span style='color:{Color.TEXT_MUTED};'>(not found: artist)</span>")

        if details.get("rating"):
            self.rating_label.setText(f"<b><i>Rating:</i></b> <b><i style='color:{Color.WARNING};'>{escape(details['rating'])}</i></b>")
        else:
            self.rating_label.setText(f"<b><i>Rating:</i></b> <span style='color:{Color.TEXT_MUTED};'>(not found: rating)</span>")

        if details.get("description"):
            desc = details["description"].strip().replace("\n", " ")
            if len(desc) > 130:
                desc = desc[:130].rsplit(" ", 1)[0] + "\u2026"
            self.synopsis_label.setText(f"<span style='color:{Color.TEXT_SECONDARY};'>{escape(desc)}</span>")
        else:
            self.synopsis_label.setText(f"<span style='color:{Color.TEXT_MUTED};'>(not found: synopsis)</span>")

        if cover_bytes:
            pixmap = QPixmap()
            if pixmap.loadFromData(cover_bytes):
                self._cover_pixmap_source = pixmap
                self._rescale_cover_pixmap()
            else:
                self._cover_pixmap_source = None
                self.cover_label.setText("No cover")
        else:
            self._cover_pixmap_source = None
            self.cover_label.setText("No cover")

    def _rescale_cover_pixmap(self):
        if not self._cover_pixmap_source:
            return
        target_size = self.cover_label.size()
        if target_size.width() <= 0 or target_size.height() <= 0:
            return
        self.cover_label.setPixmap(
            self._cover_pixmap_source.scaled(
                target_size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale_cover_pixmap()

    def _on_row_double_clicked(self, item):
        row = item.row()
        col0_item = self.uploaded_table.item(row, COL_NUMBER)
        if not col0_item:
            return

        raw_num = col0_item.data(Qt.UserRole)
        if raw_num is None:
            return

        chapter_num_str = f"{round(float(raw_num), 4):g}"
        chapter_id = self.chapter_map.get(chapter_num_str)

        if chapter_id:
            endpoint = "volume" if self.upload_type == "volume" else "chapter"
            webbrowser.open(f"https://mangadot.net/{endpoint}/{chapter_id}?source=user")
        else:
            webbrowser.open(f"https://mangadot.net/manga/{self.manga_id}")