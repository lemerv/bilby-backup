"""The built-in accent colours; no Qt, no IO.

Light mode puts white ink on the colour (asked for by the
user 2026-11-15; its contrast is lower than body text's 4.5, at least 2.8); dark
mode uses a white fill with dark ink.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Accent:
    id: str
    name: str
    light_fill: str
    light_ink: str
    dark_fill: str = "#ffffff"
    dark_ink: str = "#141414"


DEFAULT = "tan"
ACCENTS = {a.id: a for a in (
    Accent("tan", "Tan", "#c68e6e", "#ffffff"),
    Accent("sand", "Sand", "#b99369", "#ffffff"),
    Accent("dusty-pink", "Dusty pink", "#c88999", "#ffffff"),
    Accent("heather", "Heather", "#b889c8", "#ffffff"),
    Accent("lavender", "Lavender", "#a092cc", "#ffffff"),
    Accent("dusty-blue", "Dusty blue", "#819cc4", "#ffffff"),
    Accent("eucalyptus", "Eucalyptus", "#50aa8c", "#ffffff"),
)}


def choice(value: object) -> str:
    # A known accent's id, or the default.
    return value if isinstance(value, str) and value in ACCENTS else DEFAULT
