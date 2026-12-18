from PySide6.QtCore import Qt

from lowerfloor.sites.demo import DemoClient
from lowerfloor.ui.main_window import MainWindow


def test_search_check_and_download(qtbot, tmp_path):
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    win.dest.setText(str(tmp_path))
    win.q_channel.setEditText("Alpha")
    win.search_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() > 0, timeout=3000)

    for row in range(2):
        win.results.setData(win.results.index(row, 0), Qt.Checked.value, Qt.CheckStateRole)
    assert len(win.results.checked_videos()) == 2

    win.dl_btn.click()
    qtbot.waitUntil(lambda: win.queue.rowCount() == 2, timeout=3000)
    assert win.queue.item(0, 1).text() == "Queued"  # added, not started
    assert not list(tmp_path.rglob("*.mp4"))
    assert win.process_btn.isEnabled()
    win.site.login("u", "p")  # signed in, so no warning
    win.process_btn.click()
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
    win.site.login("u", "p")  # signed in, so no warning
    win.process_btn.click()
    assert win.downloads.wait_idle(10)
    qtbot.waitUntil(lambda: win.queue.cellWidget(0, 3).text == "100.00%", timeout=3000)
    assert win.queue.item(0, 1).text() == "Done"
    assert win.queue.cellWidget(0, 2).text() == "100.00%"
    assert win.queue.item(0, 4).text() == win.queue.item(0, 5).text() == ""


def test_encoding_options_follow_type_and_compress_toggle(qtbot, monkeypatch):
    from lowerfloor.core import encode
    from lowerfloor.ui import main_window

    monkeypatch.setattr(main_window.encode, "find_tools", lambda: encode.Tools("ff", "fp"))
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    opts = win.enc_options
    win.compress.setChecked(False)
    assert not opts.isEnabled() and win.downloads.post_process is None
    win.compress.setChecked(True)
    assert opts.isEnabled() and win.downloads.post_process is not None

    win.show()
    for i in range(opts.mode.count()):
        opts.mode.setCurrentIndex(i)
        mode = opts.mode.currentData()
        assert opts.ratio.isVisible() == (mode == encode.Mode.VBR_RATIO)
        assert opts.bitrate.isVisible() == (mode == encode.Mode.VBR)
        assert opts.crf.isVisible() == (mode == encode.Mode.CRF)
        assert opts.two_pass.isVisible() == (mode != encode.Mode.CRF)

    opts.mode.setCurrentIndex(opts.mode.findData(encode.Mode.VBR))
    opts.preset.setCurrentText("Slow")
    opts.bitrate.setValue(3000)
    opts.two_pass.setChecked(False)
    assert not opts.turbo.isEnabled()
    opts.turbo.setChecked(True)
    assert not opts.settings().turbo_first_pass  # ignored without two-pass
    opts.two_pass.setChecked(True)
    assert opts.turbo.isEnabled()
    s = opts.settings()
    assert (s.mode, s.preset, s.bitrate_kbps, s.passes) == (encode.Mode.VBR, "slow", 3000, 2)
    assert s.turbo_first_pass
    opts.mode.setCurrentIndex(opts.mode.findData(encode.Mode.CRF))
    assert not opts.turbo.isVisible() and not opts.settings().turbo_first_pass
    win.compress.setChecked(False)


def test_encoding_defaults():
    from lowerfloor.core.encode import EncodeSettings, Mode

    d = EncodeSettings()
    assert (d.preset, d.mode, d.ratio, d.two_pass) == ("medium", Mode.VBR_RATIO, 0.60, False)


def test_two_pass_bar_shows_both_passes(qtbot):
    from lowerfloor.ui.encode_widgets import EncodeProgressBar

    bar = EncodeProgressBar()
    qtbot.addWidget(bar)
    bar.set_state(None)
    assert bar.text == "—"
    bar.set_state(0.5, 1, 2)
    assert (bar.pass1, bar.pass2, bar.text) == (0.5, 0.0, "Pass 1/2 · 50.00%")
    bar.set_state(0.25, 2, 2)
    assert (bar.pass1, bar.pass2, bar.text) == (1.0, 0.25, "Pass 2/2 · 25.00%")
    bar.set_state(0.4)
    assert bar.text == "40.00%"
    bar.set_state(0.12345)
    assert bar.text == "12.35%"


def test_queue_speed_and_time_remaining(qtbot, tmp_path):
    from lowerfloor.core.downloads import Job, State
    from lowerfloor.core.models import DownloadOption, Video
    from lowerfloor.ui.encode_widgets import format_duration

    assert (format_duration(None), format_duration(65), format_duration(3723)) == (
        "", "1:05", "1:02:03"
    )
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    opt = DownloadOption(Video("1", "T", ""), "https://x.invalid/f")
    job = Job(1, opt, tmp_path / "t.mp4", state=State.RUNNING, received=1234, total=10_000)
    job.speed, job.eta = 2_500_000, 125
    win._on_job_update(job)
    q = win.queue
    assert q.cellWidget(0, 2).text() == "12.34%"
    assert (q.item(0, 4).text(), q.item(0, 5).text()) == ("2.50 MB/s", "2:05")

    job.state, job.received, job.speed, job.eta = State.ENCODING, 10_000, None, None
    job.encode_progress, job.encode_fps = 0.5, None
    win._on_job_update(job)
    assert (q.item(0, 4).text(), q.item(0, 5).text()) == ("…", "Estimating…")
    job.encode_fps, job.eta = 47.3, 3600
    win._on_job_update(job)
    assert (q.item(0, 4).text(), q.item(0, 5).text()) == ("47.3 fps", "1:00:00")


