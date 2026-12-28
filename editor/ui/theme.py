# SPDX-License-Identifier: GPL-3.0-or-later
"""Dark / light themes (Fusion style + palette + stylesheet)."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from ..env import DATA_DIR

DARK = {
    "bg": "#121318",
    "panel": "#181a21",
    "surface": "#1e2029",
    "surface2": "#262935",
    "hover": "#2c3040",
    "border": "#30344a",
    "text": "#e7e8ef",
    "muted": "#9298ad",
    "faint": "#636a82",
    "accent": "#8f7cff",
    "accent_hover": "#a596ff",
    "accent_text": "#ffffff",
    "accent_soft": "#2f2a55",
    "success": "#4ade80",
    "warning": "#fbbf24",
    "danger": "#f87171",
    "info": "#60a5fa",
    "input": "#14161c",
    "selection": "#3a3170",
}

LIGHT = {
    "bg": "#f3f4f8",
    "panel": "#eceef4",
    "surface": "#ffffff",
    "surface2": "#f2f3f8",
    "hover": "#e7e9f2",
    "border": "#d6d9e4",
    "text": "#1b1e2b",
    "muted": "#5b6178",
    "faint": "#8a90a6",
    "accent": "#6a55f0",
    "accent_hover": "#5944e0",
    "accent_text": "#ffffff",
    "accent_soft": "#e7e3ff",
    "success": "#16a34a",
    "warning": "#b7791f",
    "danger": "#dc2626",
    "info": "#2563eb",
    "input": "#ffffff",
    "selection": "#d9d2ff",
}

STATUS_COLORS = {"vanilla": "faint", "modded": "warning", "new": "success", "dirty": "info", "error": "danger"}

_current = dict(DARK)


def color(name: str) -> str:
    return _current[name]


def qcolor(name: str) -> QColor:
    return QColor(_current[name])


STYLE = """
* {{ outline: 0; }}
QWidget {{ color: {text}; font-size: 10pt; }}
QMainWindow, QDialog {{ background: {bg}; }}
QToolTip {{ background: {surface2}; color: {text}; border: 1px solid {border}; padding: 6px 8px; border-radius: 6px; }}

#Sidebar, #ListPane {{ background: {panel}; }}
#EditorPane {{ background: {bg}; }}
#TopBar {{ background: {panel}; border-bottom: 1px solid {border}; }}
#AppTitle {{ font-size: 13pt; font-weight: 600; }}
#AppTitle[accent="true"] {{ color: {accent}; }}

