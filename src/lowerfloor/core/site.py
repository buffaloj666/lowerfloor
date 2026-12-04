"""Site adapter interface. Each supported site implements SiteClient."""

from __future__ import annotations

from abc import ABC, abstractmethod
from http.cookiejar import CookieJar

import httpx

from .models import Choice, DownloadOption, SearchPage, SearchQuery, Video
from .ratelimit import RateLimiter

USER_AGENT = "LowerFloor/0.1 (personal download manager)"


class AuthError(Exception):
    pass


class SiteClient(ABC):
    name: str = "base"
    base_url: str = ""

    def __init__(self, min_interval: float = 1.0) -> None:
        self.http = httpx.Client(
            base_url=self.base_url,
            headers={
                "User-Agent": USER_AGENT,
                # Ask for the normal web page, as a browser does. Without this
                # some servers answer with a different (e.g. JSON) response.
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
            follow_redirects=True,
            timeout=30.0,
        )
        self.limiter = RateLimiter(min_interval)

    def get(self, url: str, **kw) -> httpx.Response:
        """Paced GET for search/metadata pages. Backs off on 429/503."""
        self.limiter.wait()
        resp = self.http.get(url, **kw)
        if resp.status_code in (429, 503):
            self.limiter.penalize(resp.headers.get("Retry-After"))
        return resp

    def use_cookies(self, jar: CookieJar) -> None:
        for c in jar:
            self.http.cookies.set(c.name, c.value, domain=c.domain, path=c.path)

    @abstractmethod
    def login(self, username: str, password: str) -> None: ...

    @abstractmethod
    def is_logged_in(self) -> bool: ...

    @abstractmethod
    def search(self, query: SearchQuery) -> SearchPage: ...

    @abstractmethod
    def download_options(self, video: Video) -> list[DownloadOption]: ...

    # Optional: lists for the Channel and Tags dropdowns. Called after sign-in.
    def channels(self) -> list[Choice]:
        return []

    def tags(self) -> list[Choice]:
        return []


_REGISTRY: dict[str, type[SiteClient]] = {}


def register(cls: type[SiteClient]) -> type[SiteClient]:
    _REGISTRY[cls.name] = cls
    return cls


def get_site(name: str) -> type[SiteClient]:
    return _REGISTRY[name]


def available_sites() -> list[str]:
    return sorted(_REGISTRY)
