# Shared appearance for app-owned widgets and dialogs. Controls share the
# neutral surfaces and accent colours (the accent chosen in App Settings, Tan by
# default); macOS still owns window chrome, the menu bar and system file pickers.
# No appearance IO: the choice is read and saved elsewhere.

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Callable

from PySide6.QtCore import QByteArray, QEvent, QObject, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QKeyEvent, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QWidget

from pbm.accent import ACCENTS, DEFAULT, Accent, choice as accent_choice
from pbm.gui.control_style import stylesheet as control_styles
from pbm.gui.icons import APP, SVG


@dataclass(frozen=True)
class NeutralColours:
    text: str
    secondary: str
    tertiary: str
    window: str
    sidebar: str
    card: str
    row_hover: str
    hairline: str
    red: str
    green: str
    orange: str
    field: str
    disabled: str
    pressed: str
    control_border: str
    button: str
    button_hover: str


@dataclass(frozen=True)
class Colours(NeutralColours):
    accent: str
    accent_text: str
    accent_hover: str
    accent_pressed: str
    emphasis: str
    focus: str
    selection: str
    selection_text: str
    progress_fill: str
    progress_track: str


LIGHT_NEUTRALS = NeutralColours(
    text="#141414", secondary="#545454", tertiary="#6e6e6e", window="#f5f5f5",
    sidebar="#ffffff", card="#f1f1f1", row_hover="#e9e9e9", hairline="#e0e0e0",
    red="#b42318", green="#24723c", orange="#915300", field="#fafafa",
    disabled="#888888", pressed="#d0d0d0", control_border="#b8b8b8",
    button="#e4e4e4", button_hover="#dadada")
DARK_NEUTRALS = NeutralColours(
    text="#e8eaed", secondary="#b0b0b0", tertiary="#8a8a8a", window="#232323",
    sidebar="#1a1a1a", card="#1c1c1c", row_hover="#303030", hairline="#3e3e3e",
    red="#ff8b83", green="#68c98b", orange="#e7b369", field="#181818",
    disabled="#858585", pressed="#414141", control_border="#555555",
    button="#2e2e2e", button_hover="#383838")
# The default accent; the chosen one is the application's "pbmAccent" property.
TAN = ACCENTS[DEFAULT]


def contrast(first: QColor, second: QColor) -> float:
    def luminance(colour: QColor) -> float:
        values = (colour.redF(), colour.greenF(), colour.blueF())
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values]
        return sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))
    low, high = sorted((luminance(first), luminance(second)))
    return (high + .05) / (low + .05)


def lightness(colour: QColor, value: float) -> QColor:
    return QColor.fromHslF(max(0.0, colour.hslHueF()), colour.hslSaturationF(),
                           max(0.0, min(1.0, value)))


def readable(ink: QColor, surfaces: tuple[QColor, ...], minimum: float, dark: bool) -> str:
    start, end = ink.lightnessF(), 1.0 if dark else 0.0
    for step in range(1001):
        candidate = QColor(lightness(ink, start + (end - start) * step / 1000).name())
        if all(contrast(candidate, surface) >= minimum for surface in surfaces):
            return candidate.name()
    return candidate.name()


def shifted(fill: QColor, ink: QColor, distance: float) -> str:
    direction = -1 if ink.lightnessF() > fill.lightnessF() else 1
    for sign in (direction, -direction):
        candidate = QColor(lightness(fill, fill.lightnessF() + sign * distance).name())
        if candidate != fill and contrast(candidate, ink) >= contrast(fill, ink):
            return candidate.name()
    inward = -1 if fill.lightnessF() > .5 else 1
    return lightness(fill, fill.lightnessF() + inward * distance * 2).name()


def blended(fill: QColor, surface: QColor, alpha: float) -> QColor:
    return QColor(*(round(alpha * a + (1 - alpha) * b) for a, b in
                    zip((fill.red(), fill.green(), fill.blue()),
                        (surface.red(), surface.green(), surface.blue()))))


