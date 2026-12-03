"""Kink.com adapter.

TODO: The URL shapes and parsing below are placeholders. They will be filled in
from a capture of a real logged-in session (see docs/ARCHITECTURE.md, "What we
need from the site"). Only the site's own member download links are used.
"""

from __future__ import annotations

from ..core.models import DownloadOption, SearchPage, SearchQuery, Video
from ..core.site import SiteClient, register


@register
class KinkClient(SiteClient):
    name = "kink"
    base_url = "https://www.kink.com"
    cookie_domain = "kink.com"

    def login(self, username: str, password: str) -> None:
        raise NotImplementedError("Credential login: waiting on login form details")

    def is_logged_in(self) -> bool:
        raise NotImplementedError("Need a member-only page or cookie to check")

    def search(self, query: SearchQuery) -> SearchPage:
        raise NotImplementedError("Search: waiting on search URL/filters capture")

    def download_options(self, video: Video) -> list[DownloadOption]:
        raise NotImplementedError("Download links: waiting on video page capture")
