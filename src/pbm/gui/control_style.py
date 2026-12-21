"""Shared control metrics and states, using the tokens owned by theme."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pbm.gui.theme import Colours


def stylesheet(c: Colours, dark: bool) -> str:
    # Only construct paths: Qt loads shipped package data; Python does no IO.
    assets = Path(__file__).with_name('indicators').as_posix()
    mode = 'dark' if dark else 'light'
    arrow = f'url("{assets}/arrow-{mode}.svg")'
    check = f'url("{assets}/check-{mode}.svg")'
    mixed = f'url("{assets}/mixed-{mode}.svg")'
    return f"""
    QWidget {{ color: {c.text}; selection-background-color: {c.selection};
               selection-color: {c.selection_text}; }}
    QWidget:disabled {{ color: {c.disabled}; }}
    QMainWindow, QDialog, QMessageBox {{ background: {c.window}; }}
    QLabel {{ background: transparent; }}
    QToolBar {{ background: {c.sidebar}; border: none;
        border-bottom: 1px solid {c.hairline}; spacing: 4px; padding: 6px; }}
    QToolBar::separator {{ background: {c.hairline}; width: 1px; margin: 6px; }}
    QPushButton, QToolButton {{ background: {c.button}; color: {c.text};
        border: 1px solid transparent; border-radius: 8px; padding: 6px 9px; font-weight: 500; }}
    QToolButton {{ padding: 4px 6px; }}
    QToolBar QToolButton {{ background: transparent; padding: 6px 8px; }}
    QPushButton:hover, QToolButton:hover {{ background: {c.button_hover}; }}
    QPushButton:pressed, QToolButton:pressed {{ background: {c.pressed}; }}
    QPushButton:default, QPushButton:checked, QToolButton:checked {{
        background: {c.accent}; color: {c.accent_text}; }}
    QPushButton:default {{ font-weight: 600; }}
    QPushButton:default:hover, QPushButton:checked:hover, QToolButton:checked:hover {{
        background: {c.accent_hover}; }}
    QPushButton:default:pressed, QPushButton:checked:pressed, QToolButton:checked:pressed {{
        background: {c.accent_pressed}; }}
    QPushButton[keyboardFocus="true"]:focus, QToolButton[keyboardFocus="true"]:focus {{
        border-color: {c.focus}; }}
    QPushButton[keyboardFocus="true"]:default:focus,
    QPushButton[keyboardFocus="true"]:checked:focus,
    QToolButton[keyboardFocus="true"]:checked:focus {{ border-color: {c.accent_text}; }}
    QPushButton:disabled, QToolButton:disabled {{ background: {c.button}; color: {c.disabled};
        border-color: transparent; }}
    QToolButton::menu-indicator, QPushButton::menu-indicator {{ image: {arrow};
        width: 12px; height: 12px; }}
    QLineEdit, QComboBox, QAbstractSpinBox, QTextEdit, QPlainTextEdit {{
        background: {c.field}; color: {c.text}; border: 1px solid {c.control_border};
        border-radius: 8px; padding: 5px 8px;
        selection-background-color: {c.selection}; selection-color: {c.selection_text}; }}
    QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover {{ border-color: {c.secondary}; }}
    QLineEdit[keyboardFocus="true"]:focus, QComboBox[keyboardFocus="true"]:focus,
    QAbstractSpinBox[keyboardFocus="true"]:focus, QTextEdit[keyboardFocus="true"]:focus,
    QPlainTextEdit[keyboardFocus="true"]:focus {{ border-color: {c.focus}; }}
    QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled,
    QTextEdit:disabled, QPlainTextEdit:disabled {{ background: {c.card}; color: {c.disabled};
        border-color: {c.hairline}; }}
    QComboBox {{ padding-right: 27px; min-height: 18px; }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox::down-arrow {{ image: {arrow}; width: 12px; height: 12px; }}
    QComboBox QAbstractItemView {{ background: {c.card}; color: {c.text}; padding: 4px;
        border: 1px solid {c.hairline}; border-radius: 8px; outline: none;
        selection-background-color: {c.selection}; selection-color: {c.selection_text}; }}
    QComboBox QAbstractItemView::item {{ min-height: 26px; padding: 2px 8px; }}
    QCheckBox, QRadioButton {{ spacing: 7px; background: transparent; padding: 2px 0; }}
    QCheckBox::indicator, QRadioButton::indicator {{ width: 15px; height: 15px;
        background: {c.field}; border: 1px solid {c.secondary}; border-radius: 4px; }}
    QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {c.text}; }}
    QCheckBox::indicator:checked, QCheckBox::indicator:indeterminate {{
        background: {c.accent}; border-color: {c.accent}; image: {check}; }}
    QCheckBox::indicator:indeterminate {{ image: {mixed}; }}
    QCheckBox[keyboardFocus="true"]:focus, QRadioButton[keyboardFocus="true"]:focus {{
        outline: 1px solid {c.focus}; outline-offset: 2px; }}
    QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
        border-color: {c.disabled}; background: {c.card}; }}
    QCheckBox::indicator:checked:disabled, QCheckBox::indicator:indeterminate:disabled {{
        background: {c.disabled}; }}
    QRadioButton::indicator {{ border-radius: 8px; }}
    QAbstractItemView::indicator {{ width: 15px; height: 15px; background: {c.field};
        border: 1px solid {c.secondary}; border-radius: 4px; }}
    QAbstractItemView::indicator:checked {{ background: {c.accent}; border-color: {c.accent};
        image: {check}; }}
    QRadioButton::indicator:checked {{ background: {c.accent}; border: 4px solid {c.field};
        width: 9px; height: 9px; }}
    QProgressBar {{ background: {c.progress_track}; border: none; border-radius: 4px;
        min-height: 8px; max-height: 8px; padding: 0; color: {c.text}; text-align: center; }}
    QProgressBar::chunk {{ background: {c.progress_fill}; border: none; border-radius: 4px; }}
    QScrollBar:vertical {{ width: 10px; background: transparent; margin: 2px; }}
    QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {c.tertiary}; min-height: 28px;
        border-radius: 3px; margin: 0 2px; }}
    QScrollBar::handle:horizontal {{ background: {c.tertiary}; min-width: 28px;
        border-radius: 3px; margin: 2px 0; }}
    QScrollBar::handle:hover {{ background: {c.secondary}; }}
    QScrollBar::handle:pressed {{ background: {c.text}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QAbstractScrollArea::corner {{ background: {c.card}; }}
    QAbstractItemView {{ background: {c.field}; color: {c.text};
        alternate-background-color: {c.card}; border: 1px solid {c.hairline};
        border-radius: 8px; outline: none; selection-background-color: {c.selection};
        selection-color: {c.selection_text}; }}
    QAbstractItemView[keyboardFocus="true"]:focus {{ border-color: {c.focus}; }}
    QMenu {{ background: {c.card}; color: {c.text}; border: 1px solid {c.hairline};
        border-radius: 8px; padding: 5px; }}
    QMenu::item {{ padding: 6px 26px 6px 12px; border: 1px solid transparent;
        border-radius: 5px; }}
    QMenu::item:selected {{ background: {c.selection}; color: {c.selection_text};
        border-color: {c.secondary}; }}
    QMenu::item:disabled {{ color: {c.disabled}; }}
    QMenu::separator {{ height: 1px; background: {c.hairline}; margin: 4px 6px; }}
    QMenu::indicator:checked {{ image: {check}; background: {c.accent}; border-radius: 3px; }}
    QToolTip {{ background: {c.card}; color: {c.text}; border: 1px solid {c.secondary};
        border-radius: 6px; padding: 6px 8px; }}
    """