@lru_cache(maxsize=16)
def derive_colours(neutral: NeutralColours, accent: Accent, dark: bool) -> Colours:
    fill = QColor(accent.dark_fill if dark else accent.light_fill)
    ink = QColor(accent.dark_ink if dark else accent.light_ink)
    surfaces = tuple(QColor(s) for s in (neutral.window, neutral.sidebar, neutral.card,
                                        neutral.field))
    emphasis_base = fill if fill.hslSaturationF() > .01 else QColor(accent.light_fill)
    emphasis = readable(lightness(emphasis_base, .68 if dark else .38), surfaces, 4.5, dark)
    focus_base = lightness(fill, min(.78, fill.lightnessF())) if dark else fill
    selection = blended(fill, QColor(neutral.window), .18)
    progress_track = neutral.hairline
    progress_fill = readable(fill, (QColor(progress_track),), 3.0, dark)
    return Colours(**asdict(neutral), accent=fill.name(), accent_text=ink.name(),
                   accent_hover=shifted(fill, ink, .065),
                   accent_pressed=shifted(fill, ink, .125), emphasis=emphasis,
                   focus=readable(focus_base, surfaces, 3.0, dark), selection=selection.name(),
                   selection_text=readable(QColor(neutral.text), (selection,), 4.5, dark),
                   progress_fill=progress_fill, progress_track=progress_track)


LIGHT = derive_colours(LIGHT_NEUTRALS, TAN, False)
DARK = derive_colours(DARK_NEUTRALS, TAN, True)

# One hue per backup status, after the macOS system colours. Keys are the
# status names the model uses (pbm.status, Phase 1).
NEUTRAL_HUE = "#8e8e93"
STATUS_HUES = {
    "running": "#007aff",
    "stalled": "#d4a000",   # yellow, darker than the system's so it reads on white
    "completed": "#34c759",
    "up_to_date": "#34c759",
    "waiting": "#007aff",
    "checking": "#007aff",
    "failed": "#ff3b30",
    "interrupted": "#ff9500",
    "stopped": NEUTRAL_HUE,
    "paused": NEUTRAL_HUE,
    "idle": NEUTRAL_HUE,
    "unknown": NEUTRAL_HUE,
    "unavailable": NEUTRAL_HUE,   # not a failure: the destination wasn't there
    'source_unavailable': NEUTRAL_HUE,
    'warning': '#d4a000',
}


def status_hue(status: str) -> str:
    return STATUS_HUES.get(status, NEUTRAL_HUE)


def is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def accent() -> Accent:
    app = QApplication.instance()
    return ACCENTS[accent_choice(app.property("pbmAccent") if app else None)]


def colours() -> Colours:
    dark = is_dark()
    return derive_colours(DARK_NEUTRALS if dark else LIGHT_NEUTRALS, accent(), dark)


def set_accent(choice: str) -> None:
    # Re-theme every open window at once with the accent `choice` (an id).
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setProperty("pbmAccent", accent_choice(choice))
        apply(app)


def badge_colours(hue: str) -> tuple[QColor, QColor]:
    base = QColor(hue)
    dark, c = is_dark(), colours()
    fill = QColor(base)
    fill.setAlphaF(.22 if dark else .14)
    surfaces = tuple(blended(base, QColor(surface), fill.alphaF()) for surface in
                     (c.window, c.card, c.sidebar, c.field))
    ink = readable(base, surfaces, 4.5, dark)
    return QColor(ink), fill


def badge_style(hue: str) -> str:
    text, fill = badge_colours(hue)
    return (f"color: {text.name()}; background: rgba({fill.red()},{fill.green()},{fill.blue()},"
            f"{fill.alpha()}); border-radius: 9px; padding: 2px 9px; font-weight: 600;")


def icon(name: str, size: int = 18, colour: str | None = None,
         checked: str | None = None) -> QIcon:
    # A monochrome icon from icons.SVG, drawn in the text colour (or the given
    # one) at 1x and 2x, with a dimmed copy for the disabled state.
    colour = colour or colours().text
    result = QIcon()
    states = [(QIcon.State.Off, colour)]
    if checked is not None:
        states.append((QIcon.State.On, checked))
    for state, ink in states:
        for ratio in (1, 2):
            for mode, alpha in ((QIcon.Mode.Normal, 1.0), (QIcon.Mode.Disabled, 0.35)):
                svg = SVG[name].replace("currentColor", ink)
                renderer = QSvgRenderer(QByteArray(svg.encode()))
                pixmap = QPixmap(QSize(size, size) * ratio)
                pixmap.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pixmap)
                painter.setOpacity(alpha)
                renderer.render(painter, QRectF(0, 0, size * ratio, size * ratio))
                painter.end()
                pixmap.setDevicePixelRatio(ratio)
                result.addPixmap(pixmap, mode, state)
    return result


APP_ICON_SIZES = (16, 32, 64, 128, 256, 512, 1024)


def app_icon() -> QIcon:
    # The full-colour app icon (icons.APP) for the Dock and the windows, at
    # each size macOS asks for.
    renderer = QSvgRenderer(QByteArray(APP.encode()))
    result = QIcon()
    for size in APP_ICON_SIZES:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        result.addPixmap(pixmap)
    return result


