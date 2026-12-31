"""Parts of the studio window: how a step row looks, the saved-macro list and the step editor."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractSpinBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QSpinBox, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from src.gui.theme import Theme

MAX_LISTED = 300


def _soft(colour: QColor, alpha: int) -> QColor:
    c = QColor(colour)
    c.setAlpha(alpha)
    return c


# ----------------------------------------------------------------------------- step rows
class StepDelegate(QStyledItemDelegate):
    """Draws a step: an icon in the colour of its kind, key caps for keys, a bar on the playing row."""

    def paint(self, p: QPainter, option, index) -> None:
        model = index.model()
        row = model.row_data(index.row())
        col = index.column()
        r = QRectF(option.rect)
        playing = index.row() == model.playing_row
        selected = bool(option.state & QStyle.State_Selected)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if playing:
            p.fillRect(r, _soft(Theme.q("play"), 40))
        elif selected:
            p.fillRect(r, _soft(Theme.q("accent"), 34))
        p.fillRect(QRectF(r.left(), r.bottom() - 1, r.width(), 1), _soft(Theme.q("line"), 150))
        if col == 0 and (playing or selected):
            p.fillRect(QRectF(r.left(), r.top(), 3, r.height() - 1), Theme.q("play" if playing else "accent"))
        lane = Theme.lane(row[5])
        if col in (0, 1):
            p.setFont(Theme.font(11, 400, Theme.mono))
            p.setPen(Theme.q("muted") if col == 0 else Theme.q("hint"))
            p.drawText(r.adjusted(4, 0, -10, 0), Qt.AlignVCenter | Qt.AlignRight, row[col])
        elif col == 2:
            box = QRectF(r.left() + 6, r.center().y() - 11, 22, 22)
            p.setPen(Qt.NoPen)
            p.setBrush(_soft(lane, 46))
            p.drawRoundedRect(box, 6, 6)
            self._icon(p, box, row[2], row[5], lane)
            p.setFont(Theme.font(12, 600))
            p.setPen(Theme.q("text") if row[5] != "move" else Theme.q("muted"))
            self._text(p, r.adjusted(36, 0, -4, 0), row[2])
        elif col == 4 and row[5] == "key":
            self._keys(p, r.adjusted(6, 0, -4, 0), row[4])
        elif col == 4:
            p.setFont(Theme.font(12))
            p.setPen(Theme.q("text"))
            text = re.sub(r"^dy=-?(\d+) @ ", r"\1 at ", row[4].replace("Client (", "("))
            self._text(p, r.adjusted(6, 0, -4, 0), text)
        else:  # "[game.exe] Title": the title says more, the program is in the tooltip
            p.setFont(Theme.font(12))
            p.setPen(Theme.q("muted"))
            self._text(p, r.adjusted(6, 0, -4, 0), re.sub(r"^\[[^\]]*\] ", "", row[col]))
        p.restore()

    @staticmethod
    def _text(p: QPainter, r: QRectF, text: str) -> None:
        p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, QFontMetricsF(p.font()).elidedText(text, Qt.ElideRight, r.width()))

    @staticmethod
    def _keys(p: QPainter, r: QRectF, text: str) -> None:
        """"Ctrl + C  ·  held 0.8s" as two key caps and a note."""
        combo, _, note = text.partition("  ·  ")
        font = Theme.font(11, 700)
        metrics = QFontMetricsF(font)
        x = r.left()
        for name in combo.split(" + "):
            w = max(24.0, metrics.horizontalAdvance(name) + 14)
            if x + w > r.right():
                p.setPen(Theme.q("muted"))
                p.drawText(QRectF(x, r.top(), 14, r.height()), Qt.AlignVCenter, "…")
                return
            cap = QRectF(x, r.center().y() - 11, w, 21)
            p.setPen(QPen(Theme.q("line"), 1))
            p.setBrush(Theme.q("key"))
            p.drawRoundedRect(cap, 5, 5)
            p.setFont(font)
            p.setPen(Theme.q("text"))
            p.drawText(cap, Qt.AlignCenter, name)
            x += w + 5
        if note:
            p.setFont(Theme.font(11))
            p.setPen(Theme.q("muted"))
            StepDelegate._text(p, QRectF(x + 5, r.top(), max(0.0, r.right() - x - 5), r.height()), note)

    @staticmethod
    def _icon(p: QPainter, box: QRectF, action: str, lane: str, colour: QColor) -> None:
        c = box.center()
        p.setPen(QPen(colour, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        if lane == "click" and action.endswith("Drag"):
            p.drawLine(QPointF(c.x() - 5, c.y() + 4), QPointF(c.x() + 3, c.y() - 3))
            p.setBrush(colour)
            p.drawPolygon(QPolygonF([QPointF(c.x() + 6, c.y() - 6), QPointF(c.x() + 5, c.y()), QPointF(c.x(), c.y() - 5)]))
        elif lane == "click":  # a mouse with the pressed button filled
            p.drawRoundedRect(QRectF(c.x() - 4.5, c.y() - 6.5, 9, 13), 4.5, 4.5)
            p.setPen(Qt.NoPen)
            p.setBrush(colour)
            side = {"Left": -3.4, "Righ": 0.6}.get(action[:4], -1.4)
            p.drawRoundedRect(QRectF(c.x() + side, c.y() - 5, 2.8, 5), 1.2, 1.2)
        elif lane == "key":
            p.drawRoundedRect(QRectF(c.x() - 6, c.y() - 5, 12, 10), 2.5, 2.5)
            p.drawLine(QPointF(c.x() - 2.5, c.y() + 2), QPointF(c.x() + 2.5, c.y() + 2))
        elif lane == "scroll":
            way = -1 if action.endswith("Up") else 1
            p.drawLine(QPointF(c.x(), c.y() - 5), QPointF(c.x(), c.y() + 5))
            p.drawPolyline(QPolygonF([QPointF(c.x() - 3.5, c.y() + way * 1.5), QPointF(c.x(), c.y() + way * 5),
                                      QPointF(c.x() + 3.5, c.y() + way * 1.5)]))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(colour)
            for i in (-1, 0, 1):
                p.drawEllipse(QPointF(c.x() + i * 4.5, c.y() - i * 2.5), 1.6, 1.6)


# ----------------------------------------------------------------------------- saved macros
class _MacroDelegate(QStyledItemDelegate):
    def sizeHint(self, _option, _index) -> QSize:
        return QSize(100, 46)

    def paint(self, p: QPainter, option, index) -> None:
        r = QRectF(option.rect).adjusted(0, 1, 0, -1)
        current = bool(index.data(Qt.UserRole + 2))
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if current or option.state & QStyle.State_MouseOver:
            p.setBrush(_soft(Theme.q("accent"), 34) if current else Theme.q("ghost_hover"))
            p.drawRoundedRect(r, 8, 8)
        text = r.adjusted(12, 6, -8, -5)
        p.setFont(Theme.font(12, 600))
        p.setPen(Theme.q("accent") if current else Theme.q("text"))
        name = QFontMetricsF(p.font()).elidedText(index.data(Qt.DisplayRole), Qt.ElideRight, text.width())
        p.drawText(text, Qt.AlignTop | Qt.AlignLeft, name)
        p.setFont(Theme.font(10))
        p.setPen(Theme.q("muted"))
        p.drawText(text, Qt.AlignBottom | Qt.AlignLeft, index.data(Qt.UserRole + 1))
        p.restore()


class MacroLibrary(QWidget):
    """The macros saved in Ghost's folder, newest first. One click opens one."""

    chosen = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.current: Optional[Path] = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a macro")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)
        self.empty = QLabel()
        self.empty.setProperty("role", "muted")
        self.empty.setWordWrap(True)
        lay.addWidget(self.empty)
        self.list = QListWidget()
        self.list.setItemDelegate(_MacroDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setSelectionMode(QListWidget.NoSelection)
        self.list.setAccessibleName("Saved macros")
        self.list.itemClicked.connect(lambda item: self.chosen.emit(item.data(Qt.UserRole)))
        self.list.itemActivated.connect(self._activated)
        lay.addWidget(self.list, 1)

    def _activated(self, item: QListWidgetItem) -> None:
        if item.data(Qt.UserRole) != str(self.current or ""):  # Enter; a click has opened it already
            self.chosen.emit(item.data(Qt.UserRole))

    def refresh(self, folder: Path, current: Optional[Path]) -> None:
        self.current = current
        found = []
        try:
            for path in folder.glob("*.json"):
                try:
                    found.append((path.stat().st_mtime, path))
                except OSError:
                    continue
        except OSError:
            pass
        found.sort(key=lambda f: f[0], reverse=True)
        self.list.clear()
        for changed, path in found[:MAX_LISTED]:
            item = QListWidgetItem(path.stem)
            item.setData(Qt.UserRole, str(path))
            when = datetime.fromtimestamp(changed)
            item.setData(Qt.UserRole + 1, f"{when.day} {when:%b %Y · %H:%M}")
            item.setData(Qt.UserRole + 2, path == current)
            item.setToolTip(path.name)
            self.list.addItem(item)
        self._filter()

    def _filter(self, *_a) -> None:
        words = self.search.text().strip().lower()
        shown = 0
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(words not in item.text().lower())
            shown += not item.isHidden()
        self.empty.setText("Nothing matches that name." if self.list.count() else "Macros you save show up here, one click away.")
        self.empty.setVisible(not shown)
        self.search.setVisible(self.list.count() > 5 or bool(words))


# ----------------------------------------------------------------------------- step editor
class StepDialog(QDialog):
    """Change the pause before a step and, for the mouse, where it happens."""

    def __init__(self, title: str, wait: Optional[float], position: Optional[tuple[int, int]], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(330)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(14)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        self.wait = self.x = self.y = None
        if wait is not None:
            self.wait = QDoubleSpinBox()
            self.wait.setRange(0, 86400)
            self.wait.setDecimals(3)
            self.wait.setSingleStep(0.05)
            self.wait.setSuffix(" s")
            self.wait.setValue(wait)
            form.addRow("Wait before this step", self.wait)
        if position is not None:
            self.x, self.y = QSpinBox(), QSpinBox()
            for box, value, name in ((self.x, position[0], "Across (x)"), (self.y, position[1], "Down (y)")):
                box.setRange(0, 100000)
                box.setValue(value)
                form.addRow(name, box)
        for box in (self.wait, self.x, self.y):
            if box is not None:
                box.setButtonSymbols(QAbstractSpinBox.NoButtons)  # type, or use the arrow keys
        lay.addLayout(form)
        note = QLabel("Later steps keep their own pauses. Undo brings the old step back.")
        note.setProperty("role", "muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def values(self) -> tuple[Optional[float], Optional[tuple[int, int]]]:
        return (self.wait.value() if self.wait else None,
                (self.x.value(), self.y.value()) if self.x and self.y else None)


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line
