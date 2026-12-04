"""Saves the download queue so it survives closing the app.

Finished, failed and cancelled items come back as they were. Anything that was
in progress is put back in the queue to start over: a half-downloaded file is
downloaded again, and a downloaded file that was being compressed is only
compressed again.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

from .downloads import DownloadManager, Job, State
from .models import DownloadOption, Video

VERSION = 1


def default_path() -> Path:
    from platformdirs import user_data_dir

    return Path(user_data_dir("lowerfloor")) / "queue.json"


def _video(v: Video) -> dict:
    return {
        "id": v.id, "title": v.title, "url": v.url, "channel": v.channel,
        "released": v.released.isoformat() if v.released else None,
        "performers": list(v.performers), "tags": list(v.tags),
        "thumbnail_url": v.thumbnail_url,
    }


def _job(j: Job) -> dict:
    o = j.option
    return {
        "target": str(j.target),
        "state": j.state.name,
        "downloaded": j.downloaded,
        "error": j.error,
        "received": j.received,
        "total": j.total,
        "option": {
            "url": o.url, "quality": o.quality, "extension": o.extension,
            "size_bytes": o.size_bytes, "extra_headers": dict(o.extra_headers),
            "video": _video(o.video),
        },
    }


def save(jobs: list[Job], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": VERSION, "jobs": [_job(j) for j in jobs]}, indent=1),
        encoding="utf-8",
    )
    os.replace(tmp, path)  # never leave a half-written queue file


def _restore(d: dict, new_id: int) -> Job:
    o, v = d["option"], d["option"]["video"]
    video = Video(
        id=v["id"], title=v["title"], url=v["url"], channel=v.get("channel", ""),
        released=date.fromisoformat(v["released"]) if v.get("released") else None,
        performers=tuple(v.get("performers", ())), tags=tuple(v.get("tags", ())),
        thumbnail_url=v.get("thumbnail_url"),
    )
    option = DownloadOption(
        video=video, url=o["url"], quality=o.get("quality", ""),
        extension=o.get("extension", "mp4"), size_bytes=o.get("size_bytes"),
        extra_headers=dict(o.get("extra_headers", {})),
    )
    job = Job(new_id, option, Path(d["target"]))
    state = State[d.get("state", "QUEUED")]
    job.downloaded = bool(d.get("downloaded"))
    if state in (State.DONE, State.SKIPPED, State.FAILED, State.CANCELLED):
        job.state, job.error = state, d.get("error", "")
        job.received, job.total = d.get("received", 0), d.get("total")
        if state is State.DONE:
            job.encode_progress = 1.0 if job.target.stem.endswith(".x265") else None
        return job
    # Interrupted (or never started): queue it to start over.
    job.state = State.QUEUED
    if job.downloaded and not job.target.exists():
        job.downloaded = False
    if not job.downloaded:
        job.target.with_name(job.target.name + ".part").unlink(missing_ok=True)
    leftover = job.target.with_name(f"{job.target.stem}.encoding{job.target.suffix}")
    leftover.unlink(missing_ok=True)
    return job


def load(manager: DownloadManager, path: Path) -> int:
    """Add the saved jobs to `manager` (which shouldn't be running yet)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    n = 0
    for d in data.get("jobs", []):
        try:
            manager.add(_restore(d, manager.new_id()))
            n += 1
        except (KeyError, ValueError, TypeError):
            continue  # skip an entry we can't read rather than lose the rest
    return n