def style_sheet() -> str:
    c = colours()
    return control_styles(c, is_dark()) + f"""
    #page, #empty, #windowBody {{ background: {c.window}; }}
    #backupSidebar {{ background: {c.sidebar}; border-right: 1px solid {c.hairline}; }}
    #backupList {{ background: transparent; color: {c.text}; border: none; outline: none; }}
    #backupList::item {{ padding: 8px 6px; border-radius: 6px; }}
    #backupList::item:hover {{ background: {c.row_hover}; }}
    #backupList::item:selected {{ background: {c.accent}; color: {c.accent_text}; }}
    #empty {{ color: {c.tertiary}; font-size: 15px; }}
    QSplitter::handle {{ background: {c.hairline}; }}
    QSplitter::handle:horizontal {{ width: 1px; }}
    #sidebarSplit::handle {{ background: transparent; }}
    #sidebarSplit::handle:horizontal {{ width: 5px; }}
    #pageTitle {{ font-size: 22px; font-weight: 600; color: {c.text}; }}
    #dialogTitle {{ font-size: 17px; font-weight: 600; color: {c.text}; }}
    #sectionTitle {{ font-size: 13px; font-weight: 600; color: {c.text}; }}
    #secondary {{ color: {c.secondary}; }}
    #factKey {{ color: {c.secondary}; }}
    #bigNumber {{ font-size: 28px; font-weight: 700; color: {c.text}; }}
    #inset {{ background: {c.card}; border: 1px solid {c.hairline};
               border-radius: 12px; }}
    #insetRow {{ border: none; border-top: 1px solid {c.hairline}; }}
    #choiceTile {{ background: {c.card}; border: 1px solid {c.hairline}; border-radius: 12px;
        padding: 0; color: {c.text}; }}
    #choiceTile:hover {{ background: {c.row_hover}; }}
    #choiceTile:checked, #choiceTile:checked:hover, #choiceTile:checked:pressed,
    #choiceTile:checked:disabled {{
        background: {blended(QColor(c.accent), QColor(c.card), 0.14).name()};
        border: 2px solid {c.accent}; }}
    #choiceTile[keyboardFocus="true"]:focus {{ border-color: {c.focus}; }}
    #choiceTitle {{ font-size: 15px; font-weight: 600; color: {c.text}; }}
    #callout {{ background: {c.card}; border-radius: 10px; color: {c.secondary}; }}
    #warningCallout {{ background: rgba(255,149,0,{0.18 if is_dark() else 0.10});
                       border-radius: 10px; color: {c.text}; }}
    #dangerCallout {{ background: rgba(255,59,48,{0.20 if is_dark() else 0.09});
                      border-radius: 10px; color: {c.text}; }}
    #plan {{ background: {c.window}; alternate-background-color: {c.card};
             border: 1px solid {c.hairline}; border-radius: 10px; gridline-color: transparent;
             selection-background-color: {c.selection}; selection-color: {c.selection_text}; }}
    #plan QHeaderView::section {{ background: {c.window}; color: {c.secondary}; border: none;
             border-bottom: 1px solid {c.hairline}; padding: 6px 8px; font-weight: 600; }}
    #plan QHeaderView {{ background: transparent; }}
    #plan QHeaderView::section:first {{ border-top-left-radius: 9px; }}
    #plan QHeaderView::section:last {{ border-top-right-radius: 9px; }}
    #plan::item {{ padding: 4px 8px; }}
    #tile {{ background: {c.card}; border-radius: 10px; }}
    #tileNumber {{ font-size: 22px; font-weight: 700; color: {c.text}; }}
    #tileLabel {{ color: {c.secondary}; font-size: 12px; }}
    #small {{ color: {c.tertiary}; font-size: 11px; }}
    #log {{ font-family: Menlo; font-size: 12px; background: {c.card}; color: {c.text};
            border: 1px solid {c.hairline}; border-radius: 10px; padding: 6px;
            selection-background-color: {c.selection}; selection-color: {c.selection_text}; }}
    #paneBar {{ background: {c.window}; border-bottom: 1px solid {c.hairline}; }}
    #pane {{ border: none; border-radius: 8px; padding: 5px 12px 4px 12px; color: {c.secondary};
             font-size: 12px; background: transparent; }}
    #pane:hover {{ background: {c.row_hover}; }}
    #pane:checked {{ background: {c.accent}; color: {c.accent_text}; }}
    #pane[keyboardFocus="true"]:focus {{ border: 1px solid {c.focus}; }}
    #pane[keyboardFocus="true"]:checked:focus {{ border-color: {c.accent_text}; }}
    #plan[keyboardFocus="true"]:focus, #backupList[keyboardFocus="true"]:focus,
    #log[keyboardFocus="true"]:focus {{ border: 1px solid {c.focus}; }}
    #calloutText {{ color: {c.text}; background: transparent; }}
    #tileNumber[tone="danger"] {{ color: {c.red}; }}
    #dangerButton {{ background: {c.red}; color: {"#141414" if is_dark() else "#ffffff"}; }}
    #dangerButton:hover {{ background: {shifted(QColor(c.red), QColor("#141414" if is_dark() else
                                                    "#ffffff"), .065)}; }}
    #dangerButton:pressed {{ background: {shifted(QColor(c.red), QColor("#141414" if is_dark() else
                                                      "#ffffff"), .125)}; }}
    #dangerButton[keyboardFocus="true"]:focus {{
        border-color: {"#141414" if is_dark() else "#ffffff"}; }}
    #dangerButton:disabled {{ color: {c.disabled}; background: {c.button}; }}
    QStatusBar {{ color: {c.secondary}; font-size: 12px; background: {c.sidebar};
                  border-top: 1px solid {c.hairline}; }}
    QStatusBar::item {{ border: none; }}
    """


