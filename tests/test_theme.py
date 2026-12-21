"""Presentation regressions: actual contrast, palette, bindings and input focus."""
from dataclasses import replace
from pathlib import Path
import tomllib

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from pbm.gui import theme
from pbm.gui.widgets import Callout, status_badge


@pytest.mark.parametrize('choice', list(theme.ACCENTS))
@pytest.mark.parametrize('dark', [False, True])
def test_readable_tokens_and_status_badges(qapp, monkeypatch, dark, choice):
    monkeypatch.setattr(theme, 'is_dark', lambda: dark)
    monkeypatch.setattr(theme, 'accent', lambda: theme.ACCENTS[choice])
    c = theme.colours()
    surfaces = [QColor(s) for s in (c.window, c.card, c.sidebar, c.field)]
    for ink in (c.text, c.secondary, c.tertiary, c.emphasis):
        assert min(theme.contrast(QColor(ink), s) for s in surfaces) >= 4.5
    assert min(theme.contrast(QColor(c.focus), s) for s in surfaces) >= 3
    # White on the light accents is the user's choice (2026-11-15): at least 2.8.
    for fill in (c.accent, c.accent_hover, c.accent_pressed):
        assert theme.contrast(QColor(c.accent_text), QColor(fill)) >= (4.5 if dark else 2.79)
    assert c.accent_text == ('#141414' if dark else '#ffffff')
    assert theme.contrast(QColor(c.selection_text), QColor(c.selection)) >= 4.5
    assert theme.contrast(QColor(c.progress_fill), QColor(c.progress_track)) >= 3
    # Semantic log text, tile counts and destructive actions stay readable.
    for ink in (c.red, c.orange, c.green):
        assert min(theme.contrast(QColor(ink), s) for s in surfaces) >= 4.5
    for hue in theme.STATUS_HUES.values():
        ink, fill = theme.badge_colours(hue)
        for surface in surfaces:
            behind = theme.blended(fill, surface, fill.alphaF())
            assert theme.contrast(ink, behind) >= 4.5


def test_default_tan_and_pure_accent_derivation(qapp):
    assert theme.LIGHT.accent == '#c68e6e' and theme.LIGHT.accent_text == '#ffffff'
    assert theme.DARK.accent == '#ffffff'
    assert theme.derive_colours(theme.LIGHT_NEUTRALS, theme.TAN, False) is theme.LIGHT
    assert theme.accent() is theme.TAN
    unusual = replace(theme.TAN, light_fill='#8539a0', light_ink='#ffffff')
    colours = theme.derive_colours(theme.LIGHT_NEUTRALS, unusual, False)
    assert colours.window == theme.LIGHT.window
    assert colours.accent != theme.LIGHT.accent
    assert theme.contrast(QColor(colours.emphasis), QColor(colours.card)) >= 4.5


@pytest.mark.parametrize('dark', [False, True])
def test_application_palette_including_disabled(qapp, monkeypatch, dark):
    monkeypatch.setattr(theme, 'is_dark', lambda: dark)
    theme.apply(qapp)
    c = theme.colours()
    palette = qapp.palette()
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        assert palette.color(group, QPalette.ColorRole.Window).name() == c.window
        assert palette.color(group, QPalette.ColorRole.Text).name() == c.text
        assert palette.color(group, QPalette.ColorRole.HighlightedText).name() == c.selection_text
    assert palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text).name() == c.disabled
    assert c.disabled != c.text


def test_retained_bindings_follow_appearance(qapp, monkeypatch):
    monkeypatch.setattr(theme, 'is_dark', lambda: False)
    callout = Callout('A warning', 'warning')
    badge = status_badge('running')
    before = badge.styleSheet()
    glyph = next(label for label in callout.findChildren(QLabel) if label is not callout.text)
    before_icon = glyph.pixmap().toImage()
    monkeypatch.setattr(theme, 'is_dark', lambda: True)
    theme.apply(qapp)
    assert badge.styleSheet() != before
    assert badge.text() == 'Running' and callout.text.text() == 'A warning'
    assert callout.findChildren(theme.Appearance)
    assert glyph.pixmap().toImage() != before_icon
    badge.deleteLater()
    callout.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize('dark', [False, True])
