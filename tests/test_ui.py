from PySide6.QtCore import Qt

from lowerfloor.sites.demo import DemoClient
from lowerfloor.ui.main_window import MainWindow


def test_search_check_and_download(qtbot, tmp_path):
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    win.dest.setText(str(tmp_path))
    win.q_channel.setText("Alpha")
    win.search_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() > 0, timeout=3000)

    for row in range(2):
        win.results.setData(win.results.index(row, 0), Qt.Checked.value, Qt.CheckStateRole)
    assert len(win.results.checked_videos()) == 2

    win.dl_btn.click()
    qtbot.waitUntil(lambda: win.queue.rowCount() == 2, timeout=3000)
    assert win.downloads.wait_idle(10)
    files = list(tmp_path.rglob("*.mp4"))
    assert len(files) == 2


def test_load_more_and_load_all_append_results(qtbot):
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    win.search_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() == 25, timeout=3000)
    win.results.setData(win.results.index(0, 0), Qt.Checked.value, Qt.CheckStateRole)

    win.more_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() == 50, timeout=3000)
    assert len(win.results.checked_videos()) == 1  # earlier ticks are kept

    win.all_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() == 120, timeout=5000)
    qtbot.waitUntil(lambda: win.search_btn.isEnabled(), timeout=3000)
    assert not win.more_btn.isEnabled()
    assert "all pages loaded" in win.statusBar().currentMessage()


class _RepeatingSite(DemoClient):
    """Like the real site: past the last page it keeps serving the last page."""

    def search(self, q, per_page=25):
        from dataclasses import replace

        page = super().search(replace(q, page=min(q.page, 3)), per_page)
        return replace(page, page=q.page, total_pages=None, last_page=False)


def test_load_all_stops_when_pages_repeat(qtbot):
    site = _RepeatingSite()
    calls = []
    original = site.search
    site.search = lambda q, **kw: calls.append(q.page) or original(q, **kw)
    win = MainWindow(site)
    qtbot.addWidget(win)
    win.search_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() == 25, timeout=3000)
    win.all_btn.click()
    qtbot.waitUntil(lambda: "all pages loaded" in win.statusBar().currentMessage(), timeout=5000)
    assert win.results.rowCount() == 75
    assert max(calls) == 4  # one extra page shows nothing new, then it stops
    assert not win.more_btn.isEnabled()


def test_compress_toggle_without_ffmpeg_explains_and_stays_off(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from lowerfloor.ui import main_window

    shown = []
    monkeypatch.setattr(main_window.encode, "find_tools", lambda: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a))
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    win.compress.setChecked(True)
    assert not win.compress.isChecked()
    assert win.downloads.post_process is None
    assert shown


def test_compress_progress_column(qtbot, tmp_path):
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    win.downloads.post_process = lambda job, report, cancel: report(1.0)
    win.dest.setText(str(tmp_path))
    win.search_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() > 0, timeout=3000)
    win.results.setData(win.results.index(0, 0), Qt.Checked.value, Qt.CheckStateRole)
    win.dl_btn.click()
    qtbot.waitUntil(lambda: win.queue.rowCount() == 1, timeout=3000)
    assert win.downloads.wait_idle(10)
    qtbot.waitUntil(lambda: win.queue.cellWidget(0, 3).value() == 1000, timeout=3000)
    assert win.queue.item(0, 1).text() == "Done"
