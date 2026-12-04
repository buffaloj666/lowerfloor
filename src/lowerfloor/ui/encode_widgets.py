"""Widgets for the optional compression step."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSettings, Qt
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QWidget,
)

from ..core.encode import MODE_LABELS, PRESETS, EncodeSettings, Mode

PASS1_COLOR = QColor("#4a90d9")  # blue
PASS2_COLOR = QColor("#3bb273")  # green, drawn over pass 1


def set_pass_colors(pass1: QColor, pass2: QColor) -> None:
    """Used by the theme so the Compress bar matches it."""
    global PASS1_COLOR, PASS2_COLOR
    PASS1_COLOR, PASS2_COLOR = pass1, pass2


class EncodeProgressBar(QWidget):
    """Progress for the compress step.

    Single pass: one bar. Two-pass: pass 1 fills in blue, then pass 2 fills in
    green on top of it, so you can see both at a glance.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.pass1 = 0.0
        self.pass2 = 0.0
        self.passes = 1
        self.active = False
        self.setMinimumHeight(18)

    def set_state(self, progress: float | None, pass_no: int = 1, passes: int = 1) -> None:
        self.active = progress is not None
        self.passes = passes
        p = progress or 0.0
        if passes == 2 and pass_no == 2:
            self.pass1, self.pass2 = 1.0, p
        else:
            self.pass1, self.pass2 = p, 0.0
        self.update()

    @property
    def text(self) -> str:
        if not self.active:
            return "—"
        if self.passes == 2:
            current = 2 if self.pass1 >= 1.0 and self.pass2 > 0 else 1
            share = self.pass2 if current == 2 else self.pass1
            return f"Pass {current}/2 · {share:.2%}"
        return f"{self.pass1:.2%}"

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 2, -1, -2)
        pal = self.palette()
        p.setPen(pal.color(QPalette.Mid))
        p.setBrush(pal.color(QPalette.Base))
        p.drawRoundedRect(r, 3, 3)
        p.setPen(Qt.NoPen)
        for share, color in ((self.pass1, PASS1_COLOR), (self.pass2, PASS2_COLOR)):
            if share > 0:
                p.setBrush(color)
                fill = QRectF(r.x(), r.y(), r.width() * min(share, 1.0), r.height())
                p.drawRoundedRect(fill, 3, 3)
        p.setPen(pal.color(QPalette.Text))
        p.drawText(r, Qt.AlignCenter, self.text)
        p.end()


def format_duration(seconds: float | None) -> str:
    """'4:05' or '1:02:03'."""
    if seconds is None:
        return ""
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


class EncodingOptions(QGroupBox):
    """Preset, encode type and its settings. Saved between runs."""

    def __init__(self, settings: QSettings, parent: QWidget | None = None) -> None:
        super().__init__("Encoding options", parent)
        self._store = settings
        d = EncodeSettings()

        self.preset = QComboBox()
        self.preset.addItems([p.capitalize() for p in PRESETS])
        self.preset.setToolTip("Slower presets give smaller or better files, but take longer.")

        self.mode = QComboBox()
        for key in (Mode.VBR_RATIO, Mode.VBR, Mode.CRF):
            self.mode.addItem(MODE_LABELS[key], key)

        self.ratio = QSpinBox(minimum=5, maximum=100, suffix=" %")
        self.ratio.setToolTip("Target video bitrate as a percentage of the original file's.")
        self.bitrate = QSpinBox(minimum=100, maximum=200_000, singleStep=500, suffix=" kb/s")
        self.bitrate.setToolTip("Target video bitrate.")
        self.crf = QDoubleSpinBox(minimum=0, maximum=51, singleStep=1, decimals=1)
        self.crf.setToolTip("Quality: lower is better and larger. x265's default is 28.")
        self.two_pass = QCheckBox("Two-pass encoding")
        self.two_pass.setToolTip("Better quality at the same bitrate; takes about twice as long.")
        self.turbo = QCheckBox("Turbo first pass")
        self.turbo.setToolTip(
            "Runs the first pass with faster settings, so two-pass takes much less "
            "time. The second pass still uses the preset above. Quality is "
            "usually about the same."
        )

        self._rows: dict[str, tuple[QLabel, QWidget]] = {}
        form = QFormLayout(self)
        form.addRow("Preset", self.preset)
        form.addRow("Encode type", self.mode)
        for key, label, widget in (
            ("ratio", "Bitrate (% of original)", self.ratio),
            ("bitrate", "Bitrate", self.bitrate),
            ("crf", "CRF quality", self.crf),
        ):
            lbl = QLabel(label)
            form.addRow(lbl, widget)
            self._rows[key] = (lbl, widget)
        row = QHBoxLayout()
        row.addWidget(self.two_pass)
        row.addStretch()
        form.addRow("", row)
        turbo_row = QHBoxLayout()
        turbo_row.addSpacing(24)  # indented under "Two-pass encoding"
        turbo_row.addWidget(self.turbo)
        turbo_row.addStretch()
        form.addRow("", turbo_row)

        # Load saved values (defaults: Medium, VBR (Ratio) at 60%).
        st = self._store
        self.preset.setCurrentIndex(PRESETS.index(st.value("enc/preset", d.preset)))
        self.mode.setCurrentIndex(max(0, self.mode.findData(st.value("enc/mode", d.mode))))
        self.ratio.setValue(int(st.value("enc/ratio", round(d.ratio * 100))))
        self.bitrate.setValue(int(st.value("enc/bitrate", d.bitrate_kbps)))
        self.crf.setValue(float(st.value("enc/crf", d.crf)))
        self.two_pass.setChecked(st.value("enc/two_pass", "false") == "true")
        self.turbo.setChecked(st.value("enc/turbo_first_pass", "false") == "true")

        for sig in (self.preset.currentIndexChanged, self.mode.currentIndexChanged,
                    self.ratio.valueChanged, self.bitrate.valueChanged,
                    self.crf.valueChanged, self.two_pass.toggled, self.turbo.toggled):
            sig.connect(self._changed)
        self._update_visibility()

    def settings(self) -> EncodeSettings:
        return EncodeSettings(
            preset=PRESETS[self.preset.currentIndex()],
            mode=self.mode.currentData(),
            ratio=self.ratio.value() / 100,
            bitrate_kbps=self.bitrate.value(),
            crf=self.crf.value(),
            two_pass=self.two_pass.isChecked(),
            turbo_first_pass=self.turbo.isChecked() and self.turbo.isEnabled(),
        )

    def _changed(self, *_) -> None:
        s = self.settings()
        self._store.setValue("enc/preset", s.preset)
        self._store.setValue("enc/mode", s.mode)
        self._store.setValue("enc/ratio", self.ratio.value())
        self._store.setValue("enc/bitrate", s.bitrate_kbps)
        self._store.setValue("enc/crf", s.crf)
        self._store.setValue("enc/two_pass", "true" if s.two_pass else "false")
        self._store.setValue("enc/turbo_first_pass", "true" if self.turbo.isChecked() else "false")
        self._update_visibility()

    def _update_visibility(self) -> None:
        mode = self.mode.currentData()
        shown = {
            "ratio": mode == Mode.VBR_RATIO,
            "bitrate": mode == Mode.VBR,
            "crf": mode == Mode.CRF,
        }
        for key, (lbl, widget) in self._rows.items():
            lbl.setVisible(shown[key])
            widget.setVisible(shown[key])
        self.two_pass.setVisible(mode != Mode.CRF)
        # Only available when two-pass is on.
        self.turbo.setVisible(mode != Mode.CRF)
        self.turbo.setEnabled(mode != Mode.CRF and self.two_pass.isChecked())
