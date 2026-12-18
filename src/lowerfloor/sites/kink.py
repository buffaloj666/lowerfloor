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
from pathlib import Path
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser, LexborNode

from ..core.models import Choice, DownloadOption, SearchPage, SearchQuery, Video
from ..core.site import AuthError, SiteClient, register

BASE = "https://www.kink.com"
SESSION_COOKIE = "kinky.sess"
# Set by the site when you click "Enter Kink" on its adults-only notice. Firefox
# keeps it only in memory, so it isn't in the profile we import from; we set it
# for the user, who has already accepted that notice in their own browser.
AGE_GATE_COOKIE = ("age_gate_accepted", "1")
_AGE_GATE_MARKER = "modals-age-verification"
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


# Shoot cards: the older Bootstrap layout, and the Tailwind layout the site
# switched to in December 2026 (marked only by a data-testid).
_CARDS = 'div.shoot-thumbnail, [data-testid$="shoot-thumbnail"]'
_PAGE_LINKS = '.pagination [data-page], [aria-label="pagination"] [data-page]'


def _card_title(card: LexborNode) -> str:
    for sel in (".card-body-title a", 'a[href^="/shoot/"][title]'):
        a = card.css_first(sel)
        if a is not None and (a.attributes.get("title") or _text(a)):
            return a.attributes.get("title") or _text(a)
    fav = card.css_first('[data-type="shoot"][data-title]')
    return (fav.attributes.get("data-title") or "") if fav else ""


def _card_thumbnail(card: LexborNode) -> str | None:
    img = card.css_first("img[data-src]")
    if img is not None:
        return img.attributes.get("data-src")
    for img in card.css("img[src]"):
        src = img.attributes.get("src") or ""
        if "/shoots/" in src:
            return src
    return None


def parse_listing(page_html: str, page: int = 1) -> SearchPage:
    """Parse shoot cards and the paginator from a listing page."""
    tree = LexborHTMLParser(page_html)
    videos: list[Video] = []
    seen: set[str] = set()
    for card in tree.css(_CARDS):
        link = card.css_first('a[href^="/shoot/"]')
        m = _SHOOT_ID.search(link.attributes.get("href", "")) if link else None
        if not m or m.group(1) in seen:
            continue
        sid = m.group(1)
        seen.add(sid)
        title = _card_title(card)
        chan = card.css_first("a.channel-tag") or card.css_first('a[href^="/channel/"]')
        released = None
        for span in card.css("span"):  # the one whose whole text is a date
            released = _parse_date(_text(span)) or released
        videos.append(
            Video(
                id=sid,
                title=title,
                url=f"{BASE}/shoot/{sid}",
                channel=_text(chan),
                released=released,
                performers=tuple(_text(a) for a in card.css('a[href^="/model/"]')),
                thumbnail_url=_card_thumbnail(card),
            )
        )
    pages = [
        int(a.attributes["data-page"])
        for a in tree.css(_PAGE_LINKS)
        if (a.attributes.get("data-page") or "").isdigit()
    ]
    ids = tuple(v.id for v in videos)
    if pages:
        total = max(*pages, page)
        return SearchPage(videos, page, total, last_page=page >= total, raw_ids=ids)
    # No page links: the count is unknown, so keep going until a page is empty.
    return SearchPage(videos, page, None, last_page=not videos, raw_ids=ids)


def _favorites(page_html: str, kind: str) -> list[tuple[LexborNode, str]]:
    """Cards on the index pages each carry a favorite button with the site's ID."""
    tree = LexborHTMLParser(page_html)
    out, seen = [], set()
    # Old layout: .favorite-button; Tailwind layout (Dec 2026): a plain button.
    sel = f'.favorite-button[data-type="{kind}"][data-id], button[data-type="{kind}"][data-id]'
    for fav in tree.css(sel):
        value = (fav.attributes.get("data-id") or "").strip()
        if value and value not in seen:
            seen.add(value)
            out.append((fav, value))
    return out


def parse_channels(page_html: str) -> list[Choice]:
    """/channels: one card per channel. The ID is the listings' channelIds value."""
    out = []
    for fav, value in _favorites(page_html, "channel"):
        card = fav.parent
        while card is not None and "channel-thumbnail" not in (card.attributes.get("class") or ""):
            card = card.parent
        name = _text(card.css_first("a.h5")) if card else ""
        out.append(Choice(name or fav.attributes.get("data-title") or value, value))
    return sorted(out, key=lambda c: c.label.lower())


