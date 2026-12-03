import threading
import time

import httpx

from lowerfloor.core.downloads import DownloadManager, State, build_target
from lowerfloor.core.models import DownloadOption, SearchQuery, Video
from lowerfloor.sites.demo import FILE_SIZE, DemoClient


def _opt(i, url="https://x.invalid/f", size=None):
    return DownloadOption(Video(str(i), f"Video {i}", "", channel="Chan"), url, size_bytes=size)


def test_respects_concurrency_limit(tmp_path):
    active = peak = 0
    lock = threading.Lock()

    def handler(request):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return httpx.Response(200, content=b"abc")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    dm = DownloadManager(client, max_concurrent=2)
    jobs = [dm.enqueue(_opt(i), tmp_path) for i in range(6)]
    assert dm.wait_idle(5)
    assert peak == 2
    assert all(j.state is State.DONE for j in jobs)
    assert (tmp_path / "Chan" / "undated - Video 0.mp4").read_bytes() == b"abc"


def test_resumes_partial_file(tmp_path):
    site = DemoClient()
    video = site.search(SearchQuery()).videos[0]
    opt = site.download_options(video)[0]
    dm = DownloadManager(site.http)
    target = build_target(tmp_path, opt)
    target.parent.mkdir(parents=True)
    part = target.with_name(target.name + ".part")
    part.write_bytes(b"\0" * 1000)
    job = dm.enqueue(opt, tmp_path)
    assert dm.wait_idle(5)
    assert job.state is State.DONE
    assert target.stat().st_size == FILE_SIZE


def test_skips_existing(tmp_path):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    dm = DownloadManager(client)
    opt = _opt(1, size=3)
    target = tmp_path / "Chan" / "undated - Video 1.mp4"
    target.parent.mkdir()
    target.write_bytes(b"abc")
    job = dm.enqueue(opt, tmp_path)
    assert dm.wait_idle(5)
    assert job.state is State.SKIPPED


def test_non_retryable_error_fails(tmp_path):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    dm = DownloadManager(client, retries=0)
    job = dm.enqueue(_opt(1), tmp_path)
    assert dm.wait_idle(5)
    assert job.state is State.FAILED


def _named(performers=(), quality="4K", title="You're Not the Boss of Me"):
    from datetime import date

    v = Video("1", title, "", channel="Sex And Submission", released=date(2026, 8, 28),
              performers=performers)
    return DownloadOption(v, "https://x.invalid/f", quality=quality)


def test_filename_has_performers_and_quality(tmp_path):
    opt = _named(("Iris Leon", "Codey Steele"))
    assert build_target(tmp_path, opt).relative_to(tmp_path).as_posix() == (
        "Sex And Submission/2026-08-28 - You're Not the Boss of Me"
        " - Iris Leon, Codey Steele (4K).mp4"
    )


def test_filename_caps_performers_at_four(tmp_path):
    opt = _named(("A", "B", "C", "D", "E"), quality="1080p")
    assert build_target(tmp_path, opt).name.endswith(" - A, B, C, D (1080p).mp4")


def test_filename_without_performers_or_quality(tmp_path):
    assert build_target(tmp_path, _named((), "")).name == (
        "2026-08-28 - You're Not the Boss of Me.mp4"
    )


def test_long_filename_is_shortened_keeping_the_end(tmp_path):
    name = build_target(tmp_path, _named(("Iris Leon",), title="x" * 300)).name
    assert len(name) <= 200 and name.endswith(" - Iris Leon (4K).mp4")
