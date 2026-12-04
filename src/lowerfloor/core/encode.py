"""Optional post-download compression: re-encode video with x265 via ffmpeg.

The output keeps the source's resolution, frame rate and audio (copied as is)
and is encoded with x265 in one of three modes: a percentage of the source's
video bitrate (default 60%), a fixed bitrate, or constant quality (CRF).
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

from .downloads import x265_name

DEFAULT_RATIO = 0.60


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


PRESETS = [
    "ultrafast", "superfast", "veryfast", "faster", "fast",
    "medium", "slow", "slower", "veryslow", "placebo",
]


class Mode:
    VBR_RATIO = "vbr_ratio"  # a percentage of the source's video bitrate
    VBR = "vbr"  # a fixed target bitrate
    CRF = "crf"  # constant quality


MODE_LABELS = {
    Mode.VBR_RATIO: "Variable Bit Rate (Ratio)",
    Mode.VBR: "Variable Bit Rate",
    Mode.CRF: "CRF",
}


@dataclass(frozen=True)
class EncodeSettings:
    preset: str = "medium"
    mode: str = Mode.VBR_RATIO
    ratio: float = DEFAULT_RATIO  # VBR (Ratio): fraction of the source bitrate
    bitrate_kbps: int = 5000  # VBR: target video bitrate
    crf: float = 28.0  # CRF: x265's own default; lower = better quality, bigger file
    two_pass: bool = False  # VBR modes only
    # Two-pass only: run pass 1 with x265's fast first-pass settings
    # (--no-slow-firstpass). Much quicker; pass 2 still uses the chosen preset.
    turbo_first_pass: bool = False

    @property
    def passes(self) -> int:
        return 2 if self.two_pass and self.mode != Mode.CRF else 1

    def target_bitrate(self, info: MediaInfo) -> int | None:
        if self.mode == Mode.CRF:
            return None
        if self.mode == Mode.VBR:
            bps = self.bitrate_kbps * 1000
        else:
            bps = int(info.video_bitrate * self.ratio)
        return max(bps, 100_000)


# on_progress(fraction_of_current_pass, pass_number, total_passes, fps or None)
Progress = Callable[[float, int, int, float | None], None]


def build_commands(
    tools: Tools, src: Path, tmp: Path, info: MediaInfo, s: EncodeSettings, stats: Path
) -> list[list[str]]:
    """The ffmpeg command line(s) for these settings: one per pass."""
    if s.preset not in PRESETS:
        raise EncodeError(f"Unknown preset: {s.preset}")
    head = [
        tools.ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
        "-i", str(src.resolve()),
    ]
    rate = (
        ["-crf", f"{s.crf:g}"] if s.mode == Mode.CRF
        else ["-b:v", str(s.target_bitrate(info))]
    )
    video = ["-c:v", "libx265", *rate, "-preset", s.preset]
    tail = ["-progress", "pipe:1", "-nostats"]
    output = [
        "-map", "0:v:0", "-map", "0:a?",
        "-tag:v", "hvc1",  # plays in Apple players too
        "-c:a", "copy",
        "-map_metadata", "0", "-movflags", "+faststart",
    ]
    if s.passes == 1:
        params = ["-x265-params", "log-level=error"]
        return [[*head, *video, *params, *output, *tail, str(tmp.resolve())]]
    # A bare file name: ffmpeg runs inside the work folder, so no drive-letter
    # colon (Windows) can confuse x265's "key=value:key=value" option parsing.
    stats_arg = f"stats={stats.name}"
    turbo = ":slow-firstpass=0" if s.turbo_first_pass else ""
    first = [
        *head, "-map", "0:v:0", *video,
        "-x265-params", f"pass=1:{stats_arg}{turbo}:log-level=error",
        "-an", "-f", "null", *tail, os.devnull,
    ]
    second = [
        *head, *video, "-x265-params", f"pass=2:{stats_arg}:log-level=error",
        *output, *tail, str(tmp.resolve()),
    ]
    return [first, second]


def _suspend(proc: subprocess.Popen, suspend: bool) -> None:
    """Pause or continue a running process (for the queue's Pause button)."""
    if os.name == "nt":
        import ctypes

        ntdll = ctypes.WinDLL("ntdll")
        fn = ntdll.NtSuspendProcess if suspend else ntdll.NtResumeProcess
        fn(ctypes.c_void_p(int(proc._handle)))  # type: ignore[attr-defined]
    else:
        import signal

        os.kill(proc.pid, signal.SIGSTOP if suspend else signal.SIGCONT)


def _run_pass(cmd, duration, report, cancel, cwd, gate=None) -> None:
    """Run one ffmpeg pass. `gate`, if given, is cleared while paused."""
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_env(), cwd=cwd,
        # Run below normal priority so the desktop stays responsive.
        preexec_fn=(lambda: os.nice(10)) if hasattr(os, "nice") else None,
    )
    stderr_lines: list[str] = []
    err_reader = threading.Thread(
        target=lambda: stderr_lines.extend(proc.stderr), daemon=True  # type: ignore[arg-type]
    )
    err_reader.start()
    done = threading.Event()

    def watch() -> None:
        # Pause/resume and cancel, even while ffmpeg is suspended and silent.
        suspended = False
        while not done.wait(0.2) and proc.poll() is None:
            if cancel is not None and cancel.is_set():
                if suspended:
                    _suspend(proc, False)
                proc.terminate()
                return
            want = gate is not None and not gate.is_set()
            if want != suspended:
                try:
                    _suspend(proc, want)
                    suspended = want
                except OSError:
                    return
        if suspended and proc.poll() is None:
            _suspend(proc, False)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    fps: float | None = None
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            if cancel is not None and cancel.is_set():
                proc.terminate()
                break
            key, _, value = line.strip().partition("=")
            if key == "fps":  # ffmpeg's average for this pass so far; "N/A" at first
                try:
                    fps = float(value) or None
                except ValueError:
                    fps = None
            elif key in ("out_time_us", "out_time_ms") and value.isdigit():
                report(min(int(value) / 1_000_000 / duration, 1.0), fps)
        proc.wait()
    finally:
        done.set()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        watcher.join(timeout=2)
    err_reader.join(timeout=2)
    if cancel is not None and cancel.is_set():
        raise EncodeError("Cancelled")
    if proc.returncode != 0:
        raise EncodeError("ffmpeg failed: " + "".join(stderr_lines).strip()[-500:])


