"""Kink.com adapter.

Uses only what a logged-in member's browser sees:

* Listings: ``/shoots?q=&channelIds=&sort=published&page=N`` and
  ``/model/<id>/<slug>?page=N``. Both render the same "shoot-thumbnail" cards
  and the same paginator.
* Shoot page ``/shoot/<id>``: the ``data-downloads`` attribute lists the member
  download files, each with the site's own ``/shoot/<id>/download?filename=...``
  link. We download through that link with the user's session cookies.

Page structure was taken from pages saved by the account owner (see
tests/fixtures). If the site changes its markup, this is the only file to fix.
"""

from __future__ import annotations

import html
import json
import re
from datetime import date, datetime
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser, LexborNode

from ..core.models import DownloadOption, SearchPage, SearchQuery, Video
from ..core.site import AuthError, SiteClient, register

BASE = "https://www.kink.com"
SESSION_COOKIE = "kinky.sess"
_SHOOT_ID = re.compile(r"/shoot/(\d+)")

# Best first. Keys are the site's "quality" values.
QUALITY_ORDER = ["4k", "high", "medium", "low"]


def channel_slug(name: str) -> str:
    """'Sex and Submission' -> 'sexandsubmission' (the site's channelIds value)."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _text(node: LexborNode | None) -> str:
    return " ".join(node.text().split()) if node else ""


def _parse_date(s: str) -> date | None:
    s = s.strip()
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def parse_listing(page_html: str, page: int = 1) -> SearchPage:
    """Parse shoot cards and the paginator from a listing page."""
    tree = LexborHTMLParser(page_html)
    videos: list[Video] = []
    seen: set[str] = set()
    for card in tree.css("div.shoot-thumbnail"):
        link = card.css_first('a[href^="/shoot/"]')
        m = _SHOOT_ID.search(link.attributes.get("href", "")) if link else None
        if not m or m.group(1) in seen:
            continue
        sid = m.group(1)
        seen.add(sid)
        title_a = card.css_first(".card-body-title a")
        title = (title_a.attributes.get("title") if title_a else None) or _text(title_a)
        chan = card.css_first("a.channel-tag")
        released = None
        for span in card.css(".shoot-thumbnail-footer span"):
            released = _parse_date(_text(span)) or released
        img = card.css_first("img[data-src]")
        videos.append(
            Video(
                id=sid,
                title=title,
                url=f"{BASE}/shoot/{sid}",
                channel=_text(chan),
                released=released,
                performers=tuple(_text(a) for a in card.css('a[href^="/model/"]')),
                thumbnail_url=img.attributes.get("data-src") if img else None,
            )
        )
    pages = [
        int(a.attributes["data-page"])
        for a in tree.css(".pagination a[data-page]")
        if (a.attributes.get("data-page") or "").isdigit()
    ]
    total = max(pages) if pages else page
    return SearchPage(videos, page, max(total, page))


def parse_shoot(page_html: str, shoot_id: str) -> tuple[Video, list[DownloadOption]]:
    """Parse a shoot page into full metadata and its member download options."""
    tree = LexborHTMLParser(page_html)
    setup: dict = {}
    node = tree.css_first("[data-setup]")
    if node:
        try:
            setup = json.loads(node.attributes.get("data-setup") or "{}")
        except json.JSONDecodeError:
            setup = {}
    track = setup.get("trackingData", {})
    perf_span = tree.css_first("h1 + span") or tree.css_first("span.text-primary")
    performers = tuple(
        _text(a).rstrip(", ") for a in (perf_span.css('a[href^="/model/"]') if perf_span else [])
    ) or tuple(track.get("modelNames", ()))
    video = Video(
        id=shoot_id,
        title=setup.get("title") or _text(tree.css_first("h1")),
        url=f"{BASE}/shoot/{shoot_id}",
        channel=_text(tree.css_first("a.channel-name")) or track.get("channelId", ""),
        released=_parse_date(track.get("publishedDate", "")),
        performers=performers,
        tags=tuple(track.get("tagIds", ())),
    )

    dl = tree.css_first("#downloadOptions[data-downloads]")
    if dl is None:
        raise AuthError(
            "No download options on this shoot page. You may be signed out, "
            "or this shoot isn't included in your membership."
        )
    raw = json.loads(html.unescape(dl.attributes.get("data-downloads") or "[]"))
    rank = {q: i for i, q in enumerate(QUALITY_ORDER)}
    raw.sort(key=lambda d: rank.get(d.get("quality"), len(rank)))
    options = []
    for d in raw:
        href = d.get("downloadHref")
        if not href:
            continue
        fname = d.get("filename") or href.rsplit("=", 1)[-1]
        options.append(
            DownloadOption(
                video=video,
                url=urljoin(BASE, href),
                quality=d.get("qualityLabel") or d.get("quality", ""),
                extension=fname.rsplit(".", 1)[-1] if "." in fname else "mp4",
                extra_headers={"Referer": video.url},
            )
        )
    return video, options


@register
class KinkClient(SiteClient):
    name = "kink"
    base_url = BASE
    cookie_domain = "kink.com"

    def login(self, username: str, password: str) -> None:
        raise NotImplementedError(
            "Password sign-in isn't supported yet. Use Account > Use browser session "
            "(or Import cookies.txt) after signing in to the site in your browser."
        )

    def is_logged_in(self) -> bool:
        return any(c.name == SESSION_COOKIE for c in self.http.cookies.jar)

    def _require_session(self) -> None:
        if not self.is_logged_in():
            raise AuthError("Not signed in. Use Account > Use browser session first.")

    def search(self, query: SearchQuery) -> SearchPage:
        self._require_session()
        perf = (query.performer or "").strip()
        model = re.search(r"/model/(\d+)(?:/([\w-]+))?", perf) or re.fullmatch(r"(\d+)", perf)
        if model:
            # A performer ID or model-page URL: list that performer's own page.
            slug = model.group(2) if model.re.groups > 1 and model.group(2) else ""
            path = f"/model/{model.group(1)}" + (f"/{slug}" if slug else "")
            resp = self.get(path, params={"page": query.page})
            perf = ""
        else:
            words = [query.text, perf, *query.tags]
            params: dict[str, str | int] = {"sort": "published", "page": query.page}
            q = " ".join(w for w in words if w).strip()
            if q:
                params["q"] = q
            if query.channel:
                params["channelIds"] = channel_slug(query.channel)
            resp = self.get("/shoots", params=params)
        resp.raise_for_status()
        result = parse_listing(resp.text, query.page)
        return _filter_dates(result, query)

    def download_options(self, video: Video) -> list[DownloadOption]:
        self._require_session()
        resp = self.get(f"/shoot/{video.id}")
        resp.raise_for_status()
        _, options = parse_shoot(resp.text, video.id)
        return options


def _filter_dates(page: SearchPage, q: SearchQuery) -> SearchPage:
    """Listings don't take a date range, so filter the page we got."""
    if not (q.date_from or q.date_to):
        return page
    keep = [
        v
        for v in page.videos
        if v.released
        and (not q.date_from or v.released >= q.date_from)
        and (not q.date_to or v.released <= q.date_to)
    ]
    return SearchPage(keep, page.page, page.total_pages)
