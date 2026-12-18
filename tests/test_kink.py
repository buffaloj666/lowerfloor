"""Kink adapter tests against trimmed, sanitized copies of real pages."""

from datetime import date
from pathlib import Path

import httpx
import pytest

from lowerfloor.core.downloads import pick_option
from lowerfloor.core.models import SearchQuery, Video
from lowerfloor.core.site import AuthError
from lowerfloor.sites.kink import (
    KinkClient,
    channel_slug,
    parse_channels,
    parse_listing,
    parse_shoot,
    parse_tags,
)

FIX = Path(__file__).parent / "fixtures"
LISTING = (FIX / "listing.html").read_text()
SHOOT = (FIX / "shoot.html").read_text()


def test_parse_listing_cards_and_pages():
    page = parse_listing(LISTING)
    assert len(page.videos) == 3
    v = page.videos[0]
    assert v.id == "108512"
    assert v.title == "I Want More…Anal"
    assert v.channel == "Sex And Submission"
    assert v.released == date(2026, 11, 20)
    assert v.performers == ("Iris Leon", "Codey Steele")
    assert v.url == "https://www.kink.com/shoot/108512"
    assert page.total_pages == 8


def test_parse_listing_tailwind_layout_from_december_2026():
    # Saved by the app on 2026-12-18 (cards trimmed to 3); the site dropped the
    # old Bootstrap class names, so cards are found by data-testid.
    page = parse_listing((FIX / "listing_2026_12.html").read_text())
    assert [v.id for v in page.videos] == ["108615", "108512", page.videos[2].id]
    v = page.videos[0]
    assert v.title == "Rebel Without a Cause"
    assert v.channel == "Sex And Submission"
    assert v.released == date(2026, 12, 4)
    assert v.performers == ("Rebel Rhyder", "Xander Corvus")
    assert v.url == "https://www.kink.com/shoot/108615"
    assert v.thumbnail_url and "/shoots/108615/" in v.thumbnail_url
    assert page.total_pages == 38 and page.has_more
    assert all(x.title and x.channel and x.released for x in page.videos)


def test_parse_shoot_metadata_and_downloads():
    video, opts = parse_shoot(SHOOT, "108512")
    assert video.title == "I Want More…Anal"
    assert video.channel == "Sex And Submission"
    assert video.released == date(2026, 11, 20)
    assert video.performers == ("Iris Leon", "Codey Steele")
    assert "rope-bondage" in video.tags
    assert [o.quality for o in opts] == ["4K", "1080p", "720p", "480p"]
    assert opts[1].url == "https://www.kink.com/shoot/108512/download?filename=108512_shoot_high.mp4"
    assert opts[1].extra_headers["Referer"] == "https://www.kink.com/shoot/108512"


def test_shoot_without_downloads_means_not_entitled():
    with pytest.raises(AuthError):
        parse_shoot("<html><h1>x</h1></html>", "1")


def test_pick_quality_prefers_then_falls_back():
    _, opts = parse_shoot(SHOOT, "108512")
    assert pick_option(opts).quality == "4K"
    assert pick_option(opts, "720p").quality == "720p"
    assert pick_option(opts[:2], "480p").quality == "1080p"  # nothing lower: lowest offered
    assert pick_option([], "720p") is None


def test_channel_slug():
    assert channel_slug("Sex and Submission") == "sexandsubmission"


def _client(handler):
    c = KinkClient(min_interval=0)
    c.http = httpx.Client(base_url=c.base_url, transport=httpx.MockTransport(handler))
    c.http.cookies.set("kinky.sess", "test", domain="www.kink.com")
    return c


def test_age_notice_cookie_is_sent():
    from http.cookiejar import CookieJar

    seen = []

    def handler(req):
        seen.append(req.headers.get("cookie", ""))
        return httpx.Response(200, text=LISTING)

    c = KinkClient(min_interval=0)
    c.http = httpx.Client(
        base_url=c.base_url, transport=httpx.MockTransport(handler), cookies=c.http.cookies
    )
    c.use_cookies(CookieJar())
    c.http.cookies.set("kinky.sess", "test", domain="www.kink.com")
    c.search(SearchQuery(channel="Sex and Submission"))
    assert "age_gate_accepted=1" in seen[0]


def test_search_builds_listing_url():
    seen = []

    def handler(req):
        seen.append(req.url)
        return httpx.Response(200, text=LISTING)

    c = _client(handler)
    c.search(SearchQuery(text="anal", channel="Sex and Submission", page=2))
    url = seen[0]
    assert url.path == "/shoots"
    assert url.params["channelIds"] == "sexandsubmission"
    assert url.params["q"] == "anal"
    assert url.params["page"] == "2"
    assert url.params["sort"] == "published"
    assert "tagIds" not in url.params


def test_search_sends_one_tagids_field_per_tag():
    seen = []

    def handler(req):
        seen.append(req.url)
        return httpx.Response(200, text=LISTING)

    c = _client(handler)
    c.search(SearchQuery(channel="sexandsubmission", tags=("anal", "rope-bondage")))
    url = seen[0]
    assert url.params.get_list("tagIds") == ["anal", "rope-bondage"]
    assert url.params["channelIds"] == "sexandsubmission"
    assert "q" not in url.params


