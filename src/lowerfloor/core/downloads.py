"""Generic download queue with a live-adjustable concurrency limit.

Knows nothing about any particular site: it streams an authenticated URL to
disk using the httpx client (and therefore cookies) the site adapter provides.
"""

from __future__ import annotations

import enum
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path

import httpx

from .models import DownloadOption

CHUNK = 1024 * 256
# e.g. "Sex And Submission/2026-08-28 - Title - Iris Leon, Codey Steele (4K).mp4"
# {performers_part} and {quality_part} include their " - " / " (...)" wrapping and
# are empty when unknown; {performers} and {quality} are the bare values.
DEFAULT_TEMPLATE = "{channel}/{date} - {title}{performers_part}{quality_part}.{ext}"
MAX_PERFORMERS = 4
MAX_NAME = 200  # stay well under the common 255-byte filename limit
RETRY_STATUSES = (429, 500, 502, 503, 504)


class RateMeter:
    """Rate of change of a growing value over the last few seconds.

    Smooths out bursts (network chunks, slow scenes) without lagging behind
    real changes the way an all-time average does.
    """

    def __init__(self, window: float = 5.0, min_span: float = 0.75) -> None:
        self.window, self.min_span = window, min_span
        self._samples: deque[tuple[float, float]] = deque()

    def add(self, value: float, now: float | None = None) -> float | None:
        now = time.monotonic() if now is None else now
        self._samples.append((now, value))
        while len(self._samples) > 2 and now - self._samples[1][0] >= self.window:
            self._samples.popleft()
        t0, v0 = self._samples[0]
        span = now - t0
        if span < self.min_span:
            return None
        return (value - v0) / span


def eta(remaining: float, rate: float | None) -> float | None:
    """Seconds left at `rate`, or None if there's no estimate yet."""
    if not rate or rate <= 0:
        return None
    return max(remaining, 0.0) / rate


class State(enum.Enum):
    QUEUED = "Queued"
    RUNNING = "Downloading"
    WAITING_ENCODE = "Waiting to compress"
    ENCODING = "Compressing"
    DONE = "Done"
    SKIPPED = "Already exists"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


@dataclass
class Job:
    id: int
    option: DownloadOption
    target: Path
    state: State = State.QUEUED
    received: int = 0
    total: int | None = None
    error: str = ""
    encode_progress: float | None = None  # 0..1 of the current pass; None = not compressing
    encode_pass: int = 1  # current pass (two-pass encodes report 1 then 2)
    encode_passes: int = 1
    speed: float | None = None  # bytes/s while downloading
    encode_fps: float | None = None  # frames/s while compressing
    eta: float | None = None  # seconds left in the running download or compression
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def cancel(self) -> None:
        self._cancel.set()


Listener = Callable[[Job], None]
# Called after a successful download: (job, report, cancel_event), where
# report(fraction_of_pass, pass_number=1, total_passes=1).
PostProcess = Callable[[Job, Callable[..., None], threading.Event], None]

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(s: str) -> str:
    return _BAD.sub("_", s).strip(" .")[:150] or "untitled"


def build_target(dest: Path, opt: DownloadOption, template: str = DEFAULT_TEMPLATE) -> Path:
    v = opt.video
    performers = safe_name(", ".join(v.performers[:MAX_PERFORMERS])) if v.performers else ""
    quality = safe_name(opt.quality) if opt.quality else ""
    fields = {
        "channel": safe_name(v.channel or "Unknown"),
        "date": v.released.isoformat() if v.released else "undated",
        "title": safe_name(v.title),
        "id": safe_name(v.id),
        "performers": performers,
        "performers_part": f" - {performers}" if performers else "",
        "quality": quality or "default",
        "quality_part": f" ({quality})" if quality else "",
        "ext": opt.extension.lstrip("."),
    }
    rel = Path(template.format(**fields))
    name = rel.name
    if len(name) > MAX_NAME:
        # Shorten the title, keeping the date, performers and quality intact.
        over = len(name) - MAX_NAME
        fields["title"] = fields["title"][: max(10, len(fields["title"]) - over - 1)] + "…"
        rel = Path(template.format(**fields))
    return dest / rel