def test_keyboard_focus_without_mouse_rings(qapp, monkeypatch, dark):
    monkeypatch.setattr(theme, 'is_dark', lambda: dark)
    theme.apply(qapp)
    host = QWidget()
    column = QVBoxLayout(host)
    controls = [QPushButton('Default'), QPushButton('Checked'), QCheckBox('Check'),
                QLineEdit(), QComboBox()]
    controls[0].setDefault(True)
    controls[1].setCheckable(True)
    controls[1].setChecked(True)
    controls[-1].addItems(['Daily', 'Weekly'])
    for widget in controls:
        widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        column.addWidget(widget)
    host.show()
    host.activateWindow()
    qapp.processEvents()
    hints = qapp.styleHints()
    previous_tabs = hints.tabFocusBehavior()
    hints.setTabFocusBehavior(Qt.TabFocusBehavior.TabFocusAllControls)
    controls[-1].setFocus(Qt.FocusReason.MouseFocusReason)
    for widget in controls:
        QTest.keyClick(host.focusWidget(), Qt.Key.Key_Tab)
        qapp.processEvents()
        assert QApplication.focusWidget() is widget
        assert widget.property('keyboardFocus') is True
        focused = widget.grab().toImage()
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        if isinstance(widget, QComboBox):
            widget.hidePopup()
        qapp.processEvents()
        assert widget.property('keyboardFocus') is False
        mouse = widget.grab().toImage()
        assert focused != mouse
        # Repeated click on the already focused widget keeps the ring off.
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        assert widget.property('keyboardFocus') is False
        if isinstance(widget, QComboBox):
            widget.hidePopup()
            host.activateWindow()
            qapp.processEvents()
            widget.setFocus(Qt.FocusReason.MouseFocusReason)
            qapp.processEvents()
        # A key can change input mode without changing the focused widget.
        QTest.keyClick(widget, Qt.Key.Key_A)
        assert widget.property('keyboardFocus') is True
        if isinstance(widget, QComboBox):
            widget.hidePopup()
    hints.setTabFocusBehavior(previous_tabs)
    host.close()
    host.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_unchanged_presentation_does_not_repolish(qapp):
    widget = QPushButton('No flashing')
    theme.property_changed(widget, 'tone', 'danger')

    class Events(QWidget):
        def __init__(self):
            super().__init__()
            self.changes = 0

        def eventFilter(self, watched, event):
            if event.type() in (QEvent.Type.PolishRequest, QEvent.Type.DynamicPropertyChange,
                                QEvent.Type.StyleChange):
                self.changes += 1
            return False

    events = Events()
    widget.installEventFilter(events)
    for _ in range(4):
        theme.property_changed(widget, 'tone', 'danger')
    assert events.changes == 0
    widget.deleteLater()
    events.deleteLater()


def test_packaged_indicators_render_and_have_no_cache(qapp):
    from PySide6.QtSvg import QSvgRenderer
    root = Path(theme.__file__).parent / 'indicators'
    project = Path(__file__).parents[1]
    package_data = tomllib.loads((project / 'pyproject.toml').read_text())['tool']['setuptools'][
        'package-data']['pbm']
    assert 'gui/indicators/*.svg' in package_data
    assert len(list(root.glob('*.svg'))) == 6
    for path in root.glob('*.svg'):
        assert QSvgRenderer(str(path)).isValid()
    for dark in (False, True):
        from pbm.gui.control_style import stylesheet
        text = stylesheet(theme.DARK if dark else theme.LIGHT, dark)
        assert str(root) in text and 'Caches' not in text


def test_set_accent_rethemes_and_unknown_falls_back(qapp, monkeypatch):
    monkeypatch.setattr(theme, 'is_dark', lambda: False)
    try:
        theme.set_accent('eucalyptus')
        assert theme.colours().accent == '#50aa8c'
        assert '#50aa8c' in qapp.styleSheet()
        theme.set_accent('neon')
        assert theme.accent().id == 'tan'
    finally:
        theme.set_accent('tan')
