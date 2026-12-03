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