class DownloadManager:
    def __init__(
        self,
        client: httpx.Client,
        max_concurrent: int = 2,
        retries: int = 3,
        on_update: Listener | None = None,
        post_process: PostProcess | None = None,
    ) -> None:
        self.client = client
        self._max = max(1, max_concurrent)
        self.retries = retries
        self.on_update = on_update or (lambda job: None)
        self._queue: deque[Job] = deque()
        self._active: set[int] = set()
        self._jobs: dict[int, Job] = {}
        self._ids = count(1)
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        # Optional step after each download (e.g. compression). Only one runs at
        # a time, in the order downloads finished, and a job keeps its download
        # slot until its step is done, so the next download starts only then.
        self.post_process = post_process
        self._post_queue: deque[Job] = deque()
        self._post_cv = threading.Condition()

    # -- public API -------------------------------------------------------
    @property
    def max_concurrent(self) -> int:
        return self._max

    @max_concurrent.setter
    def max_concurrent(self, n: int) -> None:
        with self._lock:
            self._max = max(1, n)
        self._pump()

    def enqueue(self, opt: DownloadOption, dest: Path, template: str = DEFAULT_TEMPLATE) -> Job:
        job = Job(next(self._ids), opt, build_target(dest, opt, template))
        with self._lock:
            self._jobs[job.id] = job
            self._queue.append(job)
        self.on_update(job)
        self._pump()
        return job

    def cancel(self, job_id: int) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job and job.state is State.QUEUED:
                self._queue.remove(job)
                job.state = State.CANCELLED
            elif job:
                job.cancel()
        if job:
            self.on_update(job)

    def jobs(self) -> list[Job]:
        with self._lock:
            return list(self._jobs.values())

    def wait_idle(self, timeout: float | None = None) -> bool:
        with self._idle:
            return self._idle.wait_for(lambda: not self._queue and not self._active, timeout)

    # -- internals --------------------------------------------------------
    def _pump(self) -> None:
        with self._lock:
            while self._queue and len(self._active) < self._max:
                job = self._queue.popleft()
                self._active.add(job.id)
                threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def _run(self, job: Job) -> None:
        try:
            self._download(job)
            step = self.post_process
            if job.state is State.DONE and step is not None:
                self._post(job, step)
        except Exception as e:  # noqa: BLE001 - surface any failure to the UI
            job.state, job.error = State.FAILED, str(e)
        finally:
            self.on_update(job)
            with self._lock:
                self._active.discard(job.id)
                self._idle.notify_all()
            self._pump()

    def _post(self, job: Job, step: PostProcess) -> None:
        job.state, job.encode_progress = State.WAITING_ENCODE, 0.0
        self.on_update(job)
        with self._post_cv:
            self._post_queue.append(job)
            while self._post_queue[0] is not job:
                if job._cancel.is_set():
                    self._post_queue.remove(job)
                    self._post_cv.notify_all()
                    job.state = State.CANCELLED
                    return
                self._post_cv.wait(timeout=0.5)
        try:
            job.state = State.ENCODING
            self.on_update(job)
            last = [0.0]
            meter = [RateMeter()]

            def report(
                fraction: float, pass_no: int = 1, passes: int = 1, fps: float | None = None
            ) -> None:
                new_pass = pass_no != job.encode_pass
                if new_pass:
                    meter[0] = RateMeter()
                job.encode_progress, job.encode_pass, job.encode_passes = fraction, pass_no, passes
                job.encode_fps = fps
                rate = meter[0].add(fraction)  # share of this pass per second
                left = eta(1.0 - fraction, rate)
                if left is not None and pass_no < passes:
                    # Later passes: assume each takes about as long as this one.
                    left += (passes - pass_no) / rate
                job.eta = left
                now = time.monotonic()
                if new_pass or now - last[0] > 0.5:
                    last[0] = now
                    self.on_update(job)

            step(job, report, job._cancel)
            job.state, job.encode_progress = State.DONE, 1.0
        finally:
            job.encode_fps = job.eta = None
            with self._post_cv:
                self._post_queue.popleft()
                self._post_cv.notify_all()

    def _download(self, job: Job) -> None:
        opt = job.option
        target = job.target
        if target.exists() and (opt.size_bytes is None or target.stat().st_size == opt.size_bytes):
            job.state = State.SKIPPED
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        job.state = State.RUNNING
        self.on_update(job)

        for attempt in range(self.retries + 1):
            try:
                self._stream(job, part)
                break
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                status = getattr(getattr(e, "response", None), "status_code", 0)
                retryable = isinstance(e, httpx.TransportError) or status in RETRY_STATUSES
                if attempt >= self.retries or not retryable or job._cancel.is_set():
                    raise
                time.sleep(2**attempt)
        if job._cancel.is_set():
            job.state = State.CANCELLED
            return
        part.replace(target)
        job.state = State.DONE
        job.speed = job.eta = None

    def _stream(self, job: Job, part: Path) -> None:
        headers = dict(job.option.extra_headers)
        have = part.stat().st_size if part.exists() else 0
        if have:
            headers["Range"] = f"bytes={have}-"
        with self.client.stream("GET", job.option.url, headers=headers) as r:
            if r.status_code == 416:  # already complete
                job.received = job.total = have
                return
            r.raise_for_status()
            resumed = r.status_code == 206
            if not resumed:
                have = 0
            length = r.headers.get("Content-Length")
            job.total = (int(length) + have) if length else job.option.size_bytes
            job.received = have
            last = 0.0
            meter = RateMeter()
            meter.add(have)
            try:
                with open(part, "ab" if resumed else "wb") as f:
                    for chunk in r.iter_bytes(CHUNK):
                        if job._cancel.is_set():
                            return
                        f.write(chunk)
                        job.received += len(chunk)
                        now = time.monotonic()
                        if now - last > 0.25:
                            last = now
                            job.speed = meter.add(job.received, now)
                            if job.total:
                                job.eta = eta(job.total - job.received, job.speed)
                            self.on_update(job)
            finally:
                job.speed = job.eta = None


QUALITY_PREFS = ["Best available", "4K", "1080p", "720p", "480p"]


def pick_option(
    options: list[DownloadOption], pref: str = "Best available"
) -> DownloadOption | None:
    """Choose the preferred quality, else the next lower one, else the lowest offered.

    `options` must be ordered best first (site adapters guarantee this).
    """
    if not options:
        return None
    if pref not in QUALITY_PREFS[1:]:
        return options[0]
    rank = {q.lower(): i for i, q in enumerate(QUALITY_PREFS[1:])}
    want = rank[pref.lower()]
    for opt in options:
        r = rank.get(opt.quality.lower())
        if r is not None and r >= want:
            return opt
    return options[-1]
