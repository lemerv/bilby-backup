"""A backup's source and destination as the sidebar shows them: a short name and
the icon Finder shows for the place (the Photos app, iCloud Drive, the drive,
the folder). Icons come from macOS (NSWorkspace) and are only read; run
`icon_png` on Background, never on the UI thread."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

from pbm import config, settings
from pbm.objc import ERRORS, Rect, Runtime

PNG = 4   # NSBitmapImageFileTypePNG


@dataclass(frozen=True)
class Place:
    text: str       # the final folder's name (or "Photos library")
    icon: str       # the path whose Finder icon stands for the place
    fallback: str   # an .icns to use when that path isn't there now
    full: str       # for the tooltip


def name(path: str) -> str:
    # The final folder's name; the icon says where it is ("iCloud Photos Export",
    # "PhotoSSD" for a drive's own folder, "iCloud Drive" for iCloud Drive itself).
    return settings.folder_text(path.rstrip("/") or "/").split(" › ")[-1].split("/")[-1] or path


def drive(path: str) -> str | None:
    # The drive's own folder for a path under /Volumes ("/Volumes/PhotoSSD").
    if not path.startswith(config.VOLUMES):
        return None
    volume = path[len(config.VOLUMES):].split("/")[0]
    return config.VOLUMES + volume if volume else None


def source(options: settings.Options) -> Place:
    if options.kind == "folder" and options.source:
        return Place(name(options.source), options.source, config.FOLDER_ICON,
                     options.source)
    return Place("Photos library", config.PHOTOS_APP, "", "Apple Photos library on this Mac")


def destination(path: str) -> Place:
    text = name(path)
    if config.ICLOUD_DRIVE in path + "/":
        return Place(text, config.ICLOUD_DRIVE_ICON, "", path)
    volume = drive(path)
    if volume:
        return Place(text, volume, config.EXTERNAL_DISK_ICON, path)
    return Place(text, config.STARTUP_DISK, "", path)


def icon_png(place: Place, size: int = 64) -> bytes:
    """The place's Finder icon as PNG bytes, about `size` pixels; b"" if macOS
    can't give one. Reads only."""
    if sys.platform != "darwin":
        return b""
    path = place.icon if os.path.exists(place.icon) else place.fallback
    if not path or not os.path.exists(path):
        return b""
    try:
        rt = Runtime(appkit=True)
    except ERRORS:
        return b""
    pool = rt.call(rt.call(rt.cls("NSAutoreleasePool"), "alloc"), "init")
    try:
        if path.endswith(".icns"):
            image = rt.send_one(rt.call(rt.cls("NSImage"), "alloc"),
                                rt.sel("initWithContentsOfFile:"), rt.string(path))
            if image:
                rt.call(image, "autorelease")
        else:
            workspace = rt.call(rt.cls("NSWorkspace"), "sharedWorkspace")
            image = rt.send_one(workspace, rt.sel("iconForFile:"), rt.string(path))
        if not image:
            return b""
        # The image's best representation for this size, not all of them.
        rect = Rect(0, 0, size, size)
        picture = rt.send_rect(image, rt.sel("CGImageForProposedRect:context:hints:"),
                               rect, None, None)
        if not picture:
            return b""
        rep = rt.send_one(rt.call(rt.cls("NSBitmapImageRep"), "alloc"),
                          rt.sel("initWithCGImage:"), picture)
        if not rep:
            return b""
        rt.call(rep, "autorelease")
        empty = rt.call(rt.cls("NSDictionary"), "dictionary")
        return rt.data(rt.send_type(rep, rt.sel("representationUsingType:properties:"), PNG,
                                    empty))
    except ERRORS:
        return b""
    finally:
        rt.call(pool, "drain")