class Appearance(QObject):
    """Widget-owned rendering, updated on appearance changes, never refresh ticks."""
    def __init__(self, widget: QWidget, render: Callable[[Colours], None]):
        super().__init__(widget)
        self.render = render
        render(colours())


def bind_badge(widget: QWidget, hue: str) -> None:
    bind(widget, lambda c: widget.setStyleSheet(badge_style(hue)))


def bind(widget: QWidget, render: Callable[[Colours], None]) -> None:
    Appearance(widget, render)


def property_changed(widget: QWidget, name: str, value: str | bool) -> None:
    # Re-polish only on an actual presentation transition, never each tick.
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


class KeyboardFocus(QObject):
    """Observe only the focused widget; no application-wide event filter."""
    def __init__(self, app: QApplication):
        super().__init__(app)
        app.focusChanged.connect(self.changed)
        self.changed(None, app.focusWidget())

    def changed(self, previous: QWidget | None, current: QWidget | None) -> None:
        if previous is not None:
            previous.removeEventFilter(self)
        if current is not None:
            current.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
            current.installEventFilter(self)
            property_changed(current, "keyboardFocus", current.window().testAttribute(
                Qt.WidgetAttribute.WA_KeyboardFocusChange))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(watched, QWidget):
            if event.type() == QEvent.Type.MouseButtonPress:
                property_changed(watched, "keyboardFocus", False)
            elif isinstance(event, QKeyEvent) and event.key() not in (
                    Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
                property_changed(watched, "keyboardFocus", True)
        return False


def application_palette(c: Colours) -> QPalette:
    palette = QPalette()
    values = {QPalette.ColorRole.Window: c.window, QPalette.ColorRole.WindowText: c.text,
              QPalette.ColorRole.Base: c.field, QPalette.ColorRole.AlternateBase: c.card,
              QPalette.ColorRole.Text: c.text, QPalette.ColorRole.Button: c.button,
              QPalette.ColorRole.ButtonText: c.text, QPalette.ColorRole.Highlight: c.selection,
              QPalette.ColorRole.HighlightedText: c.selection_text,
              QPalette.ColorRole.PlaceholderText: c.secondary,
              QPalette.ColorRole.ToolTipBase: c.card, QPalette.ColorRole.ToolTipText: c.text,
              QPalette.ColorRole.Link: c.emphasis, QPalette.ColorRole.Accent: c.accent}
    for role, value in values.items():
        palette.setColor(role, QColor(value))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText,
                 QPalette.ColorRole.ButtonText, QPalette.ColorRole.PlaceholderText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(c.disabled))
    return palette


def apply(app: QApplication | None = None) -> None:
    target = app or QApplication.instance()
    if not isinstance(target, QApplication):
        return
    if not target.property("pbmFocusConnected"):
        target.setProperty("pbmFocusConnected", True)
        KeyboardFocus(target)
    c = colours()
    target.setPalette(application_palette(c))
    target.setStyleSheet(style_sheet())
    for widget in target.allWidgets():
        for binding in widget.findChildren(Appearance,
                options=Qt.FindChildOption.FindDirectChildrenOnly):
            binding.render(c)
