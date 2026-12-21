"""What's included and the sidecar metadata (Phase 9): controls only, no IO.

BackupOptions owns reading and saving; this widget shows Options and reports edits.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget

from pbm.settings import Options
from pbm.gui.widgets import Inset, key_cell, muted, section

# (settings value, words) for each choice, in the pop-up menu's order.
RAW_PAIRS = (("both", "RAW and JPEG"), ("raw", "RAW only"), ("jpeg", "JPEG only"))
LIVE = ((True, "Photo and video"), (False, "Photo only"))
BURSTS = (("all", "Every photo in the burst"), ("selected", "The chosen photo only"))
EDITED = (("both", "Original and edited"), ("original", "Original only"),
          ("edited", "Edited version only"))
INCLUDED_NOTE = ("These apply to new exports. Files already in the export folder stay where "
                 "they are.")
METADATA_NOTE = ("Changing these rewrites the sidecar of every photo they affect on the next run, "
                 "which can be most of the library.")


def chosen_text(albums: tuple[str, ...]) -> str:
    if not albums:
        return "All photos"
    shown = ", ".join(albums[:4])
    return f"Only {shown}" + (f" and {len(albums) - 4} more" if len(albums) > 4 else "")


class SelectionOptions(QWidget):
    edited = Signal()

    def __init__(self, choose_albums: Callable[[], None] = lambda: None) -> None:
        super().__init__()
        self.loading = False
        self.albums: tuple[str, ...] = ()
        self.saved = Options()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(section("What's included"))
        self.photos = QLabel("All photos")
        self.photos.setWordWrap(True)
        self.photos.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.choose = QPushButton("Choose…")
        self.choose.clicked.connect(choose_albums)
        self.skip_shared = QCheckBox("Skip shared albums")
        self.skip_shared.setChecked(True)
        self.raw_pairs = self.combo(RAW_PAIRS)
        self.live = self.combo(LIVE)
        self.bursts = self.combo(BURSTS)
        self.edited_photos = self.combo(EDITED)
        included = Inset(form=True)
        included.add_row(key_cell("Photos", top=False), self.photos, self.choose, stretch=1)
        for title, combo in (("RAW+JPEG pairs", self.raw_pairs), ("Live Photos", self.live),
                             ("Bursts", self.bursts), ("Edited photos", self.edited_photos)):
            included.add_row(key_cell(title, top=False), combo, QWidget(), stretch=2)
        included.add_row(self.skip_shared, stretch=0)
        layout.addWidget(included)
        self.included_note = muted(INCLUDED_NOTE)
        layout.addWidget(self.included_note)
        layout.addSpacing(6)

        layout.addWidget(section("Metadata"))
        self.sidecar = QCheckBox("Write an XMP sidecar beside each photo")
        self.album_keywords = QCheckBox("Album names as keywords")
        self.person_keywords = QCheckBox("People as keywords")
        metadata = Inset(form=True)
        for box in (self.sidecar, self.album_keywords, self.person_keywords):
            box.setChecked(True)
            metadata.add_row(box, stretch=0)
        layout.addWidget(metadata)
        self.metadata_note = muted("Sidecars hold each photo's title, description, keywords, "
                                   "people, place and dates, and mark favourites with the "
                                   "keyword Favourite.")
        layout.addWidget(self.metadata_note)
        layout.addSpacing(6)
        for box in (self.skip_shared, self.sidecar, self.album_keywords, self.person_keywords):
            box.toggled.connect(self.changed)
        self.set_enabled(False)

    def combo(self, choices: tuple) -> QComboBox:
        box = QComboBox()
        box.addItems([words for _, words in choices])
        box.currentIndexChanged.connect(self.changed)
        return box

    # --- Options in, Options out ------------------------------------------------------

    def show_options(self, options: Options) -> None:
        self.loading = True
        self.saved = options
        self.albums = options.albums
        self.skip_shared.setChecked(options.skip_shared_albums)
        for combo, choices, value in ((self.raw_pairs, RAW_PAIRS, options.raw_pairs),
                                      (self.live, LIVE, options.live_videos),
                                      (self.bursts, BURSTS, options.bursts),
                                      (self.edited_photos, EDITED, options.edited)):
            combo.setCurrentIndex([v for v, _ in choices].index(value))
        self.sidecar.setChecked(options.xmp_sidecar)
        self.album_keywords.setChecked(options.album_keywords)
        self.person_keywords.setChecked(options.person_keywords)
        self.loading = False
        self.show_state()

    def apply(self, options: Options) -> Options:
        return replace(options, skip_shared_albums=self.skip_shared.isChecked(),
                       raw_pairs=RAW_PAIRS[self.raw_pairs.currentIndex()][0],
                       live_videos=LIVE[self.live.currentIndex()][0],
                       bursts=BURSTS[self.bursts.currentIndex()][0],
                       edited=EDITED[self.edited_photos.currentIndex()][0],
                       xmp_sidecar=self.sidecar.isChecked(),
                       album_keywords=self.album_keywords.isChecked(),
                       person_keywords=self.person_keywords.isChecked(),
                       albums=self.albums)

    def set_albums(self, albums: tuple[str, ...]) -> None:
        self.albums = albums
        self.changed()

    # --- what's on screen -------------------------------------------------------------

    def changed(self, *_: object) -> None:
        self.show_state()
        if not self.loading:
            self.edited.emit()

    def show_state(self) -> None:
        self.photos.setText(chosen_text(self.albums))
        sidecar = self.sidecar.isChecked()
        for box in (self.album_keywords, self.person_keywords):
            box.setEnabled(sidecar and self.sidecar.isEnabled())
        now = self.apply(self.saved)
        metadata_changed = any(getattr(now, key) != getattr(self.saved, key) for key in
                               ("xmp_sidecar", "album_keywords", "person_keywords"))
        self.metadata_note.setText(METADATA_NOTE if metadata_changed else (
            "Sidecars hold each photo's title, description, keywords, people, place and dates, "
            "and mark favourites with the keyword Favourite." if sidecar else
            "No sidecars: new exports have no .xmp beside them. Existing sidecars stay, "
            "no longer updated."))

    def set_enabled(self, enabled: bool, selection: bool = True) -> None:
        # `selection`: the installed script reads the Phase 9 keys.
        self.skip_shared.setEnabled(enabled)
        later = enabled and selection
        for widget in (self.choose, self.raw_pairs, self.live, self.bursts, self.edited_photos,
                       self.sidecar):
            widget.setEnabled(later)
            widget.setToolTip("" if selection else "Install the update first to change this")
        for box in (self.album_keywords, self.person_keywords):
            box.setEnabled(later and self.sidecar.isChecked())
