# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline Qt startup and helper check. No game or mod needed."""
import json
import os
from pathlib import Path
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

from PySide6.QtWidgets import QApplication
from editor.env import Settings
from editor.gamedata import _run
from editor.ui.main_window import MainWindow
from editor.ui.theme import apply_theme

app = QApplication([])
apply_theme(app, "dark")
result = _run("tables")
result.check_returncode()
tables = set(json.loads((root / "data/schema.json").read_text())["tables"])
assert tables and set(result.stdout.splitlines()) == tables
for mode in (None, "maps"):
    window = MainWindow(Settings(), mode)
    assert window.session.update_remap()["value_types"]["moved"]["15"] == 16
    # Closing after cancelling the initial folder picker must work without a session.
    window.settings.save = lambda: None
    assert window.close()
    window.deleteLater()
print(f"Both windows constructed, {len(tables)} helper tables match schema.")