def test_channel_and_tag_dropdowns(qtbot, tmp_path, monkeypatch):
    from lowerfloor.core import lists
    from lowerfloor.core.models import Choice

    monkeypatch.setattr(lists, "_path", lambda site, d=None: tmp_path / f"{site}-lists.json")
    site = DemoClient()
    win = MainWindow(site)
    qtbot.addWidget(win)
    # Before sign-in: no lists, typed text still works.
    assert win.q_channel.count() == 1 and not win.q_tags.button.isEnabled()
    win.q_channel.setEditText("alpha")
    win.q_tags.edit.setText("Outdoor, sunset")
    assert win.q_channel.value() == "alpha"
    assert win.q_tags.values() == ((), ("Outdoor", "sunset"))

    site.login("u", "p")
    win._load_lists()
    qtbot.waitUntil(lambda: win.q_channel.count() == 4, timeout=3000)
    assert win.q_tags.button.isEnabled()
    assert lists.load("demo") == (site.channels(), site.tags())  # cached for next start

    win.q_channel.setCurrentIndex(win.q_channel.findText("Beta Series"))
    assert win.q_channel.value() == "Beta Series"
    win.q_channel.setCurrentIndex(0)
    assert win.q_channel.value() is None  # "Any channel"
    # Known tag names map to the site's values; unknown words are searched as text.
    assert win.q_tags.values() == (("outdoor",), ("sunset",))

    # Ticking tags in the dropdown fills the text box, keeping typed extras.
    win.show()
    win.q_tags.show_popup()
    lst = win.q_tags.popup.list
    item = next(lst.item(i) for i in range(lst.count()) if lst.item(i).text() == "Studio")
    item.setCheckState(Qt.Checked)
    assert win.q_tags.edit.text() == "Outdoor, Studio, sunset"
    win.q_tags.popup._apply_filter("stu")
    hidden = [lst.item(i).text() for i in range(lst.count()) if lst.item(i).isHidden()]
    assert "Studio" not in hidden and "Outdoor" in hidden
    win.q_tags.popup.hide()

    # A fresh window starts with the cached lists.
    win2 = MainWindow(DemoClient())
    qtbot.addWidget(win2)
    assert win2.q_channel.count() == 4
    assert Choice("Studio", "studio") in win2.q_tags._choices


def test_queue_buttons_and_saved_queue(qtbot, tmp_path):
    from lowerfloor.core import queue_store
    from lowerfloor.core.downloads import State

    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    win.dest.setText(str(tmp_path))
    assert win.dl_btn.text() == "Add to Queue"
    assert not any(b.isEnabled() for b in (win.process_btn, win.pause_btn, win.stop_btn_q))
    win.search_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() > 0, timeout=3000)
    for row in range(3):
        win.results.setData(win.results.index(row, 0), Qt.Checked.value, Qt.CheckStateRole)
    win.dl_btn.click()
    qtbot.waitUntil(lambda: win.queue.rowCount() == 3, timeout=3000)
    assert win.process_btn.isEnabled() and not win.pause_btn.isEnabled()
    assert queue_store.default_path().exists()  # saved as soon as items are added

    win.site.login("u", "p")  # signed in, so no warning
    win.process_btn.click()
    assert win.pause_btn.isEnabled() and win.stop_btn_q.isEnabled()
    assert win.downloads.wait_idle(10)
    qtbot.waitUntil(lambda: win.clear_done_btn.isEnabled(), timeout=3000)

    # Reopen: completed items come back as completed, and nothing starts.
    win.close()
    win2 = MainWindow(DemoClient())
    qtbot.addWidget(win2)
    assert win2.queue.rowCount() == 3
    assert all(j.state is State.DONE for j in win2.downloads.jobs())
    assert not win2.downloads.running

    win2.clear_done_btn.click()
    assert win2.queue.rowCount() == 0 and win2.downloads.jobs() == []
    win3 = MainWindow(DemoClient())
    qtbot.addWidget(win3)
    assert win3.queue.rowCount() == 0  # the cleared queue was saved too


def test_clear_queue_button(qtbot, tmp_path):
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    win.dest.setText(str(tmp_path))
    win.search_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() > 0, timeout=3000)
    win.results.setData(win.results.index(0, 0), Qt.Checked.value, Qt.CheckStateRole)
    win.dl_btn.click()
    qtbot.waitUntil(lambda: win.queue.rowCount() == 1, timeout=3000)
    win.clear_all_btn.click()  # nothing in progress, so no confirmation needed
    assert win.queue.rowCount() == 0 and not win.clear_all_btn.isEnabled()