def parse_tags(page_html: str) -> list[Choice]:
    """/tag: one card per tag. The ID is the listings' tagIds value."""
    out = []
    for fav, value in _favorites(page_html, "tag"):
        card = fav.parent
        name = _text(card.css_first(".category-name")) if card else ""
        out.append(Choice(name or fav.attributes.get("data-title") or value, value))
    return sorted(out, key=lambda c: c.label.lower())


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

    def __init__(self, min_interval: float = 1.0) -> None:
        super().__init__(min_interval)
        self._accept_age_notice()

    def _accept_age_notice(self) -> None:
        name, value = AGE_GATE_COOKIE
        self.http.cookies.set(name, value, domain="www.kink.com", path="/")

    def use_cookies(self, jar) -> None:
        super().use_cookies(jar)
        self._accept_age_notice()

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
            params: list[tuple[str, str | int]] = [("sort", "published"), ("page", query.page)]
            q = " ".join(w for w in (query.text, perf) if w).strip()
            if q:
                params.append(("q", q))
            if query.channel:
                params.append(("channelIds", channel_slug(query.channel)))
            # The site's own filter form sends one tagIds field per ticked tag.
            params += [("tagIds", t) for t in query.tags]
            resp = self.get("/shoots", params=params)
        resp.raise_for_status()
        result = parse_listing(resp.text, query.page)
        if not result.videos and query.page == 1:
            result = SearchPage([], 1, 1, self._diagnose(resp), last_page=True)
        return _filter_dates(result, query)

    def _diagnose(self, resp) -> str:
        """Explain an empty result page and save a sanitized copy for debugging."""
        title = _text(LexborHTMLParser(resp.text).css_first("title")) or "(no title)"
        if _AGE_GATE_MARKER in resp.text:
            title += " [the site's adults-only notice was shown instead of results]"
        names = sorted({c.name for c in self.http.cookies.jar})
        path = save_debug_page(resp.text)
        hops = " -> ".join(str(r.status_code) for r in resp.history)
        return (
            "No results found on that page.\n\n"
            f"Requested: {resp.request.url}\n"
            f"Final URL: {resp.url}\n"
            f"HTTP status: {resp.status_code}" + (f" (after redirects {hops})" if hops else "")
            + f"\nContent type: {resp.headers.get('content-type', '?')}\n"
            f"Page title: {title}\n"
            f"Page size: {len(resp.text):,} characters\n"
            f"Cookies sent: {', '.join(names) or 'none'}\n\n"
            f"A copy of the page with personal data removed was saved to:\n{path}"
        )

    def channels(self) -> list[Choice]:
        resp = self.get("/channels")
        resp.raise_for_status()
        return parse_channels(resp.text)

    def tags(self) -> list[Choice]:
        resp = self.get("/tag")
        resp.raise_for_status()
        return parse_tags(resp.text)

    def download_options(self, video: Video) -> list[DownloadOption]:
        self._require_session()
        resp = self.get(f"/shoot/{video.id}")
        resp.raise_for_status()
        _, options = parse_shoot(resp.text, video.id)
        return options


_SECRETS = [
    (re.compile(r"token=[0-9a-zA-Z]+"), "token=REDACTED"),
    (re.compile(r"([?&](?:amp;)?s=)[0-9a-f]{16,}"), r"\1sig"),
    (re.compile(r'(csrf[-_a-zA-Z]*["\']?\s*[:=]\s*["\'])[^"\']+', re.I), r"\1REDACTED"),
    (re.compile(r'(name="csrf[-_a-z]*"\s+content=")[^"]+', re.I), r"\1REDACTED"),
    (re.compile(r'(data-(?:member|session|device|request)-id=")[^"]+'), r"\1REDACTED"),
    (re.compile(r'("?member_?id"?\s*[:=]\s*"?)\d+', re.I), r"\g<1>0"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "email@redacted"),
    (re.compile(r'("k"\s*:\s*")[0-9a-f]+'), r"\1REDACTED"),
    # The account menu shows the member's username.
    (re.compile(r'(class="dropdown-header[^"]*">)[^<]*'), r"\1member"),
]


_CSRF_VALUE = re.compile(
    r'csrf[^<>]{0,60}?(?:content|value)="([^"]{8,})"'  # <meta/input ... content|value="...">
    r'|csrf[-_a-z]*["\']?\s*[:=]\s*["\']([^"\']{8,})',  # csrf-token="..." or "_csrf":"..."
    re.I,
)


def sanitize_html(text: str) -> str:
    # Remove every copy of any CSRF token, wherever it appears.
    for m in _CSRF_VALUE.finditer(text):
        token = m.group(1) or m.group(2)
        text = text.replace(token, "REDACTED")
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text


def save_debug_page(text: str) -> Path:
    from platformdirs import user_cache_dir

    path = Path(user_cache_dir("lowerfloor")) / "last-empty-page.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sanitize_html(text), encoding="utf-8")
    return path


def _filter_dates(page: SearchPage, q: SearchQuery) -> SearchPage:
    """Listings don't take a date range, so filter the page we got.

    Both /shoots (sort=published) and model pages list newest first, so once a
    page reaches shoots older than the start date, every later page is older
    still and there is nothing more to fetch.
    """
    if not (q.date_from or q.date_to):
        return page
    dates = [v.released for v in page.videos if v.released]
    past_start = bool(q.date_from and dates and min(dates) < q.date_from)
    keep = [
        v
        for v in page.videos
        if v.released
        and (not q.date_from or v.released >= q.date_from)
        and (not q.date_to or v.released <= q.date_to)
    ]
    return SearchPage(
        keep, page.page, page.total_pages, page.note, page.last_page or past_start, page.raw_ids
    )
