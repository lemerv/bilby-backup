# Small building blocks shared by the tabs and dialogs. The look comes from
# theme.py: these helpers set the object names its style sheet targets.

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator, TypeVar

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox,
                               QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSizePolicy, QTableWidget, QVBoxLayout, QWidget)

from pbm.gui import theme

PAGE_MARGINS = (28, 24, 28, 20)
DIALOG_MARGINS = (24, 20, 24, 18)
SPACING = 12
ROW_HEIGHT = 48   # a form Inset's rows with a control: a pop-up menu's row
CONTROLS = (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit)


W = TypeVar("W", bound=QWidget)


def named(widget, name: str):
    widget.setObjectName(name)
    return widget


def tabular_digits(widget: W) -> W:
    # Every digit the same width, so ticking times don't make the text after
    # them jump (the font's tabular figures, "tnum").
    font = widget.font()
    font.setFeature(QFont.Tag("tnum"), 1)
    widget.setFont(font)
    return widget


def heading(text: str, size: int = 24) -> QLabel:
    # size 24: a tab's title; anything smaller: a dialog title.
    label = named(QLabel(text), "pageTitle" if size >= 20 else "dialogTitle")
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setWordWrap(size < 20)
    return label


class ElidedLabel(QLabel):
    # One line, cut short with … to fit (a long file name); the whole text is
    # its tooltip. It asks for its whole text's width, and can shrink.
    changed = Signal()

    def __init__(self, text: str = ""):
        super().__init__()
        self.full = text
        self.elided = False
        self.set_full(text)

    def set_full(self, text: str) -> None:
        self.full = text
        self.setToolTip(text)
        self.setText(text)
        self.updateGeometry()
        self.fit()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(self.fontMetrics().horizontalAdvance(self.full) + 4, hint.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self.full[:6] + "…"),
                     super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit()

    def fit(self) -> None:
        shown = self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideMiddle, self.width())
        elided = shown != self.full
        self.setText(shown)
        if elided != self.elided:
            self.elided = elided
            self.changed.emit()


def key_cell(text: str, top: bool = True) -> QLabel:
    # The left column of a Settings row: a fixed width, so values line up.
    # `top`: beside a value that may wrap; otherwise centred on a control.
    label = named(QLabel(text), "factKey")
    label.setFixedWidth(150)
    label.setAlignment(Qt.AlignmentFlag.AlignLeft | (Qt.AlignmentFlag.AlignTop if top
                                                     else Qt.AlignmentFlag.AlignVCenter))
    return label


def section(text: str) -> QLabel:
    return named(QLabel(text), "sectionTitle")


def muted(text: str) -> QLabel:
    label = named(QLabel(text), "secondary")
    label.setWordWrap(True)
    return label


def icon_label(name: str, size: int, colour: str | None = None) -> QLabel:
    label = QLabel()
    role = colour or "secondary"
    theme.bind(label, lambda c: label.setPixmap(
        theme.icon(name, size, getattr(c, role, role)).pixmap(QSize(size, size))))
    label.setFixedSize(size, size)
    return label


class Callout(QFrame):
    # A rounded, tinted box with an icon: "info" (neutral), "warning" (orange)
    # or "danger" (red). text is a QLabel, so callers can change it later.
    KINDS = {"info": ("callout", "info", None), "warning": ("warningCallout", "warning", "orange"),
             "danger": ("dangerCallout", "warning", "red")}

    def __init__(self, text: str, kind: str = "info"):
        super().__init__()
        name, glyph, colour = self.KINDS[kind]
        self.setObjectName(name)
        row = QHBoxLayout(self)
        self.row = row   # callers may add a button after the text
        self.button: QPushButton | None = None
        row.setContentsMargins(12, 10, 14, 10)
        row.setSpacing(10)
        tint = colour or "secondary"
        row.addWidget(icon_label(glyph, 18, tint), 0, Qt.AlignmentFlag.AlignTop)
        self.text = named(QLabel(text), "calloutText")
        self.text.setWordWrap(True)
        row.addWidget(self.text, 1)


def badge(text: str, hue: str) -> QLabel:
    label = QLabel(text)
    theme.bind_badge(label, hue)
    return label


def status_badge(status: str, text: str | None = None) -> QLabel:
    return badge(text or status.capitalize(), theme.status_hue(status))