QSplitter::handle {{ background: {border}; }}
QSplitter::handle:horizontal {{ width: 1px; }}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {input}; border: 1px solid {border}; border-radius: 6px; padding: 4px 8px;
    selection-background-color: {selection}; selection-color: {text};
}}
QLineEdit:hover, QPlainTextEdit:hover, QComboBox:hover {{ border-color: {faint}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {{ border-color: {accent}; }}
QLineEdit[invalid="true"], QComboBox[invalid="true"] {{ border-color: {danger}; }}
QLineEdit[changed="true"], QComboBox[changed="true"], QPlainTextEdit[changed="true"] {{ border-color: {warning}; }}
QLineEdit:read-only {{ color: {muted}; background: {surface2}; }}
QComboBox {{ padding-right: 22px; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: url({icons}/chevron-{name}.svg); width: 10px; height: 6px; margin-right: 8px; }}
QComboBox QAbstractItemView {{ background: {surface}; border: 1px solid {border}; selection-background-color: {selection}; padding: 2px; }}

QPushButton, QToolButton {{
    background: {surface2}; border: 1px solid {border}; border-radius: 6px; padding: 5px 12px;
}}
QPushButton:hover, QToolButton:hover {{ background: {hover}; border-color: {faint}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {border}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {faint}; background: {surface}; border-color: {surface2}; }}
QPushButton[kind="primary"] {{ background: {accent}; color: {accent_text}; border-color: {accent}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {accent_hover}; border-color: {accent_hover}; }}
QPushButton[kind="primary"]:disabled {{ background: {accent_soft}; color: {muted}; border-color: {accent_soft}; }}
QPushButton[kind="danger"]:hover {{ border-color: {danger}; color: {danger}; }}
QToolButton[kind="flat"], QPushButton[kind="flat"] {{ background: transparent; border: 1px solid transparent; padding: 2px 6px; color: {muted}; }}
QToolButton[kind="flat"]:hover, QPushButton[kind="flat"]:hover {{ background: {hover}; color: {text}; }}
QPushButton[kind="flat"]:checked {{ background: {accent_soft}; color: {accent}; border-color: {accent}; }}
QToolButton[kind="icon"] {{ background: transparent; border: none; padding: 2px; color: {muted}; font-size: 11pt; min-width: 20px; }}
QToolButton[kind="icon"]:hover {{ color: {text}; background: {hover}; border-radius: 4px; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QTreeView, QTableView, QListView, QTreeWidget, QListWidget {{
    background: transparent; border: none; alternate-background-color: {surface};
    selection-background-color: {selection}; selection-color: {text};
}}
QTreeView::item, QListView::item {{ padding: 4px 6px; border-radius: 5px; }}
QTreeView::item:hover, QListView::item:hover, QTableView::item:hover {{ background: {hover}; }}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {{ background: {selection}; color: {text}; }}
QTreeView::branch {{ background: transparent; }}
QTableView {{ gridline-color: transparent; }}
QTableView::item {{ padding: 0 6px; border: none; }}
QHeaderView::section {{
    background: {panel}; color: {muted}; border: none; border-bottom: 1px solid {border};
    padding: 5px 6px; font-size: 9pt; font-weight: 600;
}}
QHeaderView {{ background: {panel}; }}

QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle {{ background: {border}; border-radius: 4px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: {faint}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

QTabWidget::pane {{ border: none; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{
    background: transparent; color: {muted}; padding: 7px 14px; border: none;
    border-bottom: 2px solid transparent; margin-right: 2px; font-weight: 600;
}}
QTabBar::tab:hover {{ color: {text}; }}
QTabBar::tab:selected {{ color: {text}; border-bottom: 2px solid {accent}; }}

QCheckBox {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {faint}; background: {input}; }}
QCheckBox::indicator:hover {{ border-color: {accent}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; image: url({icons}/check-{name}.svg); }}
QCheckBox::indicator:indeterminate {{ background: {warning}; border-color: {warning}; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 8px; border: 1px solid {faint}; background: {input}; }}
QRadioButton::indicator:hover {{ border-color: {accent}; }}
QRadioButton::indicator:checked {{ width: 6px; height: 6px; border: 5px solid {accent}; background: {input}; }}

QMenu {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {selection}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 6px; }}
QStatusBar {{ background: {panel}; color: {muted}; border-top: 1px solid {border}; }}
QStatusBar::item {{ border: none; }}

#Card {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; }}
#SubCard {{ background: {surface2}; border: 1px solid {border}; border-radius: 8px; }}
#EffectCard {{ background: {surface2}; border: 1px solid {border}; border-left: 3px solid {accent}; border-radius: 8px; }}
#CardTitle {{ font-size: 10.5pt; font-weight: 700; }}
#CardHeader {{ background: transparent; border: none; text-align: left; padding: 2px 0; font-size: 10.5pt; font-weight: 700; }}
#CardHeader:hover {{ color: {accent}; background: transparent; }}
#FieldLabel {{ color: {muted}; }}
#FieldLabel[changed="true"] {{ color: {warning}; }}
#Muted {{ color: {muted}; }}
#Faint {{ color: {faint}; font-size: 9pt; }}
#Hint {{ color: {muted}; font-size: 9pt; }}
#RecordTitle {{ font-size: 17pt; font-weight: 700; }}
#RecordSub {{ color: {muted}; font-family: Consolas, "Cascadia Mono", monospace; }}
#Mono {{ font-family: Consolas, "Cascadia Mono", monospace; }}
#SectionLabel {{ color: {faint}; font-size: 8.5pt; font-weight: 700; letter-spacing: 1px; }}
#Banner {{ background: {surface2}; border: 1px solid {border}; border-radius: 8px; padding: 6px 10px; }}
#Banner[level="error"] {{ border-color: {danger}; }}
#Banner[level="error"] QLabel {{ color: {danger}; }}
#Banner[level="warning"] QLabel {{ color: {warning}; }}
#Banner[level="warning"] {{ border-color: {warning}; }}
#Preview {{ background: {input}; border: 1px solid {border}; border-radius: 8px; padding: 8px 10px; }}
#Summary {{ color: {muted}; font-style: italic; }}
#LangTag {{ color: {faint}; font-size: 8.5pt; font-weight: 700; min-width: 34px; }}
#SearchBox {{ border-radius: 8px; padding: 6px 10px; }}
QLabel#Chip {{ border-radius: 9px; padding: 2px 9px; font-size: 8.5pt; font-weight: 700; }}
QLabel#Chip[status="vanilla"] {{ background: {surface2}; color: {muted}; }}
QLabel#Chip[status="modded"] {{ background: rgba(251,191,36,0.16); color: {warning}; }}
QLabel#Chip[status="new"] {{ background: rgba(74,222,128,0.16); color: {success}; }}
QLabel#Chip[status="dirty"] {{ background: rgba(96,165,250,0.18); color: {info}; }}
QLabel#Chip[status="error"] {{ background: rgba(248,113,113,0.18); color: {danger}; }}
QLabel#Chip[status="info"] {{ background: {accent_soft}; color: {accent}; }}
"""


def apply_theme(app: QApplication, name: str = "dark") -> None:
    global _current
    _current = dict(DARK if name == "dark" else LIGHT)
    app.setStyle(QStyleFactory.create("Fusion"))
    pal = QPalette()
    c = QColor
    pal.setColor(QPalette.Window, c(_current["bg"]))
    pal.setColor(QPalette.WindowText, c(_current["text"]))
    pal.setColor(QPalette.Base, c(_current["input"]))
    pal.setColor(QPalette.AlternateBase, c(_current["surface"]))
    pal.setColor(QPalette.Text, c(_current["text"]))
    pal.setColor(QPalette.Button, c(_current["surface2"]))
    pal.setColor(QPalette.ButtonText, c(_current["text"]))
    pal.setColor(QPalette.Highlight, c(_current["selection"]))
    pal.setColor(QPalette.HighlightedText, c(_current["text"]))
    pal.setColor(QPalette.ToolTipBase, c(_current["surface2"]))
    pal.setColor(QPalette.ToolTipText, c(_current["text"]))
    pal.setColor(QPalette.PlaceholderText, c(_current["faint"]))
    pal.setColor(QPalette.Link, c(_current["accent"]))
    for group in (QPalette.Disabled,):
        pal.setColor(group, QPalette.Text, c(_current["faint"]))
        pal.setColor(group, QPalette.ButtonText, c(_current["faint"]))
        pal.setColor(group, QPalette.WindowText, c(_current["faint"]))
    app.setPalette(pal)
    font = QFont("Segoe UI Variable Text")
    if not font.exactMatch():
        font = QFont("Segoe UI")
    font.setPointSizeF(10)
    app.setFont(font)
    icons = str(DATA_DIR / "icons").replace("\\", "/")
    app.setStyleSheet(STYLE.format(icons=icons, name=name if name in ("dark", "light") else "dark", **_current))


def repolish(widget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
