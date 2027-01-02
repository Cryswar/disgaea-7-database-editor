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
from editor.scripts import check_syntax, decompile, java
from editor.ui.main_window import MainWindow
from editor.ui.theme import apply_theme

app = QApplication([])
apply_theme(app, "dark")
result = _run("tables")
result.check_returncode()
tables = set(json.loads((root / "data/schema.json").read_text())["tables"])
assert tables and set(result.stdout.splitlines()) == tables
# Java, the Lua converter and the syntax checker, without any game file.
from lupa import lua53

lub = bytes(lua53.LuaRuntime(encoding=None).eval(b'string.dump(load("local frames = 20 Wait(frames)"))'))
sources, failed = decompile({"test": lub})
assert not failed and sources["test"] == "local frames = 20\nWait(frames)\n", (sources, failed)
assert check_syntax(sources["test"]) is None and check_syntax("x = 1\nif")[0] == 2
print("Scripts convert with", java())
for mode in (None, "maps", "scripts"):
    window = MainWindow(Settings(), mode)
    assert window.session.update_remap()["value_types"]["moved"]["15"] == 16
    # Closing after cancelling the initial folder picker must work without a session.
    window.settings.save = lambda: None
    assert window.close()
    window.deleteLater()
print(f"All windows constructed, {len(tables)} helper tables match schema.")