def test_parse_channel_and_tag_lists():
    channels = parse_channels((FIX / "channels.html").read_text())
    tags = parse_tags((FIX / "tags.html").read_text())
    assert len(channels) == 31 and len(tags) == 214
    by_label = {c.label: c.value for c in channels}
    # The value is what listings take as channelIds.
    assert by_label["Sex And Submission"] == "sexandsubmission"
    assert by_label["Edged and Bound"] == channel_slug("Edged and Bound")
    t = {c.label: c.value for c in tags}
    assert t["Gangbang"] == "gangbang" and t["69 Position"] == "69"
    assert [c.label for c in tags] == sorted((c.label for c in tags), key=str.lower)


def test_lists_are_fetched_from_index_pages():
    pages = {"/channels": "channels.html", "/tag": "tags.html"}
    seen = []

    def handler(req):
        seen.append(req.url.path)
        return httpx.Response(200, text=(FIX / pages[req.url.path]).read_text())

    c = _client(handler)
    assert len(c.channels()) == 31 and len(c.tags()) == 214
    assert seen == ["/channels", "/tag"]


def test_search_by_model_url_uses_model_page():
    seen = []
    c = _client(lambda req: seen.append(req.url) or httpx.Response(200, text=LISTING))
    c.search(SearchQuery(performer="https://www.kink.com/model/38571/Penny-Pax"))
    assert seen[0].path == "/model/38571/Penny-Pax"


def test_date_filter_applies_client_side():
    c = _client(lambda req: httpx.Response(200, text=LISTING))
    page = c.search(SearchQuery(date_from=date(2026, 11, 20)))
    assert page.videos and all(v.released >= date(2026, 11, 20) for v in page.videos)


def test_requires_session():
    c = KinkClient(min_interval=0)
    with pytest.raises(AuthError):
        c.search(SearchQuery())
    with pytest.raises(AuthError):
        c.download_options(Video("1", "t", ""))


def test_empty_page_explains_and_saves_sanitized_copy(tmp_path, monkeypatch):
    import lowerfloor.sites.kink as kink

    monkeypatch.setattr(kink, "save_debug_page", lambda text: (tmp_path / "p.html", text)[0])
    page_html = '<html><title>Age check</title><meta name="csrf-token" content="abc"></html>'
    c = _client(lambda req: httpx.Response(200, text=page_html))
    page = c.search(SearchQuery(channel="Sex and Submission"))
    assert page.videos == []
    assert "Age check" in page.note
    assert "kinky.sess" in page.note
    assert "HTTP status: 200" in page.note


def test_sanitize_html_removes_secrets():
    from lowerfloor.sites.kink import sanitize_html

    raw = (
        '<meta name="csrf-token" content="SECRET1"> "_csrf":"SECRET2" memberId: 100439165 '
        '<script data-member-id="100439166"> '
        "x.mp4?nva=1&token=abc123 a@b.com img.png?w=4&s=0123456789abcdef0123"
    )
    raw += ' <p class="dropdown-header h6">SomeUser</p>'
    out = sanitize_html(raw)
    assert "SomeUser" not in out
    secrets = ("SECRET1", "SECRET2", "100439165", "100439166", "abc123", "a@b.com")
    for secret in (*secrets, "0123456789abcdef0123"):
        assert secret not in out


def test_listing_without_page_links_keeps_going_until_empty():
    from lowerfloor.sites.kink import parse_listing

    cards_only = LISTING.split('<div role="navigation"')[0]
    page = parse_listing(cards_only, 3)
    assert page.total_pages is None and page.has_more
    assert not parse_listing("<html></html>", 4).has_more


def test_later_empty_page_is_end_not_error():
    c = _client(lambda req: httpx.Response(200, text="<html><title>x</title></html>"))
    page = c.search(SearchQuery(page=2))
    assert page.videos == [] and page.note == "" and not page.has_more


def test_date_range_stops_once_past_start_date():
    c = _client(lambda req: httpx.Response(200, text=LISTING))
    dates = sorted(v.released for v in parse_listing(LISTING).videos)
    # Start date inside this page: some shoots are older, so no later page can match.
    page = c.search(SearchQuery(date_from=dates[-1], page=2))
    assert not page.has_more
    # Start date older than everything on the page: keep going.
    from datetime import timedelta

    page = c.search(SearchQuery(date_from=dates[0] - timedelta(days=1), page=2))
    assert page.has_more


def test_channel_and_tag_lists_accept_tailwind_favorite_buttons():
    from lowerfloor.sites.kink import parse_channels, parse_tags

    html = (
        '<div><button type="button" data-id="sexandsubmission" data-type="channel"'
        ' data-title="Sex And Submission"></button></div>'
        '<div><button type="button" data-id="rope-bondage" data-type="tag"'
        ' data-title="Rope Bondage"></button></div>'
    )
    assert [(c.label, c.value) for c in parse_channels(html)] == [
        ("Sex And Submission", "sexandsubmission")
    ]
    assert [(c.label, c.value) for c in parse_tags(html)] == [("Rope Bondage", "rope-bondage")]
