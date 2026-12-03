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
