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
    PAUSED = "Paused"
    WAITING_ENCODE = "Waiting to compress"
    ENCODING = "Compressing"
    DONE = "Done"
    SKIPPED = "Already exists"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


FINISHED = (State.DONE, State.SKIPPED)  # what "Clear completed" removes
ACTIVE = (State.RUNNING, State.PAUSED, State.WAITING_ENCODE, State.ENCODING)


@dataclass
class Job:
    id: int
    option: DownloadOption
    target: Path
    state: State = State.QUEUED
    received: int = 0
    total: int | None = None
    error: str = ""
    downloaded: bool = False  # the file is complete on disk; only compression is left
    encode_progress: float | None = None  # 0..1 of the current pass; None = not compressing
    encode_pass: int = 1  # current pass (two-pass encodes report 1 then 2)
    encode_passes: int = 1
    speed: float | None = None  # bytes/s while downloading
    encode_fps: float | None = None  # frames/s while compressing
    eta: float | None = None  # seconds left in the running download or compression
    # Set while the queue is running, cleared while it is paused. Compression
    # steps watch it to suspend and resume their encoder.
    run_gate: threading.Event | None = field(default=None, repr=False)
    _paused_from: State | None = field(default=None, repr=False)
    _abort: threading.Event = field(default_factory=threading.Event, repr=False)
    _abort_reason: str = field(default="", repr=False)

    @property
    def status(self) -> str:
        """Text for the queue's Status column."""
        if self.state is State.QUEUED and self.downloaded:
            return "Queued to compress"
        return self.state.value + (f": {self.error}" if self.error else "")

    def cancel(self) -> None:
        self._abort_reason = "cancel"
        self._abort.set()


Listener = Callable[[Job], None]
# Called after a successful download: (job, report, cancel_event), where
# report(fraction_of_pass, pass_number=1, total_passes=1, fps=None). The step
# may set job.target if it renames the file. While job.run_gate is cleared the
# queue is paused and the step should pause its work.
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


class _Abort(Exception):
    """A job was stopped or cancelled while running."""


def x265_name(path: Path) -> Path:
    """'Title (4K).mp4' -> 'Title (4K).x265.mp4'."""
    if path.stem.endswith(".x265"):
        return path
    return path.with_name(f"{path.stem}.x265{path.suffix}")