def _queue_one(qtbot, win, tmp_path, rows=1):
    win.dest.setText(str(tmp_path))
    win.search_btn.click()
    qtbot.waitUntil(lambda: win.results.rowCount() > 0, timeout=3000)
    for row in range(rows):
        win.results.setData(win.results.index(row, 0), Qt.Checked.value, Qt.CheckStateRole)
    win.dl_btn.click()
    qtbot.waitUntil(lambda: win.queue.rowCount() == rows, timeout=3000)


def test_process_warns_when_not_signed_in(qtbot, tmp_path):
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    _queue_one(qtbot, win, tmp_path)
    asked = []
    win._ask = lambda title, text: asked.append(title) or False  # "No"
    win.process_btn.click()
    assert asked == ["Not signed in"] and not win.downloads.running
    assert win.queue.item(0, 1).text() == "Queued"

    win._ask = lambda title, text: asked.append(title) or True  # "Yes"
    win.process_btn.click()
    assert len(asked) == 2 and win.downloads.running
    assert win.downloads.wait_idle(10)

    # Signed in: no question.
    win2 = MainWindow(DemoClient())
    qtbot.addWidget(win2)
    win2.site.login("u", "p")
    win2._ask = lambda *a: asked.append("again") or False
    win2.process_btn.setEnabled(True)
    win2._queue_start()
    assert "again" not in asked


def test_remove_items_from_queue(qtbot, tmp_path):
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    _queue_one(qtbot, win, tmp_path, rows=3)
    first, second, third = win.downloads.jobs()
    win._queue_remove_rows([1])
    assert win.downloads.jobs() == [first, third] and win.queue.rowCount() == 2
    assert win.queue.item(1, 0).text() == third.target.name
    win.queue.selectAll()
    win._queue_remove_rows([0, 1])
    assert win.downloads.jobs() == [] and win.queue.rowCount() == 0


def test_theme_switch_and_saved_choice(qtbot):
    from PySide6.QtWidgets import QApplication

    from lowerfloor.ui import encode_widgets, theme

    app = QApplication.instance()
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    # Default: follow the system.
    assert win.theme_actions["system"].isChecked()
    assert win.theme_variant == theme.resolve("system", app)

    win.theme_actions["dark"].trigger()
    assert win.theme_variant == "dark" and win.theme_actions["dark"].isChecked()
    assert theme.PALETTES["dark"]["bg"] in app.styleSheet()
    assert encode_widgets.PASS1_COLOR.name() == theme.PALETTES["dark"]["pass1"]

    win.set_theme("light")
    assert theme.PALETTES["light"]["primary"] in app.styleSheet()
    assert "$" not in app.styleSheet()  # every colour was filled in

    win2 = MainWindow(DemoClient())  # the choice is remembered
    qtbot.addWidget(win2)
    assert win2.theme_actions["light"].isChecked() and win2.theme_variant == "light"
    win2.set_theme("system")


def test_system_theme_follows_the_desktop(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from lowerfloor.ui import theme

    hints = QApplication.instance().styleHints()
    for scheme, expected in ((Qt.ColorScheme.Dark, "dark"), (Qt.ColorScheme.Light, "light")):
        monkeypatch.setattr(type(hints), "colorScheme", lambda self, s=scheme: s)
        assert theme.resolve("system") == expected
    assert theme.resolve("dark") == "dark" and theme.resolve("light") == "light"


def test_long_text_columns_are_wider(qtbot):
    from lowerfloor.ui.results_model import COLUMNS

    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    base = win.table.horizontalHeader().defaultSectionSize()
    for name in ("Channel", "Performers"):
        assert win.table.columnWidth(COLUMNS.index(name)) == round(base * 1.5)
    assert win.table.columnWidth(COLUMNS.index("Date")) == base
    qbase = win.queue.horizontalHeader().defaultSectionSize()
    for c in (1, 3, 5):  # Status, Compress, Time Remaining
        assert win.queue.columnWidth(c) == round(qbase * 1.5)
    assert win.queue.columnWidth(2) == qbase


def test_encodes_box_sets_and_remembers_simultaneous_encodes(qtbot):
    win = MainWindow(DemoClient())
    qtbot.addWidget(win)
    assert win.enc_conc.value() == 1 and win.downloads.max_encodes == 1
    assert not win.enc_conc.isEnabled()  # only matters when compressing
    win.enc_conc.setValue(3)
    assert win.downloads.max_encodes == 3
    again = MainWindow(DemoClient())
    qtbot.addWidget(again)
    assert again.enc_conc.value() == 3


def test_app_icon_loads(qtbot):
    from lowerfloor.app import app_icon

    icon = app_icon()
    assert not icon.isNull()
    assert not icon.pixmap(64, 64).isNull()
