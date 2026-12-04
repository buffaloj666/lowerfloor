from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QDate, QObject, QSettings, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import auth, encode, lists
from ..core.downloads import QUALITY_PREFS, DownloadManager, Job, State, pick_option
from ..core.models import SearchPage, SearchQuery
from ..core.site import SiteClient
from .encode_widgets import EncodeProgressBar, EncodingOptions, format_duration
from .pickers import ChannelPicker, TagPicker
from .results_model import ResultsModel
from .workers import run_async

# Safety cap for "Load all pages" (the site is asked at most once a second).
MAX_PAGES = 200


class _JobBridge(QObject):
    """Moves DownloadManager callbacks (worker threads) onto the GUI thread."""

    updated = Signal(object)


class MainWindow(QMainWindow):
    def __init__(self, site: SiteClient) -> None:
        super().__init__()
        self.site = site
        self.settings = QSettings("LowerFloor", "LowerFloor")
        self.setWindowTitle(f"LowerFloor - {site.name}")
        self.resize(1200, 800)

        self.bridge = _JobBridge()
        self.bridge.updated.connect(self._on_job_update)
        self.downloads = DownloadManager(
            site.http,
            max_concurrent=int(self.settings.value("max_concurrent", 2)),
            on_update=self.bridge.updated.emit,
        )
        self._job_rows: dict[int, int] = {}
        self._encode_tools: encode.Tools | None = None
        self._query = SearchQuery()
        self._page: SearchPage | None = None
        self._tasks = []  # keep references to running tasks

        self._build_menu()
        self._build_ui()
        self._set_status("Not signed in")
        self._lists_cache_dir = None  # tests point this somewhere temporary
        self._apply_lists(*lists.load(site.name))

    # -- layout -----------------------------------------------------------
    def _build_menu(self) -> None:
        m = self.menuBar().addMenu("&Account")
        sign_in = QAction("Sign in with password…", self)
        sign_in.triggered.connect(self._sign_in)
        m.addAction(sign_in)
        cookies = m.addMenu("Use browser session")
        for b in auth.BROWSERS:
            act = QAction(b.capitalize(), self)
            act.triggered.connect(lambda _=False, b=b: self._import_browser(b))
            cookies.addAction(act)
        imp = QAction("Import cookies.txt…", self)
        imp.triggered.connect(self._import_cookie_file)
        m.addAction(imp)

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)

        # Search panel
        box = QGroupBox("Search")
        form = QFormLayout(box)
        self.q_channel = ChannelPicker()
        self.q_performer = QLineEdit(placeholderText="Performer name, or their model page URL")
        self.q_tags = TagPicker()
        dates = QHBoxLayout()
        self.use_dates = QCheckBox("Between")
        self.d_from = QDateEdit(QDate.currentDate().addYears(-1), calendarPopup=True)
        self.d_to = QDateEdit(QDate.currentDate(), calendarPopup=True)
        for w in (self.use_dates, self.d_from, QLabel("and"), self.d_to):
            dates.addWidget(w)
        dates.addStretch()
        form.addRow("Channel", self.q_channel)
        form.addRow("Performer", self.q_performer)
        form.addRow("Tags", self.q_tags)
        form.addRow("Date posted", dates)
        btns = QHBoxLayout()
        self.search_btn = QPushButton("Search")
        self.search_btn.setDefault(True)
        self.search_btn.clicked.connect(lambda: self._search(page=1))
        self.more_btn = QPushButton("Load more")
        self.all_btn = QPushButton("Load all pages")
        self.stop_btn = QPushButton("Stop")
        self.more_btn.clicked.connect(lambda: self._load_more(keep_going=False))
        self.all_btn.clicked.connect(lambda: self._load_more(keep_going=True))
        self.stop_btn.clicked.connect(self._stop_loading)
        self._keep_loading = False
        self._seen_ids: set[str] = set()
        self.page_lbl = QLabel("")
        for w in (self.search_btn, self.more_btn, self.all_btn, self.stop_btn, self.page_lbl):
            btns.addWidget(w)
        btns.addStretch()
        form.addRow(btns)
        for le in (self.q_channel, self.q_performer, self.q_tags):
            le.returnPressed.connect(lambda: self._search(page=1))
        root.addWidget(box)

        # Results + queue
        split = QSplitter(Qt.Vertical)
        res = QWidget()
        rl = QVBoxLayout(res)
        rl.setContentsMargins(0, 0, 0, 0)
        sel = QHBoxLayout()
        all_btn, none_btn = QPushButton("Select all"), QPushButton("Select none")
        sel.addWidget(all_btn)
        sel.addWidget(none_btn)
        sel.addStretch()
        rl.addLayout(sel)
        self.results = ResultsModel()
        all_btn.clicked.connect(lambda: self.results.set_all(True))
        none_btn.clicked.connect(lambda: self.results.set_all(False))
        self.table = QTableView()
        self.table.setModel(self.results)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 32)
        rl.addWidget(self.table)
        split.addWidget(res)

        self.queue = QTableWidget(0, 6)
        self.queue.setHorizontalHeaderLabels(
            ["Title", "Status", "Download", "Compress", "Speed", "Time Remaining"]
        )
        self.queue.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        split.addWidget(self.queue)
        split.setSizes([500, 200])
        root.addWidget(split, 1)

        # Download bar
        bar = QHBoxLayout()
        self.dest = QLineEdit(
            self.settings.value("destination", str(Path.home() / "Downloads" / "LowerFloor"))
        )
        browse = QToolButton(text="…")
        browse.clicked.connect(self._pick_dest)
        self.conc = QSpinBox(minimum=1, maximum=8, value=self.downloads.max_concurrent)
        self.conc.valueChanged.connect(self._set_concurrency)
        self.quality = QComboBox()
        self.quality.addItems(QUALITY_PREFS)
        self.quality.setCurrentText(self.settings.value("quality", QUALITY_PREFS[0]))
        self.quality.currentTextChanged.connect(lambda q: self.settings.setValue("quality", q))
        self.compress = QCheckBox("Compress files after downloading")
        self.compress.setToolTip(
            "Re-encode each finished download with x265 (see Encoding options),\n"
            "keeping resolution, frame rate and audio. One file is compressed at a time."
        )
        self.compress.toggled.connect(self._set_compress)
        self.dl_btn = QPushButton("Download selected")
        self.dl_btn.clicked.connect(self._download_selected)
        for w in (QLabel("Save to"), self.dest, browse, QLabel("Simultaneous"), self.conc,
                  QLabel("Quality"), self.quality, self.compress, self.dl_btn):
            bar.addWidget(w)
        root.addLayout(bar)
        self.enc_options = EncodingOptions(self.settings)
        root.addWidget(self.enc_options)
        self.enc_options.setEnabled(False)
        self.compress.setChecked(self.settings.value("compress", "false") == "true")

        self.setCentralWidget(central)
        self._update_paging()

    # -- auth -------------------------------------------------------------
    def _sign_in(self) -> None:
        user, ok = QInputDialog.getText(self, "Sign in", "Username or email:",
                                        text=self.settings.value("username", ""))
        if not ok or not user:
            return
        saved = auth.load_password(self.site.name, user) or ""
        pw, ok = QInputDialog.getText(self, "Sign in", "Password:", QLineEdit.Password, saved)
        if not ok:
            return

        def done(_):
            self.settings.setValue("username", user)
            if QMessageBox.question(self, "Remember", "Save password in the system keyring?") \
                    == QMessageBox.Yes:
                auth.save_password(self.site.name, user, pw)
            self._set_status(f"Signed in as {user}")
            self._load_lists()

        self._bg(lambda: self.site.login(user, pw), done)

    def _import_browser(self, browser: str) -> None:
        domain = getattr(self.site, "cookie_domain", "")

        def load():
            jar = auth.cookies_from_browser(browser, domain)
            self.site.use_cookies(jar)
            return len(list(jar))

        def done(n):
            state = "signed in" if self.site.is_logged_in() else "no login cookie found"
            self._set_status(f"Loaded {n} cookies from {browser} ({state})")
            self._load_lists()

        self._bg(load, done)

    def _import_cookie_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "cookies.txt", "", "Cookies (*.txt)")
        if not path:
            return
        jar = auth.cookies_from_file(path, getattr(self.site, "cookie_domain", None))
        self.site.use_cookies(jar)
        state = "signed in" if self.site.is_logged_in() else "no login cookie found"
        self._set_status(f"Loaded {len(list(jar))} cookies from file ({state})")
        self._load_lists()

    # -- channel / tag lists ------------------------------------------------
    def _load_lists(self) -> None:
        """Fetch the site's channel and tag lists for the dropdowns (in the background)."""
        if not self.site.is_logged_in():
            return
        site = self.site

        def fetch():
            return site.channels(), site.tags()

        def done(result):
            channels, tags = result
            if channels or tags:
                self._apply_lists(channels, tags)
                lists.save(site.name, channels, tags, self._lists_cache_dir)

        def failed(msg: str):
            # Not fatal: the fields still take typed text.
            self._set_status(f"Couldn't load the channel and tag lists: {msg}")

        self._tasks.append(run_async(fetch, done, failed))

    def _apply_lists(self, channels, tags) -> None:
        self.q_channel.set_choices(channels)
        self.q_tags.set_choices(tags)

    # -- search -----------------------------------------------------------
    def _search(self, page: int) -> None:
        """Start a new search; results replace the list."""
        tags, other_words = self.q_tags.values()  # unknown tags become search words
        self._query = SearchQuery(
            text=" ".join(other_words),
            channel=self.q_channel.value(),
            performer=self.q_performer.text().strip() or None,
            tags=tags,
            date_from=self.d_from.date().toPython() if self.use_dates.isChecked() else None,
            date_to=self.d_to.date().toPython() if self.use_dates.isChecked() else None,
            page=max(1, page),
        )
        self._keep_loading = False
        self._seen_ids = set()
        self.results.set_videos([])
        self._page = None
        self._fetch(self._query)

    def _load_more(self, keep_going: bool) -> None:
        """Fetch the next page and add it below the current results."""
        if not (self._page and self._page.has_more):
            return
        self._keep_loading = keep_going
        self._query = replace(self._query, page=self._page.page + 1)
        self._fetch(self._query)

    def _stop_loading(self) -> None:
        self._keep_loading = False
        self._set_status("Stopping after this page…")

    def _fetch(self, q: SearchQuery) -> None:
        self._set_busy(True)
        self._set_status(f"Loading page {q.page}…")

        def done(page: SearchPage):
            self._page = page
            added = self.results.append_videos(page.videos)
            # Past the real last page the site keeps serving shoots we already
            # have, so a page with nothing new means we've reached the end.
            raw = set(page.raw_ids or (v.id for v in page.videos))
            if q.page > 1 and not (raw - self._seen_ids):
                page = replace(page, last_page=True)
                self._page = page
            self._seen_ids |= raw
            total = self.results.rowCount()
            if page.note:
                self._keep_loading = False
                box = QMessageBox(QMessageBox.Information, "Search", page.note, parent=self)
                box.setTextInteractionFlags(Qt.TextSelectableByMouse)
                box.exec()
            if self._keep_loading and page.has_more and q.page < MAX_PAGES:
                self._set_status(f"Loaded page {page.page}: {total} videos so far…")
                self._load_more(keep_going=True)
                return
            self._keep_loading = False
            self._set_busy(False)
            end = "" if page.has_more else " (all pages loaded)"
            self._set_status(f"{total} videos listed, {added} from page {page.page}{end}")

        def failed():
            self._keep_loading = False
            self._set_busy(False)

        self._bg(lambda: self.site.search(q), done, failed)

    def _set_busy(self, busy: bool) -> None:
        self.search_btn.setEnabled(not busy)
        more = bool(not busy and self._page and self._page.has_more)
        self.more_btn.setEnabled(more)
        self.all_btn.setEnabled(more)
        self.stop_btn.setEnabled(busy and self._keep_loading)
        p = self._page
        if p:
            total = f" of {p.total_pages}" if p.total_pages else ""
            self.page_lbl.setText(f"Page {p.page}{total}")

    def _update_paging(self) -> None:
        self._set_busy(False)

    # -- downloads --------------------------------------------------------
    def _pick_dest(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Download folder", self.dest.text())
        if d:
            self.dest.setText(d)

    def _set_concurrency(self, n: int) -> None:
        self.downloads.max_concurrent = n
        self.settings.setValue("max_concurrent", n)

    def _set_compress(self, on: bool) -> None:
        if on:
            if self._encode_tools is None:
                self._encode_tools = encode.find_tools()
            if self._encode_tools is None:
                self.compress.setChecked(False)
                QMessageBox.information(self, "Compression unavailable", encode.MISSING_TOOLS_HELP)
                return
            self.downloads.post_process = encode.make_post_process(
                self._encode_tools, self.enc_options.settings
            )
        else:
            self.downloads.post_process = None
        # The options only matter when compressing, so grey them out otherwise.
        self.enc_options.setEnabled(on)
        self.settings.setValue("compress", "true" if on else "false")

    def _download_selected(self) -> None:
        videos = self.results.checked_videos()
        if not videos:
            self._set_status("Tick some videos first")
            return
        dest = Path(self.dest.text()).expanduser()
        self.settings.setValue("destination", str(dest))

        pref = self.quality.currentText()

        def resolve():
            # Fetches each shoot page in turn (paced by the site's rate limiter).
            picked = (pick_option(self.site.download_options(v), pref) for v in videos)
            return [o for o in picked if o]

        def done(options):
            for opt in options:
                self.downloads.enqueue(opt, dest)
            self._set_status(f"Queued {len(options)} downloads")

        self._set_status("Finding download links…")
        self._bg(resolve, done)

    def _on_job_update(self, job: Job) -> None:
        row = self._job_rows.get(job.id)
        if row is None:
            row = self.queue.rowCount()
            self.queue.insertRow(row)
            self._job_rows[job.id] = row
            self.queue.setItem(row, 0, QTableWidgetItem(job.target.name))
            bar = QProgressBar()
            bar.setRange(0, 10_000)
            bar.setValue(0)
            bar.setFormat("0.00%")
            self.queue.setCellWidget(row, 2, bar)
            self.queue.setCellWidget(row, 3, EncodeProgressBar())
        status = job.state.value + (f": {job.error}" if job.error else "")
        self.queue.setItem(row, 1, QTableWidgetItem(status))
        bar: QProgressBar = self.queue.cellWidget(row, 2)
        done = job.state in (State.DONE, State.SKIPPED, State.WAITING_ENCODE, State.ENCODING)
        fraction = min(job.received / job.total, 1.0) if job.total else (1.0 if done else None)
        if fraction is not None:
            bar.setValue(int(10_000 * fraction))
            bar.setFormat(f"{fraction:.2%}")
        elif job.state is State.RUNNING:
            bar.setFormat(f"{job.received / 1e6:,.1f} MB")  # size not known
        enc: EncodeProgressBar = self.queue.cellWidget(row, 3)
        enc.set_state(job.encode_progress, job.encode_pass, job.encode_passes)

        speed = remaining = ""
        if job.state is State.RUNNING:
            speed = f"{job.speed / 1e6:.2f} MB/s" if job.speed is not None else "…"
            remaining = format_duration(job.eta) if job.total else ""
            remaining = remaining or ("Estimating…" if job.total else "")
        elif job.state is State.ENCODING:
            speed = f"{job.encode_fps:.1f} fps" if job.encode_fps else "…"
            remaining = format_duration(job.eta) or "Estimating…"
        for col, text in ((4, speed), (5, remaining)):
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.queue.setItem(row, col, item)

    # -- helpers ----------------------------------------------------------
    def _bg(self, fn, on_done, on_fail_extra=None) -> None:
        def fail(msg: str):
            if on_fail_extra:
                on_fail_extra()
            self._set_status("Error")
            QMessageBox.warning(self, "Error", msg)

        task = run_async(fn, on_done, fail)
        self._tasks.append(task)
        task.signals.done.connect(lambda *_: self._tasks.remove(task))
        task.signals.failed.connect(lambda *_: self._tasks.remove(task))

    def _set_status(self, text: str) -> None:
        self.statusBar().showMessage(text)
