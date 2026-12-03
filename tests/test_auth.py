import os
import sqlite3
import time

import pytest

from lowerfloor.core import auth


def _profile(root, name, age=0):
    d = root / name
    d.mkdir(parents=True)
    db = d / "cookies.sqlite"
    db.write_bytes(b"")
    t = time.time() - age
    os.utime(db, (t, t))
    return db


def test_finds_newest_profile_across_locations(tmp_path):
    xdg = tmp_path / ".config/mozilla/firefox"
    legacy = tmp_path / ".mozilla/firefox"
    _profile(legacy, "old.default", age=3600)
    newest = _profile(xdg, "abc.default-release")
    assert auth.find_firefox_cookie_db([xdg, legacy]) == newest


def test_linux_roots_include_xdg_and_flatpak(tmp_path, monkeypatch):
    monkeypatch.setattr(auth.sys, "platform", "linux")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    roots = auth.firefox_profile_roots(tmp_path)
    assert tmp_path / ".config/mozilla/firefox" in roots
    assert tmp_path / ".var/app/org.mozilla.firefox/config/mozilla/firefox" in roots


def test_no_profile_gives_helpful_error(tmp_path):
    with pytest.raises(auth.CookieImportError, match="cookies.txt"):
        auth.find_firefox_cookie_db([tmp_path / "nope"])


def test_reads_cookies_from_found_profile(tmp_path, monkeypatch):
    db = _profile(tmp_path / ".config/mozilla/firefox", "p.default-release")
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE moz_cookies (id INTEGER PRIMARY KEY, originAttributes TEXT, name TEXT,"
        " value TEXT, host TEXT, path TEXT, expiry INTEGER, lastAccessed INTEGER,"
        " creationTime INTEGER, isSecure INTEGER, isHttpOnly INTEGER, inBrowserElement INTEGER,"
        " sameSite INTEGER, rawSameSite INTEGER, schemeMap INTEGER)"
    )
    con.execute(
        "INSERT INTO moz_cookies (name, value, host, path, expiry, isSecure, isHttpOnly)"
        " VALUES ('kinky.sess', 'abc', '.kink.com', '/', 9999999999, 1, 1)"
    )
    con.commit()
    con.close()
    monkeypatch.setattr(auth, "firefox_profile_roots", lambda: [db.parent.parent])
    jar = auth.cookies_from_browser("firefox", "kink.com")
    assert [c.name for c in jar] == ["kinky.sess"]
