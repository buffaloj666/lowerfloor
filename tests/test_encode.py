import json
import subprocess
import threading
import time

import httpx
import pytest

from lowerfloor.core import encode
from lowerfloor.core.downloads import DownloadManager, State
from lowerfloor.core.models import DownloadOption, Video

TOOLS = encode.find_tools()
needs_ffmpeg = pytest.mark.skipif(TOOLS is None, reason="ffmpeg with libx265 not installed")


def _opt(i):
    return DownloadOption(Video(str(i), f"Video {i}", "", channel="Chan"), f"https://x.invalid/{i}")


def test_queue_holds_slot_until_compressed_and_compresses_one_at_a_time(tmp_path):
    lock = threading.Lock()
    events = []  # (time, kind, job id)

    def log(kind, jid):
        with lock:
            events.append((time.monotonic(), kind, jid))

    def handler(request):
        log("dl_start", request.url.path.strip("/"))
        time.sleep(0.03)
        return httpx.Response(200, content=b"x")

    def fake_compress(job, report, cancel):
        log("enc_start", job.option.video.id)
        for i in range(3):
            time.sleep(0.03)
            report((i + 1) / 3)
        log("enc_end", job.option.video.id)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    dm = DownloadManager(client, max_concurrent=2, post_process=fake_compress)
    jobs = [dm.enqueue(_opt(i), tmp_path) for i in range(6)]
    assert dm.wait_idle(10)
    assert all(j.state is State.DONE and j.encode_progress == 1.0 for j in jobs)

    # Never more than one compression at a time.
    running = peak = 0
    for _, kind, _ in sorted(events):
        running += {"enc_start": 1, "enc_end": -1}.get(kind, 0)
        peak = max(peak, running)
    assert peak == 1

    # Never more than 2 files "in flight" (downloading, waiting or compressing).
    in_flight = peak = 0
    for _, kind, _ in sorted(events):
        in_flight += {"dl_start": 1, "enc_end": -1}.get(kind, 0)
        peak = max(peak, in_flight)
    assert peak == 2

    # Download 3 starts only after compression of an earlier file finished.
    t = {(k, j): ts for ts, k, j in events}
    first_enc_end = min(ts for ts, k, _ in events if k == "enc_end")
    assert t[("dl_start", "2")] >= first_enc_end


def test_compress_failure_marks_job_failed_and_queue_continues(tmp_path):
    def boom(job, report, cancel):
        raise encode.EncodeError("ffmpeg failed: test")

    ok = httpx.MockTransport(lambda r: httpx.Response(200, content=b"x"))
    dm = DownloadManager(httpx.Client(transport=ok), max_concurrent=1, post_process=boom)
    jobs = [dm.enqueue(_opt(i), tmp_path) for i in range(2)]
    assert dm.wait_idle(5)
    assert [j.state for j in jobs] == [State.FAILED, State.FAILED]
    assert "test" in jobs[0].error


def _ffprobe(path):
    out = subprocess.run(
        [TOOLS.ffprobe, "-v", "error", "-of", "json", "-show_entries",
         "stream=codec_type,codec_name,width,height,r_frame_rate,bit_rate", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    return {s["codec_type"]: s for s in json.loads(out)["streams"]}


@needs_ffmpeg
def test_real_encode_keeps_size_and_fps_at_two_thirds_bitrate(tmp_path):
    src = tmp_path / "clip.mp4"
    subprocess.run(
        [TOOLS.ffmpeg, "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=4",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
         "-c:v", "libx264", "-b:v", "1500k", "-c:a", "aac", "-shortest", str(src)],
        check=True,
    )
    before = _ffprobe(src)
    seen = []
    encode.encode(TOOLS, src, on_progress=seen.append)
    after = _ffprobe(src)

    assert after["video"]["codec_name"] == "hevc"
    for key in ("width", "height", "r_frame_rate"):
        assert after["video"][key] == before["video"][key]
    assert after["audio"]["codec_name"] == before["audio"]["codec_name"]  # copied
    ratio = int(after["video"]["bit_rate"]) / int(before["video"]["bit_rate"])
    assert 0.4 < ratio < 0.85, ratio
    assert seen and seen[-1] == 1.0
    assert not list(tmp_path.glob("*.encoding.*"))


@needs_ffmpeg
def test_cancel_stops_encode_and_keeps_original(tmp_path):
    src = tmp_path / "clip.mp4"
    subprocess.run(
        [TOOLS.ffmpeg, "-v", "error", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=640x480:rate=25:duration=20", "-c:v", "libx264", str(src)],
        check=True,
    )
    size = src.stat().st_size
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(encode.EncodeError, match="Cancelled"):
        encode.encode(TOOLS, src, cancel=cancel)
    assert src.stat().st_size == size
    assert not list(tmp_path.glob("*.encoding.*"))
