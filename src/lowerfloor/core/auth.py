"""Credential storage and browser-cookie import."""

from __future__ import annotations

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


def cookies_from_browser(browser: str, domain: str) -> CookieJar:
    """Read cookies for `domain` from a locally installed browser profile."""
    import browser_cookie3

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
