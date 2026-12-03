from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from ..core.models import Video

_ROOT = QModelIndex()

COLUMNS = ["", "Title", "Channel", "Date", "Performers", "Tags"]


class ResultsModel(QAbstractTableModel):
    """Search results with a checkbox in column 0."""

    def __init__(self) -> None:
        super().__init__()
        self._videos: list[Video] = []
        self._checked: set[str] = set()

    def set_videos(self, videos: list[Video]) -> None:
        self.beginResetModel()
        self._videos = list(videos)
        self._checked.clear()
        self.endResetModel()

    def append_videos(self, videos: list[Video]) -> int:
        """Add videos not already listed, keeping existing checkmarks. Returns how many."""
        known = {v.id for v in self._videos}
        new = [v for v in videos if v.id not in known]
        if new:
            start = len(self._videos)
            self.beginInsertRows(_ROOT, start, start + len(new) - 1)
            self._videos.extend(new)
            self.endInsertRows()
        return len(new)

    def checked_videos(self) -> list[Video]:
        return [v for v in self._videos if v.id in self._checked]

    def set_all(self, checked: bool) -> None:
        self._checked = {v.id for v in self._videos} if checked else set()
        if self._videos:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._videos) - 1, 0))

    # Qt model API
    def rowCount(self, parent=_ROOT) -> int:
        return 0 if parent.isValid() else len(self._videos)

    def columnCount(self, parent=_ROOT) -> int:
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        v = self._videos[index.row()]
        col = index.column()
        if col == 0 and role == Qt.CheckStateRole:
            return Qt.Checked if v.id in self._checked else Qt.Unchecked
        if role == Qt.DisplayRole:
            return {
                1: v.title,
                2: v.channel,
                3: v.released.isoformat() if v.released else "",
                4: ", ".join(v.performers),
                5: ", ".join(v.tags),
            }.get(col)
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if index.column() == 0 and role == Qt.CheckStateRole:
            vid = self._videos[index.row()].id
            if Qt.CheckState(value) == Qt.Checked:
                self._checked.add(vid)
            else:
                self._checked.discard(vid)
            self.dataChanged.emit(index, index, [role])
            return True
        return False

    def flags(self, index):
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == 0:
            f |= Qt.ItemIsUserCheckable
        return f
