"""On-disk cache of a site's channel and tag lists.

The lists change rarely, so the dropdowns are filled from the cache straight
away and refreshed from the site after each sign-in.
"""

from __future__ import annotations

import json
from pathlib import Path

from .models import Choice


def _path(site: str, cache_dir: Path | None = None) -> Path:
    if cache_dir is None:
        from platformdirs import user_cache_dir

        cache_dir = Path(user_cache_dir("lowerfloor"))
    return cache_dir / f"{site}-lists.json"


def load(site: str, cache_dir: Path | None = None) -> tuple[list[Choice], list[Choice]]:
    try:
        data = json.loads(_path(site, cache_dir).read_text(encoding="utf-8"))
        return (
            [Choice(**c) for c in data.get("channels", [])],
            [Choice(**c) for c in data.get("tags", [])],
        )
    except (OSError, ValueError, TypeError):
        return [], []


def save(
    site: str, channels: list[Choice], tags: list[Choice], cache_dir: Path | None = None
) -> None:
    path = _path(site, cache_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "channels": [c.__dict__ for c in channels],
        "tags": [c.__dict__ for c in tags],
    }
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
