"""Search-field dropdowns for channels and tags.

Both still accept typed text, so searching works before the lists have loaded
(or for a site that doesn't provide them).
"""

from __future__ import annotations

from PySide6.QtCore import QStringListModel, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QCompleter,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.models import Choice

ANY = "Any channel"


def _completer(labels: list[str], parent: QWidget) -> QCompleter:
    c = QCompleter(labels, parent)
    c.setCaseSensitivity(Qt.CaseInsensitive)
    c.setFilterMode(Qt.MatchContains)
    c.setCompletionMode(QCompleter.PopupCompletion)
    return c


class ChannelPicker(QComboBox):
    """Dropdown of channels. Type to filter; any text is accepted."""

    returnPressed = Signal()  # noqa: N815 (matches QLineEdit)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setMaxVisibleItems(20)
        self.lineEdit().setPlaceholderText("Channel / series")
        self.lineEdit().returnPressed.connect(self.returnPressed)
        self.set_choices([])

    def set_choices(self, choices: list[Choice]) -> None:
        text = self.currentText()
        self.blockSignals(True)
        self.clear()
        self.addItem(ANY, None)
        for c in choices:
            self.addItem(c.label, c.value)
        self.setCompleter(_completer([c.label for c in choices], self))
        self.setEditText("" if text == ANY else text)
        self.blockSignals(False)

    def value(self) -> str | None:
        """The site's value for the chosen channel, or the typed text, or None."""
        text = self.currentText().strip()
        if not text or text == ANY:
            return None
        i = self.findText(text, Qt.MatchFixedString)  # case-insensitive
        return (self.itemData(i) if i > 0 else None) or text


class _TagPopup(QFrame):
    def __init__(self, picker: TagPicker) -> None:
        super().__init__(picker, Qt.Popup)
        self.setFrameShape(QFrame.StyledPanel)
        self.picker = picker
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.filter = QLineEdit(placeholderText="Filter tags…")
        self.filter.setClearButtonEnabled(True)
        self.list = QListWidget()
        lay.addWidget(self.filter)
        lay.addWidget(self.list)
        self.filter.textChanged.connect(self._apply_filter)
        self.list.itemChanged.connect(lambda _: picker._sync_from_popup())
        self.list.itemActivated.connect(self._toggle)

    def _toggle(self, item: QListWidgetItem) -> None:
        item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def _apply_filter(self, text: str) -> None:
        t = text.strip().lower()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(bool(t) and t not in item.text().lower())


class TagPicker(QWidget):
    """Tags as comma-separated text, with a dropdown of checkable tags."""

    returnPressed = Signal()  # noqa: N815 (matches QLineEdit)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._choices: list[Choice] = []
        self.edit = QLineEdit(placeholderText="Comma-separated tags")
        self.edit.setClearButtonEnabled(True)
        self.edit.returnPressed.connect(self.returnPressed)
        self.button = QToolButton(text="▾")
        self.button.setToolTip("Choose tags")
        self.button.clicked.connect(self.show_popup)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(self.edit)
        lay.addWidget(self.button)
        self.popup = _TagPopup(self)
        self._model = QStringListModel(self)
        self._completer = _completer([], self)
        self._completer.setModel(self._model)
        self._completer.setWidget(self.edit)
        self._completer.activated.connect(self._complete_last)
        self.edit.textEdited.connect(self._suggest)
        self.set_choices([])

    # -- choices ------------------------------------------------------------
    def set_choices(self, choices: list[Choice]) -> None:
        self._choices = list(choices)
        self._model.setStringList([c.label for c in choices])
        self.button.setEnabled(bool(choices))
        self.button.setToolTip("Choose tags" if choices else "Sign in to load the tag list")

    def labels(self) -> list[str]:
        return [t.strip() for t in self.edit.text().split(",") if t.strip()]

    def values(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """(site values of known tags, typed words that aren't in the list)."""
        by_label = {c.label.lower(): c.value for c in self._choices}
        by_value = {c.value.lower(): c.value for c in self._choices}
        known, other = [], []
        for t in self.labels():
            v = by_label.get(t.lower()) or by_value.get(t.lower())
            (known if v else other).append(v or t)
        return tuple(dict.fromkeys(known)), tuple(other)

    # -- popup --------------------------------------------------------------
    def show_popup(self) -> None:
        chosen = {t.lower() for t in self.labels()}
        lst = self.popup.list
        lst.blockSignals(True)
        lst.clear()
        for c in self._choices:
            item = QListWidgetItem(c.label)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if c.label.lower() in chosen else Qt.Unchecked)
            lst.addItem(item)
        lst.blockSignals(False)
        self.popup.filter.clear()
        width = min(max(self.width(), 280), 360)
        self.popup.resize(width, 360)
        self.popup.move(self.mapToGlobal(self.rect().bottomLeft()))
        self.popup.show()
        self.popup.filter.setFocus()

    def _sync_from_popup(self) -> None:
        lst = self.popup.list
        in_list = {c.label.lower() for c in self._choices}
        checked = [
            lst.item(i).text() for i in range(lst.count())
            if lst.item(i).checkState() == Qt.Checked
        ]
        typed = [t for t in self.labels() if t.lower() not in in_list]
        self.edit.setText(", ".join(checked + typed))

    # -- completion of the tag being typed -----------------------------------
    def _suggest(self, text: str) -> None:
        last = text.rsplit(",", 1)[-1].strip()
        if not last or not self._choices:
            self._completer.popup().hide()
            return
        self._completer.setCompletionPrefix(last)
        self._completer.complete()

    def _complete_last(self, label: str) -> None:
        parts = self.edit.text().rsplit(",", 1)
        head = parts[0] + ", " if len(parts) == 2 else ""
        self.edit.setText(head + label + ", ")