class DownloadManager:
    """Download queue: add items, then start(), pause(), stop() it.

    Jobs run in the order they were added, up to `max_concurrent` at a time.
    An optional post-process step (compression) runs after each download, up
    to `max_encodes` at a time, in the order downloads finish. A finished
    download keeps its download slot while it waits to be compressed, so
    downloads can't run far ahead of compression; once compression starts the
    slot is freed for the next download.
    """

    def __init__(
        self,
        client: httpx.Client,
        max_concurrent: int = 2,
        retries: int = 3,
        on_update: Listener | None = None,
        post_process: PostProcess | None = None,
        autostart: bool = False,
        max_encodes: int = 1,
    ) -> None:
        self.client = client
        self._max = max(1, max_concurrent)
        self.retries = retries
        self.on_update = on_update or (lambda job: None)
        self._jobs: dict[int, Job] = {}  # in queue order
        self._active: set[int] = set()  # jobs with a worker thread
        self._dl_slots: set[int] = set()  # active jobs counted against max_concurrent
        self._ids = count(1)
        self._lock = threading.RLock()
        self._idle = threading.Condition(self._lock)
        self._running = autostart
        self._go = threading.Event()  # set = not paused
        self._go.set()
        self.post_process = post_process
        self._post_queue: deque[Job] = deque()
        self._post_cv = threading.Condition()
        self._max_enc = max(1, max_encodes)
        self._encoding = 0

    # -- state -------------------------------------------------------------
    @property
    def max_concurrent(self) -> int:
        return self._max

    @max_concurrent.setter
    def max_concurrent(self, n: int) -> None:
        with self._lock:
            self._max = max(1, n)
        self._pump()

    @property
    def max_encodes(self) -> int:
        return self._max_enc

    @max_encodes.setter
    def max_encodes(self, n: int) -> None:
        with self._post_cv:
            self._max_enc = max(1, n)
            self._post_cv.notify_all()

    @property
    def running(self) -> bool:
        """The queue has been started (it may be paused)."""
        return self._running

    @property
    def paused(self) -> bool:
        return self._running and not self._go.is_set()

    def jobs(self) -> list[Job]:
        with self._lock:
            return list(self._jobs.values())

    # -- adding and removing ----------------------------------------------
    def enqueue(self, opt: DownloadOption, dest: Path, template: str = DEFAULT_TEMPLATE) -> Job:
        """Add to the end of the queue. Starts only if the queue is running."""
        return self.add(Job(next(self._ids), opt, build_target(dest, opt, template)))

    def add(self, job: Job) -> Job:
        with self._lock:
            if job.id in self._jobs:
                job.id = next(self._ids)
            self._jobs[job.id] = job
        self.on_update(job)
        self._pump()
        return job

    def new_id(self) -> int:
        return next(self._ids)

    def cancel(self, job_id: int) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if job.id in self._active:
                job.cancel()
                return
            if job.state is State.QUEUED:
                job.state = State.CANCELLED
        self._emit(job)

    def remove(self, job_id: int) -> Job | None:
        """Take one item off the queue, stopping it first if it's running.

        A partly downloaded file is deleted; a finished download is kept.
        """
        with self._lock:
            job = self._jobs.pop(job_id, None)
            if job is not None and job.id in self._active:
                job._abort_reason = "remove"
                job._abort.set()
        with self._post_cv:
            self._post_cv.notify_all()
        return job

    def clear(self) -> None:
        """Stop everything and empty the queue."""
        self.stop()
        with self._lock:
            self._jobs.clear()

    def clear_completed(self) -> list[Job]:
        """Remove finished jobs (downloaded, and compressed if that was on)."""
        with self._lock:
            done = [j for j in self._jobs.values() if j.state in FINISHED]
            for j in done:
                del self._jobs[j.id]
        return done

    # -- controls ----------------------------------------------------------
    def start(self) -> None:
        """Process / Resume: start the queue, or resume it after a pause."""
        with self._lock:
            self._running = True
            for job in self._jobs.values():
                if job.state is State.PAUSED:
                    job.state = job._paused_from or State.RUNNING
                    job._paused_from = None
                    self._emit(job)
            self._go.set()
        self._pump()

    def pause(self) -> None:
        """Pause running downloads and compression where they are."""
        with self._lock:
            if not self._running or not self._go.is_set():
                return
            self._go.clear()
            for job in self._jobs.values():
                if job.state in (State.RUNNING, State.ENCODING):
                    job._paused_from, job.state = job.state, State.PAUSED
                    job.speed = job.encode_fps = job.eta = None
                    self._emit(job)

    def stop(self) -> None:
        """Stop all work. Interrupted jobs go back to Queued and start over
        next time; a file that was already downloaded is only re-compressed."""
        with self._lock:
            self._running = False
            for job_id in self._active:
                job = self._jobs.get(job_id)
                if job is not None and not job._abort.is_set():
                    job._abort_reason = "stop"
                    job._abort.set()
            self._go.set()  # wake anything waiting on a pause
        with self._post_cv:
            self._post_cv.notify_all()

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Wait until nothing is running and nothing more will start."""

        def idle() -> bool:
            if self._active:
                return False
            return not (self._running and self._go.is_set() and self._next_queued())

        with self._idle:
            return self._idle.wait_for(idle, timeout)

    # -- internals ---------------------------------------------------------
    def _emit(self, job: Job) -> None:
        if job.id in self._jobs:  # cleared jobs no longer show up
            self.on_update(job)

    def _next_queued(self) -> Job | None:
        for job in self._jobs.values():
            if job.state is State.QUEUED and job.id not in self._active:
                return job
        return None

    def _pump(self) -> None:
        with self._lock:
            if not (self._running and self._go.is_set()):
                return
            while len(self._dl_slots) < self._max:
                job = self._next_queued()
                if job is None:
                    break
                self._active.add(job.id)
                self._dl_slots.add(job.id)
                job._abort.clear()
                job._abort_reason = ""
                job.error = ""
                job.run_gate = self._go
                threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def _run(self, job: Job) -> None:
        try:
            if job.downloaded and not job.target.exists():
                job.downloaded = False  # the file has gone; fetch it again
            if not job.downloaded:
                self._download(job)
            if job.state is not State.SKIPPED:
                job.downloaded = True
                step = self.post_process
                if step is None:
                    job.state = State.DONE
                else:
                    self._post(job, step)
        except _Abort:
            self._handle_abort(job)
        except Exception as e:  # noqa: BLE001 - surface any failure to the UI
            if job._abort.is_set():
                self._handle_abort(job)
            else:
                job.state, job.error = State.FAILED, str(e)
        finally:
            job.speed = job.encode_fps = job.eta = None
            with self._lock:
                self._active.discard(job.id)
                self._dl_slots.discard(job.id)
                self._emit(job)
                self._idle.notify_all()
            self._pump()

    def _handle_abort(self, job: Job) -> None:
        part = job.target.with_name(job.target.name + ".part")
        if job._abort_reason in ("cancel", "remove"):
            if job._abort_reason == "remove" and not job.downloaded:
                part.unlink(missing_ok=True)
            job.state = State.CANCELLED
            return
        # Stopped: back to the queue, to start over when it's processed again.
        if not job.downloaded:
            part.unlink(missing_ok=True)
            job.received, job.total = 0, None
        job.state = State.QUEUED
        job.encode_progress = None
        job.encode_pass = job.encode_passes = 1
        job._paused_from = None

    def _wait_while_paused(self, job: Job) -> None:
        while not self._go.wait(0.2):
            if job._abort.is_set():
                raise _Abort
        if job._abort.is_set():
            raise _Abort

    def _post(self, job: Job, step: PostProcess) -> None:
        job.state, job.encode_progress = State.WAITING_ENCODE, None
        self._emit(job)
        with self._post_cv:
            self._post_queue.append(job)
            try:
                while self._post_queue[0] is not job or self._encoding >= self._max_enc:
                    if job._abort.is_set():
                        raise _Abort
                    self._post_cv.wait(timeout=0.5)
            except _Abort:
                self._post_queue.remove(job)
                self._post_cv.notify_all()
                raise
            self._post_queue.popleft()
            self._encoding += 1
            self._post_cv.notify_all()  # the next one may fit too
        try:
            self._wait_while_paused(job)
            job.state, job.encode_progress = State.ENCODING, 0.0
            job.encode_pass = job.encode_passes = 1
            self._emit(job)
            with self._lock:  # free the download slot for the next download
                self._dl_slots.discard(job.id)
            self._pump()
            last = [0.0]
            meter = [RateMeter()]

            def report(
                fraction: float, pass_no: int = 1, passes: int = 1, fps: float | None = None
            ) -> None:
                new_pass = pass_no != job.encode_pass
                if new_pass:
                    meter[0] = RateMeter()
                job.encode_progress, job.encode_pass, job.encode_passes = fraction, pass_no, passes
                if job.state is State.PAUSED:
                    return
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
                    self._emit(job)

            step(job, report, job._abort)
            if job._abort.is_set():
                raise _Abort
            job.state, job.encode_progress = State.DONE, 1.0
        finally:
            with self._post_cv:
                self._encoding -= 1
                self._post_cv.notify_all()

    def _download(self, job: Job) -> None:
        opt = job.option
        target = job.target
        compressed = x265_name(target)
        if compressed.exists():
            job.target, job.state = compressed, State.SKIPPED
            return
        if target.exists() and (opt.size_bytes is None or target.stat().st_size == opt.size_bytes):
            job.state = State.SKIPPED
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        job.state = State.RUNNING
        self._emit(job)

        attempt = 0
        while True:
            self._wait_while_paused(job)
            if job.state is not State.RUNNING:
                job.state = State.RUNNING
                self._emit(job)
            try:
                if self._stream(job, part):
                    break  # complete
                continue  # paused mid-way: wait, then resume from the .part file
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if job._abort.is_set():
                    raise _Abort from e
                status = getattr(getattr(e, "response", None), "status_code", 0)
                retryable = isinstance(e, httpx.TransportError) or status in RETRY_STATUSES
                if attempt >= self.retries or not retryable:
                    raise
                time.sleep(2**attempt)
                attempt += 1
        part.replace(target)
        job.state = State.DONE

    def _stream(self, job: Job, part: Path) -> bool:
        """Download into `part`. True when complete, False if paused."""
        headers = dict(job.option.extra_headers)
        have = part.stat().st_size if part.exists() else 0
        if have:
            headers["Range"] = f"bytes={have}-"
        with self.client.stream("GET", job.option.url, headers=headers) as r:
            if r.status_code == 416:  # already complete
                job.received = job.total = have
                return True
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
                        if job._abort.is_set():
                            raise _Abort
                        if not self._go.is_set():
                            return False
                        f.write(chunk)
                        job.received += len(chunk)
                        now = time.monotonic()
                        if now - last > 0.25:
                            last = now
                            job.speed = meter.add(job.received, now)
                            if job.total:
                                job.eta = eta(job.total - job.received, job.speed)
                            self._emit(job)
            finally:
                job.speed = job.eta = None
        return True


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
