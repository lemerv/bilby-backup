"""Sidebar rows: status, schedule, source/destination arrows and Finder icons,
and the last successful backup's date and age."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem, QWidget

from pbm.gui import theme

ROW = Qt.ItemDataRole.UserRole + 1          # a Row
SOURCE_ICON = Qt.ItemDataRole.UserRole + 2  # a QIcon, once read
DESTINATION_ICON = Qt.ItemDataRole.UserRole + 3

PAD = 8       # inside the row's rounded background
INDENT = 22   # text starts after the dot
ICON = 16
GAP = 5       # between an icon and its text
SPACING = 2   # between lines


@dataclass(frozen=True)
class Row:
    name: str
    status: str
    hue: str          # theme.status_hue's key
    source: str
    destination: str
    last: str
    schedule: str


class RowDelegate(QStyledItemDelegate):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.direction_icons: dict[tuple[str, str], QIcon] = {}

    @staticmethod
    def fonts(option: QStyleOptionViewItem) -> tuple[QFont, QFont]:
        bold = QFont(option.font)
        bold.setWeight(QFont.Weight.DemiBold)
        return bold, QFont(option.font)

    def sizeHint(self, option: QStyleOptionViewItem,
                 index: QModelIndex | QPersistentModelIndex) -> QSize:
        bold, plain = self.fonts(option)
        line = max(QFontMetrics(plain).height(), ICON)
        height = 2 * PAD + QFontMetrics(bold).height() + 5 * line + 5 * SPACING
        return QSize(option.rect.width(), height)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem,
              index: QModelIndex | QPersistentModelIndex) -> None:
        row = index.data(ROW)
        if not isinstance(row, Row):
            super().paint(painter, option, index)
            return
        widget = option.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            # The stylesheet's ::item background: hover, selection, rounded corners.
            style.drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewItem, option, painter,
                                widget)
        c = theme.colours()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        ink = QColor(c.accent_text if selected else c.text)
        quiet = QColor(c.accent_text if selected else c.secondary)
        bold, plain = self.fonts(option)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = option.rect.adjusted(PAD, PAD, -PAD, -PAD)
        left = area.left() + INDENT
        width = area.right() - left
        y = area.top()

        title = QFontMetrics(bold).height()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.status_hue(row.hue)))
        if selected:
            painter.setPen(QColor(c.accent_text))
        painter.drawEllipse(area.left() + 4, y + (title - 8) // 2, 8, 8)
        self.text(painter, bold, ink, QRect(left, y, width, title), row.name,
                  Qt.TextElideMode.ElideRight)
        y += title + SPACING

        line = max(QFontMetrics(plain).height(), ICON)
        self.text(painter, plain, quiet, QRect(left, y, width, line), row.status,
                  Qt.TextElideMode.ElideRight)
        y += line + SPACING
        self.text(painter, plain, quiet, QRect(left, y, width, line), row.schedule,
                  Qt.TextElideMode.ElideRight)
        y += line + SPACING
        for text, role in ((row.source, SOURCE_ICON), (row.destination, DESTINATION_ICON)):
            name = 'source' if role == SOURCE_ICON else 'destination'
            key = (name, c.accent_text if selected else c.secondary)
            if key not in self.direction_icons:
                self.direction_icons[key] = theme.icon(name, colour=key[1])
            self.direction_icons[key].paint(
                painter, QRect(left, y + (line - ICON) // 2, ICON, ICON))
            icon_left = left + ICON + GAP
            icon = index.data(role)
            if isinstance(icon, QIcon) and not icon.isNull():
                icon.paint(painter, QRect(icon_left, y + (line - ICON) // 2, ICON, ICON))
            offset = 2 * (ICON + GAP)
            self.text(painter, plain, ink, QRect(left + offset, y, width - offset, line),
                      text, Qt.TextElideMode.ElideRight)
            y += line + SPACING
        self.text(painter, plain, quiet, QRect(left, y, width, line), row.last,
                  Qt.TextElideMode.ElideRight)
        painter.restore()

    @staticmethod
    def text(painter: QPainter, font: QFont, colour: QColor, rect: QRect, text: str,
             elide: Qt.TextElideMode) -> None:
        painter.setFont(font)
        painter.setPen(colour)
        shown = QFontMetrics(font).elidedText(text, elide, max(rect.width(), 0))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         shown)
