import json
import os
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
    dm = DownloadManager(
        client, max_concurrent=2, post_process=fake_compress, autostart=True
    )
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
    dm = DownloadManager(
        httpx.Client(transport=ok), max_concurrent=1, post_process=boom, autostart=True
    )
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


def _clip(path, seconds=4, kbps=1500):
    subprocess.run(
        [TOOLS.ffmpeg, "-v", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-c:v", "libx264", "-b:v", f"{kbps}k", "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )


def _check_kept(before, after):
    assert after["video"]["codec_name"] == "hevc"
    for key in ("width", "height", "r_frame_rate"):
        assert after["video"][key] == before["video"][key]
    assert after["audio"]["codec_name"] == before["audio"]["codec_name"]  # copied


@needs_ffmpeg
def test_ratio_mode_keeps_size_and_fps_at_chosen_share_of_bitrate(tmp_path):
    src = tmp_path / "clip.mp4"
    _clip(src)
    before = _ffprobe(src)
    seen = []
    settings = encode.EncodeSettings(mode=encode.Mode.VBR_RATIO, ratio=0.6, preset="veryfast")
    out = encode.encode(TOOLS, src, settings, on_progress=lambda *a: seen.append(a))
    assert out == tmp_path / "clip.x265.mp4" and not src.exists()
    after = _ffprobe(out)
    _check_kept(before, after)
    ratio = int(after["video"]["bit_rate"]) / int(before["video"]["bit_rate"])
    assert 0.35 < ratio < 0.8, ratio
    assert seen[-1][:3] == (1.0, 1, 1)
    assert not list(tmp_path.glob("*.encoding.*"))


@needs_ffmpeg
def test_fixed_bitrate_two_pass_reports_both_passes(tmp_path):
    src = tmp_path / "clip.mp4"
    _clip(src, kbps=2000)
    before = _ffprobe(src)
    seen = []
    settings = encode.EncodeSettings(
        mode=encode.Mode.VBR, bitrate_kbps=500, two_pass=True, preset="veryfast",
        turbo_first_pass=True,
    )
    out = encode.encode(TOOLS, src, settings, on_progress=lambda *a: seen.append(a))
    assert out == tmp_path / "clip.x265.mp4" and not src.exists()
    after = _ffprobe(out)
    _check_kept(before, after)
    assert 300_000 < int(after["video"]["bit_rate"]) < 750_000
    seen = [a[:3] for a in seen]
    assert {(p, n) for _, p, n in seen} == {(1, 2), (2, 2)}
    assert (1.0, 1, 2) in seen and seen[-1] == (1.0, 2, 2)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["clip.x265.mp4"]


@needs_ffmpeg
def test_crf_mode(tmp_path):
    src = tmp_path / "clip.mp4"
    _clip(src)
    before = _ffprobe(src)
    settings = encode.EncodeSettings(mode=encode.Mode.CRF, crf=30, two_pass=True)
    assert settings.passes == 1  # two-pass doesn't apply to CRF
    out = encode.encode(TOOLS, src, settings)
    _check_kept(before, _ffprobe(out))


def test_commands_follow_settings(tmp_path):
    tools = encode.Tools("ffmpeg", "ffprobe")
    info = encode.MediaInfo(duration=10, video_bitrate=8_000_000)
    src, tmp, stats = tmp_path / "a.mp4", tmp_path / "a.encoding.mp4", tmp_path / "x265.log"

    def cmds(**kw):
        return encode.build_commands(tools, src, tmp, info, encode.EncodeSettings(**kw), stats)

    (one,) = cmds()
    assert one[one.index("-b:v") + 1] == "4800000"  # 60% of 8 Mb/s by default
    assert one[one.index("-preset") + 1] == "medium"
    (one,) = cmds(mode=encode.Mode.VBR, bitrate_kbps=3000, preset="slow")
    assert one[one.index("-b:v") + 1] == "3000000"
    assert one[one.index("-preset") + 1] == "slow"
    (one,) = cmds(mode=encode.Mode.CRF, crf=22.5)
    assert one[one.index("-crf") + 1] == "22.5" and "-b:v" not in one
    first, second = cmds(two_pass=True)
    assert "pass=1:stats=x265.log" in first[first.index("-x265-params") + 1]
    assert "-an" in first and first[-1] == os.devnull
    assert "pass=2:stats=x265.log" in second[second.index("-x265-params") + 1]
    assert "slow-firstpass" not in first[first.index("-x265-params") + 1]
    first, second = cmds(two_pass=True, turbo_first_pass=True)
    assert "slow-firstpass=0" in first[first.index("-x265-params") + 1]
    assert "slow-firstpass" not in second[second.index("-x265-params") + 1]
    with pytest.raises(encode.EncodeError):
        cmds(preset="warp-speed")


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


def test_run_pass_reads_fps_from_ffmpeg_progress(tmp_path):
    import sys

    lines = ["fps=0.00", "out_time_us=N/A", "fps=0.00", "out_time_us=1000000",
             "fps=48.25", "out_time_us=5000000", "progress=end"]
    script = "import sys; sys.stdout.write(%r)" % ("\n".join(lines) + "\n")
    seen = []
    encode._run_pass(
        [sys.executable, "-c", script], 10.0, lambda f, fps: seen.append((f, fps)), None, tmp_path
    )
    assert seen == [(0.1, None), (0.5, 48.25)]


@needs_ffmpeg
def test_pause_suspends_ffmpeg_and_resume_finishes(tmp_path):
    src = tmp_path / "clip.mp4"
    subprocess.run(
        [TOOLS.ffmpeg, "-v", "error", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=1280x720:rate=25:duration=12", "-c:v", "libx264", str(src)],
        check=True,
    )
    gate = threading.Event()
    gate.set()
    seen = []
    settings = encode.EncodeSettings(preset="medium")
    out = []
    t = threading.Thread(
        target=lambda: out.append(
            encode.encode(TOOLS, src, settings, lambda f, *a: seen.append(f), gate=gate)
        )
    )
    t.start()
    deadline = time.monotonic() + 20
    while not seen and time.monotonic() < deadline:
        time.sleep(0.05)
    gate.clear()  # Pause
    time.sleep(1.0)
    held = len(seen)
    time.sleep(1.5)
    assert len(seen) == held and t.is_alive()  # no progress while suspended
    gate.set()  # Resume
    t.join(60)
    assert out == [tmp_path / "clip.x265.mp4"] and seen[-1] == 1.0


@needs_ffmpeg
def test_cancel_while_paused_stops_ffmpeg(tmp_path):
    src = tmp_path / "clip.mp4"
    subprocess.run(
        [TOOLS.ffmpeg, "-v", "error", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=1280x720:rate=25:duration=12", "-c:v", "libx264", str(src)],
        check=True,
    )
    gate, cancel = threading.Event(), threading.Event()
    gate.set()
    seen, errors = [], []

    def run():
        try:
            encode.encode(TOOLS, src, None, lambda f, *a: seen.append(f), cancel, gate)
        except encode.EncodeError as e:
            errors.append(str(e))

    t = threading.Thread(target=run)
    t.start()
    deadline = time.monotonic() + 20
    while not seen and time.monotonic() < deadline:
        time.sleep(0.05)
    gate.clear()
    time.sleep(0.5)
    cancel.set()  # Stop while paused
    t.join(10)
    assert not t.is_alive() and errors == ["Cancelled"]
    assert src.exists() and not list(tmp_path.glob("*.encoding.*"))
