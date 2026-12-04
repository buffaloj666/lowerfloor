"""Plain data types shared by the core, site adapters and UI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Choice:
    """An option for a search field: what the user sees, and what the site wants."""

    label: str
    value: str


@dataclass(frozen=True)
class SearchQuery:
    text: str = ""
    channel: str | None = None
    performer: str | None = None
    tags: tuple[str, ...] = ()  # tag values (Choice.value) from SiteClient.tags()
    date_from: date | None = None
    date_to: date | None = None
    page: int = 1


@dataclass(frozen=True)
class Video:
    id: str
    title: str
    url: str
    channel: str = ""
    released: date | None = None
    performers: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    thumbnail_url: str | None = None


@dataclass(frozen=True)
class SearchPage:
    videos: list[Video]
    page: int = 1
    total_pages: int | None = None
    note: str = ""  # shown to the user, e.g. why a page came back empty
    last_page: bool = False  # True when there is nothing after this page
    # IDs of every shoot on the page before local filters (e.g. dates) were
    # applied, so callers can tell a repeated page from a filtered-out one.
    raw_ids: tuple[str, ...] = ()

    @property
    def has_more(self) -> bool:
        if self.last_page:
            return False
        return self.total_pages is None or self.page < self.total_pages


@dataclass(frozen=True)
class DownloadOption:
    """A concrete, authenticated file the site offers to members."""

    video: Video
    url: str
    quality: str = ""
    size_bytes: int | None = None
    extension: str = "mp4"
    extra_headers: dict[str, str] = field(default_factory=dict)
