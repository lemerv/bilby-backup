# The name macOS shows in the menu bar. Run as `python -m pbm`, the app is
# Python.app as far as macOS knows, so the menu bar says "Python", and
# QApplication.setApplicationName doesn't change that. macOS reads the name
# from the main bundle's CFBundleName when the app starts up, so set it there,
# in memory, before the QApplication is made. Nothing on disk changes.
#
# Through the Objective-C runtime (pbm.objc). Anything unexpected leaves the name
# as it was; this never stops the app starting.

from __future__ import annotations

import sys
from typing import Optional

from pbm.objc import ERRORS, Runtime


def _infos(rt: Runtime) -> list[int]:
    # The bundle's info dictionaries: the localized one and the plain one.
    bundle = rt.call(rt.cls("NSBundle"), "mainBundle")
    found = [rt.call(bundle, name) for name in ("localizedInfoDictionary", "infoDictionary")]
    return [info for info in found if info]


def set_app_name(name: str) -> bool:
    # Call before the QApplication is made. Returns whether the name was set.
    if sys.platform != "darwin":
        return False
    try:
        rt = Runtime()
        infos = _infos(rt)
        for info in infos:
            rt.send_two(info, rt.sel("setObject:forKey:"), rt.string(name),
                        rt.string("CFBundleName"))
        return bool(infos)
    except ERRORS:
        return False


def app_name() -> Optional[str]:
    # The main bundle's CFBundleName as macOS will read it (for the tests).
    if sys.platform != "darwin":
        return None
    try:
        rt = Runtime()
        infos = _infos(rt)
        if not infos:
            return None
        value = rt.send_one(infos[-1], rt.sel("objectForKey:"), rt.string("CFBundleName"))
        if not value:
            return None
        text = rt.utf8(value, rt.sel("UTF8String"))
        return text.decode() if text else None
    except ERRORS:
        return None