class Inset(QFrame):
    # A grouped list on a rounded background, rows separated by hairlines
    # (as in System Settings). `form`: every row holding a control is
    # ROW_HEIGHT, so the rows line up; rows of text only keep to their text.
    def __init__(self, form: bool = False):
        super().__init__()
        self.setObjectName("inset")
        self.form = form
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)

    def add_row(self, *cells: QWidget, stretch: int = -1) -> QFrame:
        first = not self.rows.count()
        row = named(QFrame(), "insetFirst" if first else "insetRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(14)
        for i, cell in enumerate(cells):
            layout.addWidget(cell, 1 if i == (stretch % len(cells)) else 0)
        if self.form and any(has_control(cell) for cell in cells):
            row.setMinimumHeight(ROW_HEIGHT + (0 if first else 1))   # and the hairline
        self.rows.addWidget(row)
        return row

    def add_fact(self, key: str, value: QWidget | str) -> QLabel | QWidget:
        # A "key   value" row; returns the value widget so callers can update it.
        shown = QLabel(value) if isinstance(value, str) else value
        if isinstance(shown, QLabel):
            shown.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            shown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.add_row(named(QLabel(key), "factKey"), shown, stretch=1)
        return shown

    def fact(self, key: str, text: str = "") -> QLabel:
        # add_fact with text: the value label, to set later.
        label = QLabel(text)
        self.add_fact(key, label)
        return label


def has_control(widget: QWidget) -> bool:
    return isinstance(widget, CONTROLS) or any(widget.findChildren(kind) for kind in CONTROLS)


class Spinner(QWidget):
    """A turning arc in the accent colour: work under way with no count to show."""

    def __init__(self, size: int = 32) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self.angle = 0
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.turn)

    def turn(self) -> None:
        self.angle = (self.angle + 6) % 360
        self.update()

    def showEvent(self, event) -> None:   # noqa: N802 (Qt's name)
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:   # noqa: N802 (Qt's name)
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:   # noqa: N802 (Qt's name)
        c = theme.colours()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = max(3.0, self.width() / 9)
        ring = QRectF(self.rect()).adjusted(width, width, -width, -width)
        track = QPen(QColor(c.hairline), width)
        painter.setPen(track)
        painter.drawEllipse(ring)
        arc = QPen(QColor(c.emphasis), width)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        painter.drawArc(ring, -self.angle * 16, 100 * 16)
        painter.end()


class Switch(QAbstractButton):
    """An on/off switch, macOS style: a pill whose knob slides; accent when on."""

    WIDTH, HEIGHT = 38, 22

    def __init__(self, accessible_name: str = "") -> None:
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setAccessibleName(accessible_name)
        self.position = 0.0   # 0 off, 1 on: where the knob is drawn
        self.slide = QVariantAnimation(self)
        self.slide.setDuration(140)
        self.slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.slide.valueChanged.connect(self.moved)
        self.toggled.connect(self.animate)

    def setChecked(self, checked: bool) -> None:   # noqa: N802 (Qt's name)
        # Set from data (not a click): jump there, no animation.
        blocked = self.blockSignals(True)
        super().setChecked(checked)
        self.blockSignals(blocked)
        self.slide.stop()
        self.position = 1.0 if checked else 0.0
        self.update()

    def animate(self, checked: bool) -> None:
        self.slide.stop()
        self.slide.setStartValue(self.position)
        self.slide.setEndValue(1.0 if checked else 0.0)
        self.slide.start()

    def moved(self, value: object) -> None:
        self.position = float(value)  # type: ignore[arg-type]
        self.update()

    def sizeHint(self) -> QSize:   # noqa: N802 (Qt's name)
        return QSize(self.WIDTH, self.HEIGHT)

    def paintEvent(self, event) -> None:   # noqa: N802 (Qt's name)
        c = theme.colours()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(1, 1, self.WIDTH - 2, self.HEIGHT - 2)
        on, off = QColor(c.accent), QColor(c.control_border)
        if not self.isEnabled():
            on, off = QColor(c.disabled), QColor(c.hairline)
        t = self.position
        fill = QColor.fromRgbF(off.redF() + (on.redF() - off.redF()) * t,
                               off.greenF() + (on.greenF() - off.greenF()) * t,
                               off.blueF() + (on.blueF() - off.blueF()) * t)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        if self.hasFocus() and self.property("keyboardFocus"):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(c.focus))
            painter.drawRoundedRect(track.adjusted(-.5, -.5, .5, .5), track.height() / 2,
                                    track.height() / 2)
            painter.setPen(Qt.PenStyle.NoPen)
        knob = track.height() - 4
        x = track.left() + 2 + (track.width() - knob - 4) * self.position
        # White, unless the track is too light for it (the dark theme's white accent).
        white = QColor("#ffffff")
        knob_colour = white if theme.contrast(fill, white) >= 1.6 else QColor(c.accent_text)
        painter.setBrush(knob_colour if self.isEnabled() else QColor(c.field))
        painter.drawEllipse(QRectF(x, track.top() + 2, knob, knob))
        painter.end()


