# SPDX-License-Identifier: GPL-3.0-or-later
"""A small Lua code editor: line numbers, colours, auto-indent, find highlights."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat
from PySide6.QtWidgets import QPlainTextDocumentLayout, QPlainTextEdit, QTextEdit, QWidget

from ..scripts import KEYWORDS, TOKEN
from .theme import qcolor

INDENT = "  "
MAX_MARKS = 2000


class LuaHighlighter(QSyntaxHighlighter):
    """Block states: 0 = code, n > 0 = inside a long string or comment: 2 * level + (1 string | 2 comment)."""

    def __init__(self, document: QTextDocument):
        super().__init__(document)
        self.formats: dict[str, QTextCharFormat] = {}
        self.set_colors()

    def set_colors(self) -> None:
        for kind, name in (("comment", "faint"), ("string", "success"), ("number", "warning"), ("keyword", "accent"), ("call", "info")):
            self.formats[kind] = QTextCharFormat()
            self.formats[kind].setForeground(qcolor(name))

    def highlightBlock(self, text: str) -> None:
        start = 0
        state = max(0, self.previousBlockState())
        self.setCurrentBlockState(0)
        if state:
            level, kind = (state - 1) // 2, "string" if state % 2 else "comment"
            close = "]" + "=" * level + "]"
            end = text.find(close)
            if end < 0:
                self.setFormat(0, len(text), self.formats[kind])
                self.setCurrentBlockState(state)
                return
            start = end + len(close)
            self.setFormat(0, start, self.formats[kind])
        for match in TOKEN.finditer(text, start):
            kind, token = match.lastgroup, match.group()
            if kind in ("comment", "string"):
                self.setFormat(match.start(), len(token), self.formats[kind])
                level = match["c"] if kind == "comment" else match["s"]
                if level is not None and not token.endswith("]" + level + "]"):
                    self.setCurrentBlockState(2 * len(level) + (1 if kind == "string" else 2))
            elif kind == "number":
                self.setFormat(match.start(), len(token), self.formats[kind])
            elif kind == "name":
                if token in KEYWORDS:
                    self.setFormat(match.start(), len(token), self.formats["keyword"])
                elif text[match.end():].lstrip().startswith("("):
                    self.setFormat(match.start(), len(token), self.formats["call"])


class DiffHighlighter(QSyntaxHighlighter):
    def highlightBlock(self, text: str) -> None:
        name = {"+": "success", "-": "danger", "@": "info"}.get(text[:1])
        if name:
            style = QTextCharFormat()
            style.setForeground(qcolor(name))
            self.setFormat(0, len(text), style)


def code_document(text: str, parent) -> QTextDocument:
    document = QTextDocument(parent)
    document.setDocumentLayout(QPlainTextDocumentLayout(document))
    document.setPlainText(text)
    document.setModified(False)
    document.highlighter = LuaHighlighter(document)
    return document


def document_text(document: QTextDocument) -> str:
    return document.toRawText().replace("\u2029", "\n").replace("\u2028", "\n")  # toPlainText would alter no-break spaces


class _LineNumbers(QWidget):
    def __init__(self, edit: "CodeEdit"):
        super().__init__(edit)
        self.edit = edit

    def sizeHint(self) -> QSize:
        return QSize(self.edit.number_width(), 0)

    def paintEvent(self, event) -> None:
        self.edit.paint_numbers(event)


class CodeEdit(QPlainTextEdit):
    readOnlyTyped = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Mono")
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.numbers = _LineNumbers(self)
        self.find_text = ""
        self.error_line: int | None = None
        self.updateRequest.connect(self._scroll_numbers)
        self.cursorPositionChanged.connect(self.refresh_marks)
        self._connect_document()

    def _connect_document(self) -> None:
        self.blockCountChanged.connect(self._resize_numbers)
        self._resize_numbers()

    def show_document(self, document: QTextDocument, read_only: bool) -> None:
        document.setDefaultFont(self.font())
        self.setDocument(document)
        self.setReadOnly(read_only)
        # A read-only view still shows a text cursor, so the keyboard works for selecting.
        if read_only:
            self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self._resize_numbers()
        self.refresh_marks()

    # -- line numbers ----------------------------------------------------------------
    def number_width(self) -> int:
        return 18 + self.fontMetrics().horizontalAdvance("9") * max(3, len(str(self.blockCount())))

    def _resize_numbers(self, *_args) -> None:
        self.setViewportMargins(self.number_width(), 0, 0, 0)
        self._place_numbers()

    def _place_numbers(self) -> None:
        area = self.contentsRect()
        self.numbers.setGeometry(QRect(area.left(), area.top(), self.number_width(), area.height()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_numbers()

    def _scroll_numbers(self, rect, dy: int) -> None:
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())

    def paint_numbers(self, event) -> None:
        painter = QPainter(self.numbers)
        painter.fillRect(event.rect(), qcolor("panel"))
        painter.setFont(self.font())
        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        # The viewport starts below the widget's own border and padding.
        top += self.viewport().geometry().top() - self.numbers.geometry().top()
        current = self.textCursor().blockNumber()
        while block.isValid() and top <= event.rect().bottom():
            height = self.blockBoundingRect(block).height()
            if top + height >= event.rect().top():
                number = block.blockNumber()
                name = "danger" if number + 1 == self.error_line else "text" if number == current else "faint"
                painter.setPen(qcolor(name))
                painter.drawText(QRect(0, int(top), self.numbers.width() - 8, int(height)), Qt.AlignRight | Qt.AlignVCenter, str(number + 1))
            top += height
            block = block.next()

    # -- marks -------------------------------------------------------------------------
    def refresh_marks(self) -> None:
        marks = []

        def line(cursor: QTextCursor, color: QColor) -> None:
            mark = QTextEdit.ExtraSelection()
            mark.format.setBackground(color)
            mark.format.setProperty(QTextFormat.FullWidthSelection, True)
            mark.cursor = cursor
            marks.append(mark)

        cursor = self.textCursor()
        cursor.clearSelection()
        line(cursor, qcolor("surface"))
        if self.error_line is not None:
            block = self.document().findBlockByNumber(self.error_line - 1)
            if block.isValid():
                shade = qcolor("danger")
                shade.setAlphaF(0.22)
                line(QTextCursor(block), shade)
        shade = qcolor("warning")
        shade.setAlphaF(0.30)
        for start in self.matches():
            mark = QTextEdit.ExtraSelection()
            mark.format.setBackground(shade)
            mark.cursor = QTextCursor(self.document())
            mark.cursor.setPosition(start)
            mark.cursor.setPosition(start + len(self.find_text), QTextCursor.KeepAnchor)
            marks.append(mark)
        self.setExtraSelections(marks)
        self.numbers.update()

    def set_error(self, line: int | None) -> None:
        if line != self.error_line:
            self.error_line = line
            self.refresh_marks()

    def set_find(self, text: str) -> None:
        self.find_text = text
        self.refresh_marks()

    def matches(self) -> list[int]:
        """Start offsets of the find text (ignoring case)."""
        if not self.find_text:
            return []
        # lower() keeps the length of nearly every character; the rest would shift the marks.
        text, wanted, out = document_text(self.document()), self.find_text, []
        lowered = text.lower()
        if len(lowered) == len(text):
            text, wanted = lowered, wanted.lower()
        position = text.find(wanted)
        while position >= 0 and len(out) < MAX_MARKS:
            out.append(position)
            position = text.find(wanted, position + len(wanted))
        return out

    def find_step(self, direction: int) -> tuple[int, int]:
        """Select the next / previous match; (its number, total)."""
        found = self.matches()
        if not found:
            return 0, 0
        cursor = self.textCursor()
        if direction > 0:
            index = next((i for i, p in enumerate(found) if p >= cursor.selectionEnd()), 0)
            if not cursor.hasSelection():
                index = next((i for i, p in enumerate(found) if p >= cursor.position()), 0)
        else:
            index = next((i for i in reversed(range(len(found))) if found[i] < cursor.selectionStart()), len(found) - 1)
        cursor.setPosition(found[index])
        cursor.setPosition(found[index] + len(self.find_text), QTextCursor.KeepAnchor)
        self.setTextCursor(cursor)
        self.centerCursor()
        return index + 1, len(found)

    def go_to_line(self, line: int) -> None:
        block = self.document().findBlockByNumber(max(0, min(line, self.blockCount()) - 1))
        self.setTextCursor(QTextCursor(block))
        self.centerCursor()
        self.setFocus()

    # -- typing --------------------------------------------------------------------------
    def keyPressEvent(self, event) -> None:
        if self.isReadOnly() or not self.textInteractionFlags() & Qt.TextEditable:
            if event.text().isprintable() and event.text() and not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
                self.readOnlyTyped.emit()
            super().keyPressEvent(event)
            return
        cursor = self.textCursor()
        key = event.key()
        if key in (Qt.Key_Tab, Qt.Key_Backtab):
            self._indent(cursor, key == Qt.Key_Backtab)
            return
        if key in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ControlModifier:
            line = cursor.block().text()[: cursor.positionInBlock()]
            cursor.insertText("\n" + line[: len(line) - len(line.lstrip())])
            self.ensureCursorVisible()
            return
        super().keyPressEvent(event)

    def _indent(self, cursor: QTextCursor, back: bool) -> None:
        if not back and not cursor.hasSelection():
            cursor.insertText(INDENT)
            return
        document = self.document()
        first = document.findBlock(cursor.selectionStart()).blockNumber()
        end = document.findBlock(cursor.selectionEnd())
        last = end.blockNumber()
        if cursor.hasSelection() and last > first and cursor.selectionEnd() == end.position():
            last -= 1  # the selection ends before the first character of that line
        edit = QTextCursor(document)
        edit.beginEditBlock()
        for number in range(first, last + 1):
            block = document.findBlockByNumber(number)
            edit.setPosition(block.position())
            if not back:
                if block.text():
                    edit.insertText(INDENT)
                continue
            text = block.text()
            count = 1 if text.startswith("\t") else min(len(INDENT), len(text) - len(text.lstrip(" ")))
            edit.setPosition(block.position() + count, QTextCursor.KeepAnchor)
            edit.removeSelectedText()
        edit.endEditBlock()
