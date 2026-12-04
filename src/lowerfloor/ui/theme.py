"""Material-style look: a violet theme in light and dark, plus "follow the system".

The whole look is one Qt stylesheet filled in from a small set of colours, so
another accent or palette only needs a new entry in PALETTES.
"""

from __future__ import annotations

from pathlib import Path
from string import Template

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

from . import encode_widgets

MODES = ("system", "light", "dark")
MODE_LABELS = {"system": "System", "light": "Light", "dark": "Dark"}

PALETTES: dict[str, dict[str, str]] = {
    "dark": dict(
        bg="#141218", surface="#1d1b20", surface_alt="#211f26", surface_hi="#2b2930",
        field="#211f26", on_surface="#e6e0e9", on_surface_var="#cac4d0",
        outline="#5a5560", outline_var="#36343b",
        primary="#d0bcff", on_primary="#381e72",
        primary_container="#4f378b", on_primary_container="#eaddff",
        tonal="#4a4458", on_tonal="#e8def8", tonal_hover="#574f66",
        track="#36343b", bar="#7c5fd0", bar_text="#ffffff",
        disabled="#6f6a75", disabled_bg="#26242b", check_color="#381e72",
        pass1="#4f378b", pass2="#7c5fd0",
    ),
    "light": dict(
        bg="#fef7ff", surface="#ffffff", surface_alt="#faf5fc", surface_hi="#f3edf7",
        field="#ffffff", on_surface="#1d1b20", on_surface_var="#49454f",
        outline="#cac4d0", outline_var="#e7e0ec",
        primary="#6750a4", on_primary="#ffffff",
        primary_container="#eaddff", on_primary_container="#21005d",
        tonal="#e8def8", on_tonal="#1d192b", tonal_hover="#ddd2f0",
        track="#e7e0ec", bar="#b69df8", bar_text="#21005d",
        disabled="#a59fae", disabled_bg="#f1ecf4", check_color="#ffffff",
        pass1="#d0bcff", pass2="#9a7ff0",
    ),
}

_ICONS = {
    "check": '<path d="M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z" fill="$check_color"/>',
    "arrow": '<path d="M7 10l5 5 5-5z" fill="$on_surface_var"/>',
    "up": '<path d="M7 14l5-5 5 5z" fill="$on_surface_var"/>',
}

QSS = Template(r"""* { font-family: "Inter", "Noto Sans", "Roboto", sans-serif; font-size: 13px; }
QMainWindow, QWidget { background: $bg; color: $on_surface; }
QMenuBar { background: $bg; padding: 4px 8px; }
QMenuBar::item { padding: 6px 12px; border-radius: 8px; }
QMenuBar::item:selected { background: $surface_hi; }
QMenu { background: $surface_hi; border: 1px solid $outline_var; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 8px 18px; border-radius: 6px; }
QMenu::item:selected { background: $primary_container; color: $on_primary_container; }
QStatusBar { background: $surface; color: $on_surface_var; border-top: 1px solid $outline_var; }
QStatusBar QLabel { background: transparent; }

QGroupBox { background: $surface; border: 1px solid $outline_var; border-radius: 16px;
            margin-top: 14px; padding: 14px 12px 8px 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 18px; top: 6px; padding: 0 4px;
                   color: $primary; background: transparent; }
QGroupBox:disabled { color: $disabled; }
QGroupBox QWidget, QGroupBox QLabel, QGroupBox QCheckBox { background: transparent; }
QLabel { background: transparent; color: $on_surface_var; }

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {
  background: $field; border: 1px solid $outline; border-radius: 10px;
  padding: 4px 10px; min-height: 20px; color: $on_surface;
  selection-background-color: $primary; selection-color: $on_primary; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus {
  border: 2px solid $primary; padding: 3px 9px; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
  color: $disabled; border-color: $outline_var; background: transparent; }
QComboBox::drop-down, QDateEdit::drop-down { border: none; width: 26px; }
QComboBox::down-arrow, QDateEdit::down-arrow { image: url($arrow); width: 16px; height: 16px; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url($up); width: 9px; height: 9px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url($arrow); width: 9px; height: 9px; }
QComboBox QAbstractItemView { background: $surface_hi; border: 1px solid $outline_var;
  border-radius: 10px; padding: 4px; selection-background-color: $primary_container;
  selection-color: $on_primary_container; outline: 0; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button,
QDoubleSpinBox::down-button { border: none; width: 18px; background: transparent; }

QPushButton { background: $tonal; color: $on_tonal; border: none; border-radius: 14px;
              padding: 6px 16px; min-height: 18px; font-weight: 600; }
QPushButton:hover { background: $tonal_hover; }
QPushButton:pressed { background: $primary_container; }
QPushButton:default, QPushButton#primary { background: $primary; color: $on_primary; }
QPushButton:disabled { background: $disabled_bg; color: $disabled; }
QToolButton { background: $tonal; color: $on_tonal; border: none; border-radius: 10px;
              padding: 6px 10px; }
QToolButton:disabled { background: $disabled_bg; color: $disabled; }

QCheckBox { spacing: 8px; background: transparent; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 5px;
                       border: 2px solid $on_surface_var; background: transparent; }
QCheckBox::indicator:checked { background: $primary; border-color: $primary;
                               image: url($check); }

QTableView, QTableWidget { background: $surface; alternate-background-color: $surface_alt;
  border: 1px solid $outline_var; border-radius: 14px; gridline-color: transparent;
  selection-background-color: $primary_container; selection-color: $on_primary_container; }
QTableView::item, QTableWidget::item { padding: 4px 8px; border-bottom: 1px solid $outline_var; }
QTableView::indicator { width: 16px; height: 16px; border-radius: 4px;
                        border: 2px solid $on_surface_var; }
QTableView::indicator:checked { background: $primary; border-color: $primary; image: url($check); }
QHeaderView { background: transparent; }
QHeaderView::section { background: $surface_hi; color: $on_surface_var; border: none;
  border-bottom: 1px solid $outline_var; padding: 8px 10px; font-weight: 600; }
QTableCornerButton::section { background: $surface_hi; border: none; }

QProgressBar { background: $track; border: none; border-radius: 9px; text-align: center;
               color: $bar_text; min-height: 18px; font-weight: 600; }
QProgressBar::chunk { background: $bar; border-radius: 9px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 4px; }
QScrollBar::handle:vertical { background: $outline; border-radius: 3px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 4px; }
QScrollBar::handle:horizontal { background: $outline; border-radius: 3px; min-width: 30px; }
QSplitter::handle { background: transparent; height: 8px; }
""")


