import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_app_files(tmp_path_factory, monkeypatch):
    """Keep tests away from the real saved queue, lists cache and settings."""
    from PySide6.QtCore import QSettings

    from lowerfloor.core import queue_store

    root = tmp_path_factory.mktemp("appfiles")
    monkeypatch.setattr(queue_store, "default_path", lambda: root / "queue.json")
    QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(root / "settings"))
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(root / "settings"))
