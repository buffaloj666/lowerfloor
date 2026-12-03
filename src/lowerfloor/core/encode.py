"""Optional post-download compression: re-encode video with x265 via ffmpeg.

The output keeps the source's resolution, frame rate and audio (copied as is)
and targets a fraction of the source's video bitrate (default 66%).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

DEFAULT_RATIO = 0.66


class EncodeError(Exception):
    pass


@dataclass(frozen=True)
class Tools:
    ffmpeg: str
    ffprobe: str


def _env() -> dict[str, str]:
    """Environment for running the system's ffmpeg.

    A PyInstaller/AppImage build points LD_LIBRARY_PATH at its bundled
    libraries; ffmpeg must use the system's own, so restore the original.
    """
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if orig is not None:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def find_tools() -> Tools | None:
    """ffmpeg + ffprobe with the libx265 encoder, or None if unavailable."""
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not (ffmpeg and ffprobe):
        return None
    try:
        out = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=20, env=_env(),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return Tools(ffmpeg, ffprobe) if "libx265" in out else None


MISSING_TOOLS_HELP = (
    "Compression needs ffmpeg with the x265 encoder.\n\n"
    "On Fedora, enable RPM Fusion and install the full ffmpeg:\n"
    "  sudo dnf install https://mirrors.rpmfusion.org/free/fedora/"
    "rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm\n"
    "  sudo dnf swap ffmpeg-free ffmpeg --allowerasing\n\n"
    "Then restart LowerFloor."
)


@dataclass(frozen=True)
class MediaInfo:
    duration: float  # seconds
    video_bitrate: int  # bits per second


def probe(tools: Tools, path: Path) -> MediaInfo:
    out = subprocess.run(
        [
            tools.ffprobe, "-v", "error", "-of", "json",
            "-show_entries", "format=duration,bit_rate:stream=codec_type,bit_rate,duration",
            str(path),
        ],
        capture_output=True, text=True, timeout=60, env=_env(),
    )
    if out.returncode != 0:
        raise EncodeError(f"ffprobe failed: {out.stderr.strip()[:300]}")
    data = json.loads(out.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise EncodeError("No video stream found")
    duration = float(video.get("duration") or fmt.get("duration") or 0)
    vbr = int(video.get("bit_rate") or 0)
    if not vbr:
        # Container total minus audio, else size / duration.
        total = int(fmt.get("bit_rate") or 0)
        if not total and duration:
            total = int(path.stat().st_size * 8 / duration)
        audio = sum(int(s.get("bit_rate") or 0) for s in streams if s.get("codec_type") == "audio")
        vbr = max(total - audio, 0)
    if not vbr or not duration:
        raise EncodeError("Couldn't work out the video's bitrate or length")
    return MediaInfo(duration, vbr)


def encode(
    tools: Tools,
    src: Path,
    ratio: float = DEFAULT_RATIO,
    on_progress: Callable[[float], None] | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """Re-encode `src` in place (via a temp file). Returns the final path."""
    info = probe(tools, src)
    bitrate = max(int(info.video_bitrate * ratio), 100_000)
    tmp = src.with_name(src.stem + ".encoding" + src.suffix)
    cmd = [
        tools.ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
        "-i", str(src),
        "-map", "0:v:0", "-map", "0:a?",
        "-c:v", "libx265", "-b:v", str(bitrate), "-preset", "medium",
        "-x265-params", "log-level=error",
        "-tag:v", "hvc1",  # plays in Apple players too
        "-c:a", "copy",
        "-map_metadata", "0", "-movflags", "+faststart",
        "-progress", "pipe:1", "-nostats",
        str(tmp),
    ]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_env(),
        # Run below normal priority so the desktop stays responsive.
        preexec_fn=(lambda: os.nice(10)) if hasattr(os, "nice") else None,
    )
    stderr_lines: list[str] = []
    err_reader = threading.Thread(
        target=lambda: stderr_lines.extend(proc.stderr), daemon=True  # type: ignore[arg-type]
    )
    err_reader.start()
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            if cancel is not None and cancel.is_set():
                proc.terminate()
                break
            key, _, value = line.strip().partition("=")
            if key in ("out_time_us", "out_time_ms") and value.isdigit() and on_progress:
                on_progress(min(int(value) / 1_000_000 / info.duration, 1.0))
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    err_reader.join(timeout=2)
    if cancel is not None and cancel.is_set():
        tmp.unlink(missing_ok=True)
        raise EncodeError("Cancelled")
    if proc.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise EncodeError("ffmpeg failed: " + "".join(stderr_lines).strip()[-500:])
    tmp.replace(src)
    if on_progress:
        on_progress(1.0)
    return src


def make_post_process(tools: Tools, ratio: float = DEFAULT_RATIO):
    """Adapter for DownloadManager.post_process."""

    def step(job, report, cancel) -> None:
        encode(tools, job.target, ratio, report, cancel)

    return step