def encode(
    tools: Tools,
    src: Path,
    settings: EncodeSettings | None = None,
    on_progress: Progress | None = None,
    cancel: threading.Event | None = None,
    gate: threading.Event | None = None,
) -> Path:
    """Re-encode `src`, replacing it with `<stem>.x265<ext>`. Returns that path.

    `gate`, if given, is cleared while the queue is paused: ffmpeg is suspended
    until it is set again.
    """
    import tempfile

    s = settings or EncodeSettings()
    info = probe(tools, src)
    tmp = src.with_name(src.stem + ".encoding" + src.suffix)
    with tempfile.TemporaryDirectory(prefix="lowerfloor-x265-") as workdir:
        commands = build_commands(tools, src, tmp, info, s, Path(workdir) / "x265.log")
        total = len(commands)
        try:
            for number, cmd in enumerate(commands, start=1):
                def report(fraction, fps=None, number=number):
                    if on_progress:
                        on_progress(fraction, number, total, fps)

                _run_pass(cmd, info.duration, report, cancel, workdir, gate)
                report(1.0)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    if not tmp.exists():
        raise EncodeError("ffmpeg didn't produce an output file")
    final = x265_name(src)
    tmp.replace(final)
    if final != src:
        src.unlink(missing_ok=True)
    return final



def make_post_process(tools: Tools, settings: Callable[[], EncodeSettings]):
    """Adapter for DownloadManager.post_process.

    `settings` is called when each file starts compressing, so changes in the
    app apply to files that haven't started yet. The compressed file replaces
    the download as `<name>.x265<ext>`, and the job's target follows it.
    """

    def step(job, report, cancel) -> None:
        job.target = encode(
            tools, job.target, settings(), report, cancel, getattr(job, "run_gate", None)
        )

    return step