class ChoiceTile(QPushButton):
    # One of a few side-by-side cards to pick between (an icon, a title, a
    # line of detail, a dot): checkable, so a QButtonGroup makes them a choice.
    # The chosen one has a 2px accent outline, drawn over the edge: the
    # style sheet's border never moves the content.
    def __init__(self, icon: str, title: str, detail: str):
        super().__init__()
        self.setObjectName("choiceTile")
        self.setCheckable(True)
        # Width from the row's stretch alone, so side-by-side tiles are equal.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.icon_name = icon
        column = self.column = QVBoxLayout(self)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(6)
        top = QHBoxLayout()
        self.glyph = QLabel()
        self.glyph.setFixedSize(28, 28)
        top.addWidget(self.glyph)
        top.addStretch()
        self.mark = QLabel()
        top.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(top)
        self.title = named(QLabel(title), "choiceTitle")
        column.addWidget(self.title)
        self.detail = muted(detail)
        column.addWidget(self.detail)
        column.addStretch()
        for label in (self.glyph, self.mark, self.title, self.detail):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        theme.bind(self, self.restyle)
        self.toggled.connect(lambda _on: self.restyle(theme.colours()))

    def restyle(self, c: theme.Colours) -> None:
        on = self.isChecked()
        ink = c.accent if on else c.secondary
        self.glyph.setPixmap(theme.icon(self.icon_name, 28, ink).pixmap(QSize(28, 28)))
        self.mark.setText("●" if on else "○")
        self.mark.setStyleSheet(f"color: {c.accent if on else c.tertiary}; font-size: 18px;")

    def sizeHint(self) -> QSize:
        return self.column.sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.column.minimumSize()


def field(text: str = "", placeholder: str = "") -> QLineEdit:
    line = QLineEdit(text)
    line.setObjectName("field")
    line.setPlaceholderText(placeholder)
    line.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)  # the style draws the ring
    return line


def primary(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setDefault(True)
    return button


def button_row(*buttons: QPushButton, left: tuple[QPushButton, ...] = ()) -> QHBoxLayout:
    # Secondary buttons on the left, the main ones on the right.
    row = QHBoxLayout()
    for b in left:
        row.addWidget(b)
    row.addStretch()
    for b in buttons:
        row.addWidget(b)
    return row


def page_layout(page: QWidget) -> QVBoxLayout:
    named(page, "page")
    # A plain QWidget draws a style-sheet background only with this (else a
    # tab stayed white in dark mode).
    page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    layout = QVBoxLayout(page)
    layout.setContentsMargins(*PAGE_MARGINS)
    layout.setSpacing(SPACING)
    return layout


def dialog_layout(dialog: QWidget) -> QVBoxLayout:
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(*DIALOG_MARGINS)
    layout.setSpacing(SPACING)
    return layout


def table(headers: list[str], stretch: int) -> QTableWidget:
    widget = named(QTableWidget(0, len(headers)), "plan")
    widget.setHorizontalHeaderLabels(headers)
    header = widget.horizontalHeader()
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    header.setHighlightSections(False)
    for column in range(len(headers)):
        header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    widget.verticalHeader().hide()
    widget.verticalHeader().setDefaultSectionSize(30)
    widget.setShowGrid(False)
    widget.setAlternatingRowColors(True)
    widget.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    widget.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    widget.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
    return widget


@contextmanager
def sized_once(widget: QTableWidget) -> Iterator[None]:
    # While filling, columns sized to their contents re-measure every row on
    # each setItem (quadratic in rows); pause that, then size them once.
    header = widget.horizontalHeader()
    modes = [header.sectionResizeMode(c) for c in range(header.count())]
    for column, mode in enumerate(modes):
        if mode == QHeaderView.ResizeMode.ResizeToContents:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
    try:
        yield
    finally:
        for column, mode in enumerate(modes):
            header.setSectionResizeMode(column, mode)


POPUP_WIDTH = 420   # every pop-up's text column, so they all look alike (user, 2026-12-22)


class Popup(QMessageBox):
    # Every pop-up in the app: the same width and plain text, a short bold
    # line (text) and the detail beneath it (setInformativeText).
    def __init__(self, icon: QMessageBox.Icon, title: str, text: str,
                 buttons: QMessageBox.StandardButton = QMessageBox.StandardButton.NoButton,
                 parent: QWidget | None = None):
        super().__init__(icon, title, text, buttons, parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setStyleSheet(f"QLabel#qt_msgbox_label, QLabel#qt_msgbox_informativelabel "
                           f"{{ min-width: {POPUP_WIDTH}px; max-width: {POPUP_WIDTH}px; }}")


def message(parent: QWidget, title: str, text: str,
            icon: QMessageBox.Icon = QMessageBox.Icon.Warning) -> QMessageBox:
    # A sheet-style message: a traceback goes under Show Details. Returned
    # unopened, so the caller can exec() it (and a test can see it).
    box = Popup(icon, title, title, QMessageBox.StandardButton.Ok, parent)
    if "Traceback" in text:
        box.setInformativeText("Something went wrong. Details below.")
        box.setDetailedText(text)
    else:
        box.setInformativeText(text)
    return box
