"""Per-series batch state model for single and multi-series uploads."""
from dataclasses import dataclass, field
import os
from typing import Optional
import uuid

from . import parser as parser_mod


@dataclass
class SeriesJob:
    """Holds all per-series configuration, scan, review, and result state."""

    folder: str
    display_name: str = ""
    job_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    upload_type: str = "chapter"
    language: str = "en"
    manga_id: Optional[int] = None
    manga_title: Optional[str] = None
    manga_details: Optional[dict] = None
    cover_bytes: Optional[bytes] = None
    search_query: str = ""
    search_results: Optional[list] = None
    selected_search_index: int = -1

    group_config: Optional[dict] = None
    scanned_files: list = field(default_factory=list)
    per_file_language_map: dict = field(default_factory=dict)
    review_files: list = field(default_factory=list)
    stitch_spreads: object = False      # see compressor.stitch_choice
    auto_volume_cover: bool = False

    # Upload execution & summary state
    status: str = "pending"  # pending | uploading | done | partial | failed | paused | cancelled
    failed_set: set = field(default_factory=set)        # every file that isn't uploaded
    saved_set: set = field(default_factory=set)         # those of them that can be resumed later
    elapsed: float = 0.0
    last_per_file_group_map: dict = field(default_factory=dict)
    last_per_file_scanlator_map: dict = field(default_factory=dict)
    last_per_file_language_map: dict = field(default_factory=dict)

    def __post_init__(self):
        self.folder = os.path.normpath(self.folder) if self.folder else ""
        if not self.display_name and self.folder:
            self.display_name = os.path.basename(self.folder) or self.folder

    @classmethod
    def from_folder(cls, folder: str, default_language: str = "en", default_upload_type: str = "chapter"):
        """Create a SeriesJob seeded with guessed query and folder language."""
        norm = os.path.normpath(folder)
        guessed_query = parser_mod.guess_search_query_from_folder(norm) or (os.path.basename(norm) or norm)
        guessed_lang = parser_mod.guess_language_from_path(norm) or default_language or "en"
        return cls(
            folder=norm,
            display_name=os.path.basename(norm) or norm,
            upload_type=default_upload_type or "chapter",
            language=guessed_lang,
            search_query=guessed_query,
        )

    @property
    def target_label(self) -> str:
        return self.manga_title or self.display_name or f"Manga {self.manga_id or '?'}"

    @property
    def is_matched(self) -> bool:
        return self.manga_id is not None

    def to_queue_entry(self) -> dict:
        """Serialize queueable state for queue-aware paused_upload persistence."""
        return {
            "job_id": self.job_id,
            "folder": self.folder,
            "display_name": self.display_name,
            "upload_type": self.upload_type,
            "language": self.language,
            "manga_id": self.manga_id,
            "manga_title": self.manga_title,
            "manga_details": self.manga_details,
            "group_config": self.group_config,
            "per_file_language_map": dict(self.per_file_language_map or {}),
            "review_files": list(self.review_files or []),
            "stitch_spreads": self.stitch_spreads,
            "auto_volume_cover": bool(self.auto_volume_cover),
            "status": self.status,
            "failed_set": sorted(self.failed_set or ()),
            "elapsed": float(self.elapsed or 0.0),
            "last_per_file_group_map": dict(self.last_per_file_group_map or {}),
            "last_per_file_scanlator_map": dict(self.last_per_file_scanlator_map or {}),
            "last_per_file_language_map": dict(self.last_per_file_language_map or {}),
        }

    @classmethod
    def from_queue_entry(cls, data: dict) -> "SeriesJob":
        """Reconstruct a SeriesJob from serialized queue state."""
        return cls(
            job_id=data.get("job_id") or uuid.uuid4().hex[:10],
            folder=data.get("folder") or "",
            display_name=data.get("display_name") or "",
            upload_type=data.get("upload_type") or "chapter",
            language=data.get("language") or "en",
            manga_id=data.get("manga_id"),
            manga_title=data.get("manga_title"),
            manga_details=data.get("manga_details"),
            group_config=data.get("group_config"),
            per_file_language_map=dict(data.get("per_file_language_map") or {}),
            review_files=list(data.get("review_files") or []),
            stitch_spreads=data.get("stitch_spreads") or False,
            auto_volume_cover=bool(data.get("auto_volume_cover", False)),
            status=data.get("status") or "pending",
            failed_set=set(data.get("failed_set") or ()),
            elapsed=float(data.get("elapsed") or 0.0),
            last_per_file_group_map=dict(data.get("last_per_file_group_map") or {}),
            last_per_file_scanlator_map=dict(data.get("last_per_file_scanlator_map") or {}),
            last_per_file_language_map=dict(data.get("last_per_file_language_map") or {}),
        )
