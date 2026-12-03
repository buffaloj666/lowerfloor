"""Credential storage and browser-cookie import."""

from __future__ import annotations

import os
import sys
from http.cookiejar import CookieJar, MozillaCookieJar
from pathlib import Path

import keyring

SERVICE = "lowerfloor"


def save_password(site: str, username: str, password: str) -> None:
    keyring.set_password(f"{SERVICE}:{site}", username, password)


def load_password(site: str, username: str) -> str | None:
    return keyring.get_password(f"{SERVICE}:{site}", username)


def delete_password(site: str, username: str) -> None:
    keyring.delete_password(f"{SERVICE}:{site}", username)


BROWSERS = ("firefox", "chrome", "chromium", "brave", "edge", "librewolf", "opera", "vivaldi")


class CookieImportError(Exception):
    pass


def firefox_profile_roots(home: Path | None = None) -> list[Path]:
    """Folders that may hold Firefox profiles on this OS, most likely first.

    browser-cookie3 misses newer Firefox on Linux, which keeps profiles under
    ~/.config/mozilla/firefox, and the Flatpak build, so we search ourselves.
    """
    home = home or Path.home()
    if sys.platform.startswith("linux"):
        xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        flatpak = home / ".var/app/org.mozilla.firefox"
        return [
            xdg / "mozilla/firefox",
            home / ".mozilla/firefox",
            flatpak / "config/mozilla/firefox",
            flatpak / ".mozilla/firefox",
            home / "snap/firefox/common/.mozilla/firefox",
        ]
    if sys.platform == "darwin":
        return [home / "Library/Application Support/Firefox/Profiles"]
    appdata = os.environ.get("APPDATA")
    return [Path(appdata) / "Mozilla/Firefox/Profiles"] if appdata else []


def find_firefox_cookie_db(roots: list[Path] | None = None) -> Path:
    """The cookies.sqlite of the profile used most recently."""
    roots = firefox_profile_roots() if roots is None else roots
    found = [
        db
        for root in roots
        if root.is_dir()
        for db in (*root.glob("*/cookies.sqlite"), *root.glob("Profiles/*/cookies.sqlite"))
    ]
    if not found:
        searched = "\n".join(f"  {r}" for r in roots)
        raise CookieImportError(
            "Couldn't find a Firefox profile. Looked in:\n"
            f"{searched}\n\nAs a fallback, use Account > Import cookies.txt."
        )
    return max(found, key=lambda p: p.stat().st_mtime)


def cookies_from_browser(browser: str, domain: str) -> CookieJar:
    """Read cookies for `domain` from a locally installed browser profile."""
    import browser_cookie3

    if browser == "firefox":
        db = find_firefox_cookie_db()
        return browser_cookie3.firefox(cookie_file=str(db), domain_name=domain)
    loader = getattr(browser_cookie3, browser)
    return loader(domain_name=domain)


def cookies_from_file(path: str | Path, domain: str | None = None) -> CookieJar:
    """Load a Netscape-format cookies.txt, optionally filtered to one domain."""
    jar = MozillaCookieJar(str(path))
    jar.load(ignore_discard=True, ignore_expires=True)
    if domain is None:
        return jar
    filtered = CookieJar()
    for c in jar:
        if c.domain.lstrip(".").endswith(domain.lstrip(".")):
            filtered.set_cookie(c)
    return filtered
