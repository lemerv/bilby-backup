"""The sidebar's source and destination: names, which Finder icon, and reading it."""
import sys

import pytest

from pbm import config, place_icons, settings

HOME = "/Users/someone"
CLOUD = HOME + config.ICLOUD_DRIVE


def test_photos_source_is_the_photos_library():
    place = place_icons.source(settings.Options())
    assert place.text == "Photos library"
    assert place.icon == config.PHOTOS_APP


def test_folder_source_uses_the_folders_own_icon_and_name():
    place = place_icons.source(settings.Options(kind="folder", source=HOME + "/Desktop/Test"))
    assert place.text == "Test"
    assert place.icon == HOME + "/Desktop/Test"
    assert place.fallback == config.FOLDER_ICON
    assert place.full == HOME + "/Desktop/Test"


@pytest.mark.parametrize("path, text, icon, fallback", [
    (CLOUD + "# Pictures/Export", "Export", config.ICLOUD_DRIVE_ICON, ""),
    (CLOUD.rstrip("/"), "iCloud Drive", config.ICLOUD_DRIVE_ICON, ""),
    ("/Volumes/PhotoSSD/Photos Export", "Photos Export", "/Volumes/PhotoSSD",
     config.EXTERNAL_DISK_ICON),
    ("/Volumes/PhotoSSD", "PhotoSSD", "/Volumes/PhotoSSD", config.EXTERNAL_DISK_ICON),
    (HOME + "/Backups/Test", "Test", config.STARTUP_DISK, ""),
    ("/", "/", config.STARTUP_DISK, ""),
])
def test_destination_icon_is_the_place_it_is_on(path, text, icon, fallback):
    place = place_icons.destination(path)
    assert (place.text, place.icon, place.fallback, place.full) == (text, icon, fallback, path)


mac = pytest.mark.skipif(sys.platform != "darwin", reason="Finder icons come from macOS")


@mac
def test_reads_a_finder_icon_as_png(tmp_path):
    data = place_icons.icon_png(place_icons.destination(str(tmp_path)))
    assert data.startswith(b"\x89PNG")


@mac
def test_a_place_not_there_now_uses_its_stand_in():
    gone = place_icons.destination("/Volumes/No Such Drive 7f3a/Photos")
    assert gone.fallback
    assert place_icons.icon_png(gone).startswith(b"\x89PNG")


def test_nothing_to_show_gives_no_bytes():
    nothing = place_icons.Place("x", "/no/such/path/7f3a", "", "x")
    assert place_icons.icon_png(nothing) == b""