def system_is_dark(app: QGuiApplication | None = None) -> bool:
    app = app or QGuiApplication.instance()
    scheme = app.styleHints().colorScheme()
    if scheme == Qt.ColorScheme.Dark:
        return True
    if scheme == Qt.ColorScheme.Light:
        return False
    # Unknown (some desktops): judge by the platform's window colour.
    return app.palette().color(QPalette.Window).lightness() < 128


def resolve(mode: str, app: QGuiApplication | None = None) -> str:
    """'system' -> 'light' or 'dark'."""
    if mode == "system":
        return "dark" if system_is_dark(app) else "light"
    return mode if mode in PALETTES else "light"


def _icon_dir() -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir("lowerfloor")) / "theme"


def stylesheet(variant: str, icon_dir: Path | None = None) -> str:
    colors = PALETTES[variant]
    icon_dir = icon_dir or _icon_dir()
    icon_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, body in _ICONS.items():
        p = icon_dir / f"{variant}-{name}.svg"
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
               + Template(body).substitute(colors) + "</svg>")
        if not p.exists() or p.read_text() != svg:
            p.write_text(svg)
        paths[name] = p.as_posix()  # forward slashes work in QSS on Windows too
    return QSS.substitute(colors, **paths)


def apply(app: QApplication, mode: str) -> str:
    """Apply the theme for `mode` (system/light/dark). Returns 'light' or 'dark'."""
    variant = resolve(mode, app)
    c = PALETTES[variant]
    if app.style().name().lower() != "fusion":
        app.setStyle("Fusion")  # draws consistently under a stylesheet everywhere
    pal = QPalette()
    for role, key in (
        (QPalette.Window, "bg"), (QPalette.WindowText, "on_surface"),
        (QPalette.Base, "field"), (QPalette.AlternateBase, "surface_alt"),
        (QPalette.Text, "on_surface"), (QPalette.Button, "tonal"),
        (QPalette.ButtonText, "on_tonal"), (QPalette.Highlight, "primary"),
        (QPalette.HighlightedText, "on_primary"), (QPalette.Mid, "outline_var"),
        (QPalette.PlaceholderText, "on_surface_var"), (QPalette.ToolTipBase, "surface_hi"),
        (QPalette.ToolTipText, "on_surface"),
    ):
        pal.setColor(role, QColor(c[key]))
    app.setPalette(pal)
    encode_widgets.set_pass_colors(QColor(c["pass1"]), QColor(c["pass2"]))
    app.setStyleSheet(stylesheet(variant))
    return variant
