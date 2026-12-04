"""Offline demo adapter so the UI and download queue can be exercised
without touching any real site."""

from __future__ import annotations

import random
from datetime import date, timedelta

import httpx

from ..core.models import Choice, DownloadOption, SearchPage, SearchQuery, Video
from ..core.site import SiteClient, register

CHANNELS = ["Alpha Series", "Beta Series", "Gamma Series"]
PERFORMERS = ["Performer A", "Performer B", "Performer C", "Performer D"]
TAGS = ["outdoor", "studio", "interview", "behind-the-scenes"]
FILE_SIZE = 3 * 1024 * 1024


def _fake_file(request: httpx.Request) -> httpx.Response:
    start = 0
    if rng := request.headers.get("Range"):
        start = int(rng.split("=")[1].split("-")[0])
    body = b"\0" * (FILE_SIZE - start)
    status = 206 if start else 200
    return httpx.Response(status, content=body, headers={"Content-Length": str(len(body))})


@register
class DemoClient(SiteClient):
    name = "demo"
    base_url = "https://demo.invalid"
    cookie_domain = "demo.invalid"

    def __init__(self, min_interval: float = 0.0) -> None:
        super().__init__(min_interval)
        self.http = httpx.Client(base_url=self.base_url, transport=httpx.MockTransport(_fake_file))
        self._logged_in = False
        rnd = random.Random(42)
        today = date(2026, 12, 1)
        self._catalog = [
            Video(
                id=str(i),
                title=f"Demo scene {i}",
                url=f"{self.base_url}/video/{i}",
                channel=rnd.choice(CHANNELS),
                released=today - timedelta(days=i * 3),
                performers=tuple(rnd.sample(PERFORMERS, 2)),
                tags=tuple(rnd.sample(TAGS, 2)),
            )
            for i in range(1, 121)
        ]

    def login(self, username: str, password: str) -> None:
        self._logged_in = True

    def is_logged_in(self) -> bool:
        return self._logged_in

    def search(self, q: SearchQuery, per_page: int = 25) -> SearchPage:
        def match(v: Video) -> bool:
            if q.text and q.text.lower() not in v.title.lower():
                return False
            if q.channel and q.channel.lower() not in v.channel.lower():
                return False
            if q.performer and not any(q.performer.lower() in p.lower() for p in v.performers):
                return False
            if q.tags and not {t.lower() for t in q.tags} <= set(v.tags):
                return False
            if q.date_from and (not v.released or v.released < q.date_from):
                return False
            return not (q.date_to and (not v.released or v.released > q.date_to))

        hits = [v for v in self._catalog if match(v)]
        pages = max(1, -(-len(hits) // per_page))
        start = (q.page - 1) * per_page
        return SearchPage(hits[start : start + per_page], q.page, pages, last_page=q.page >= pages)

    def channels(self) -> list[Choice]:
        return [Choice(c, c) for c in CHANNELS]

    def tags(self) -> list[Choice]:
        return [Choice(t.replace("-", " ").title(), t) for t in TAGS]

    def download_options(self, video: Video) -> list[DownloadOption]:
        return [
            DownloadOption(video, f"{self.base_url}/dl/{video.id}/1080.mp4", "1080p", FILE_SIZE),
            DownloadOption(video, f"{self.base_url}/dl/{video.id}/720.mp4", "720p", FILE_SIZE),
        ]
