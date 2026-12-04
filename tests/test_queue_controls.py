"""Queue controls: manual start, pause/resume, stop, clear, and saving the queue."""

import threading
import time

import httpx

from lowerfloor.core import queue_store
from lowerfloor.core.downloads import CHUNK, DownloadManager, State, x265_name
from lowerfloor.core.models import DownloadOption, Video

DATA = bytes(range(256)) * (CHUNK // 256) * 12  # 12 chunks


def _opt(i):
    return DownloadOption(Video(str(i), f"Video {i}", "", channel="Chan"), f"https://x.invalid/{i}")


class SlowServer:
    """Serves DATA slowly, honouring Range requests, and records each request."""

    def __init__(self, delay=0.04):
        self.delay = delay
        self.ranges: list[str | None] = []

    def __call__(self, request):
        rng = request.headers.get("Range")
        self.ranges.append(rng)
        start = int(rng.split("=")[1].rstrip("-")) if rng else 0
        body = DATA[start:]

        def chunks():
            for i in range(0, len(body), CHUNK):
                time.sleep(self.delay)
                yield body[i : i + CHUNK]

        headers = {"Content-Length": str(len(body))}
        return httpx.Response(206 if rng else 200, headers=headers, content=chunks())


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_added_items_wait_for_start(tmp_path):
    server = SlowServer(delay=0)
    dm = DownloadManager(httpx.Client(transport=httpx.MockTransport(server)))
    job = dm.enqueue(_opt(1), tmp_path)
    time.sleep(0.2)
    assert job.state is State.QUEUED and server.ranges == [] and not dm.running
    dm.start()
    assert dm.wait_idle(5) and job.state is State.DONE
    assert job.target.read_bytes() == DATA


def test_pause_and_resume_a_download(tmp_path):
    server = SlowServer()
    dm = DownloadManager(httpx.Client(transport=httpx.MockTransport(server)), autostart=True)
    job = dm.enqueue(_opt(1), tmp_path)
    assert _wait(lambda: job.received >= 3 * CHUNK)
    dm.pause()
    assert job.state is State.PAUSED and dm.paused
    time.sleep(0.3)
    held = job.received
    time.sleep(0.3)
    assert job.received == held < len(DATA)  # nothing more while paused
    dm.start()  # Process / Resume
    assert dm.wait_idle(5) and job.state is State.DONE
    assert job.target.read_bytes() == DATA
    assert server.ranges[0] is None and server.ranges[-1] == f"bytes={held}-"  # resumed


def test_stop_restarts_a_download_from_scratch(tmp_path):
    server = SlowServer()
    dm = DownloadManager(httpx.Client(transport=httpx.MockTransport(server)), autostart=True)
    job = dm.enqueue(_opt(1), tmp_path)
    assert _wait(lambda: job.received >= 3 * CHUNK)
    dm.stop()
    assert dm.wait_idle(5)
    part = job.target.with_name(job.target.name + ".part")
    assert job.state is State.QUEUED and job.received == 0 and not part.exists()
    assert not dm.running
    dm.start()
    assert dm.wait_idle(5) and job.state is State.DONE
    assert job.target.read_bytes() == DATA
    assert server.ranges == [None, None]  # started over, not resumed


class FakeEncoder:
    """A compression step that runs until told to finish, honouring pause/cancel."""

    def __init__(self):
        self.calls = 0
        self.finish = threading.Event()
        self.ticks = 0

    def __call__(self, job, report, cancel):
        self.calls += 1
        while not self.finish.is_set():
            if cancel.is_set():
                raise RuntimeError("Cancelled")
            if job.run_gate is None or job.run_gate.is_set():
                self.ticks += 1
                report(min(self.ticks / 100, 0.99))
            time.sleep(0.02)
        job.target = x265_name(job.target)
        job.target.write_bytes(b"compressed")


def test_pause_and_stop_during_compression(tmp_path):
    server = SlowServer(delay=0)
    enc = FakeEncoder()
    dm = DownloadManager(
        httpx.Client(transport=httpx.MockTransport(server)), post_process=enc, autostart=True
    )
    job = dm.enqueue(_opt(1), tmp_path)
    assert _wait(lambda: job.state is State.ENCODING and enc.ticks > 3)

    dm.pause()
    assert job.state is State.PAUSED
    time.sleep(0.1)
    ticks = enc.ticks
    time.sleep(0.3)
    assert enc.ticks == ticks  # the encoder was told to pause
    dm.start()
    assert _wait(lambda: job.state is State.ENCODING and enc.ticks > ticks)

    dm.stop()
    assert dm.wait_idle(5)
    assert job.state is State.QUEUED and job.downloaded and job.status == "Queued to compress"
    dm.start()
    assert _wait(lambda: enc.calls == 2)
    assert server.ranges == [None]  # not downloaded again
    enc.finish.set()
    assert dm.wait_idle(5) and job.state is State.DONE
    assert job.target.name.endswith(".x265.mp4")


def test_clear_completed_and_clear_all(tmp_path):
    server = SlowServer(delay=0)
    dm = DownloadManager(httpx.Client(transport=httpx.MockTransport(server)))
    a, b = dm.enqueue(_opt(1), tmp_path), dm.enqueue(_opt(2), tmp_path)
    dm.max_concurrent = 1
    dm.start()
    assert _wait(lambda: a.state is State.DONE)
    dm.stop()
    dm.wait_idle(5)
    c = dm.enqueue(_opt(3), tmp_path)
    removed = dm.clear_completed()
    assert a in removed and a not in dm.jobs() and c in dm.jobs()
    dm.clear()
    assert dm.jobs() == [] and not dm.running
    assert b.state in (State.QUEUED, State.DONE)


def test_existing_compressed_file_is_skipped(tmp_path):
    server = SlowServer(delay=0)
    dm = DownloadManager(httpx.Client(transport=httpx.MockTransport(server)), autostart=True)
    from lowerfloor.core.downloads import build_target

    target = build_target(tmp_path, _opt(1))
    target.parent.mkdir(parents=True)
    x265_name(target).write_bytes(b"done before")
    job = dm.enqueue(_opt(1), tmp_path)
    assert dm.wait_idle(5)
    assert job.state is State.SKIPPED and job.target == x265_name(target)
    assert server.ranges == []


def test_queue_is_saved_and_restored(tmp_path):
    dest = tmp_path / "dl"
    dm = DownloadManager(httpx.Client())
    done = dm.enqueue(_opt(1), dest)
    done.state, done.downloaded = State.DONE, True
    done.target = x265_name(done.target)
    downloading = dm.enqueue(_opt(2), dest)
    downloading.state, downloading.received = State.RUNNING, 123
    downloading.target.parent.mkdir(parents=True, exist_ok=True)
    part = downloading.target.with_name(downloading.target.name + ".part")
    part.write_bytes(b"partial")
    encoding = dm.enqueue(_opt(3), dest)
    encoding.state, encoding.downloaded = State.ENCODING, True
    encoding.target.write_bytes(b"downloaded")
    leftover = encoding.target.with_name(f"{encoding.target.stem}.encoding.mp4")
    leftover.write_bytes(b"half encoded")
    failed = dm.enqueue(_opt(4), dest)
    failed.state, failed.error = State.FAILED, "HTTP 500"

    path = tmp_path / "queue.json"
    queue_store.save(dm.jobs(), path)
    dm2 = DownloadManager(httpx.Client())
    assert queue_store.load(dm2, path) == 4
    j1, j2, j3, j4 = dm2.jobs()
    assert (j1.state, j1.target.name) == (State.DONE, done.target.name)
    assert j1.option.video.title == "Video 1" and j1.option.url == "https://x.invalid/1"
    assert (j2.state, j2.downloaded, j2.received) == (State.QUEUED, False, 0)
    assert not part.exists()  # restarts from scratch
    assert (j3.state, j3.downloaded, j3.status) == (State.QUEUED, True, "Queued to compress")
    assert not leftover.exists()
    assert (j4.state, j4.error) == (State.FAILED, "HTTP 500")
    assert not dm2.running  # nothing starts until Process / Resume


def test_unreadable_queue_file_is_ignored(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text("{not json")
    assert queue_store.load(DownloadManager(httpx.Client()), path) == 0


def test_remove_a_running_download(tmp_path):
    server = SlowServer()
    dm = DownloadManager(httpx.Client(transport=httpx.MockTransport(server)), autostart=True)
    dm.max_concurrent = 1
    a, b = dm.enqueue(_opt(1), tmp_path), dm.enqueue(_opt(2), tmp_path)
    assert _wait(lambda: a.received >= 2 * CHUNK)
    assert dm.remove(a.id) is a
    assert dm.wait_idle(10)
    assert dm.jobs() == [b] and b.state is State.DONE  # the next one took its slot
    assert not a.target.exists()
    assert not a.target.with_name(a.target.name + ".part").exists()


def test_remove_while_compressing_keeps_no_partial_output(tmp_path):
    enc = FakeEncoder()
    server = SlowServer(delay=0)
    dm = DownloadManager(
        httpx.Client(transport=httpx.MockTransport(server)), post_process=enc, autostart=True
    )
    job = dm.enqueue(_opt(1), tmp_path)
    assert _wait(lambda: job.state is State.ENCODING)
    dm.remove(job.id)
    assert dm.wait_idle(5) and dm.jobs() == []
    assert job.target.exists()  # the finished download stays on disk
