# The Objective-C runtime through ctypes, for the few things only macOS's own
# frameworks can answer (the menu bar name, the icons Finder shows). No PyObjC:
# each objc_msgSend call is given its exact signature, as arm64 requires.
# Callers catch OSError, AttributeError, TypeError and ValueError and carry on
# without the answer; nothing here may stop the app.

from __future__ import annotations

import ctypes
from typing import Optional

_OBJC = "/usr/lib/libobjc.dylib"
_FOUNDATION = "/System/Library/Frameworks/Foundation.framework/Foundation"
_APPKIT = "/System/Library/Frameworks/AppKit.framework/AppKit"

_id = ctypes.c_void_p
ERRORS = (OSError, AttributeError, TypeError, ValueError)


class Rect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double),
                ("width", ctypes.c_double), ("height", ctypes.c_double)]


class Runtime:
    def __init__(self, appkit: bool = False):
        objc = ctypes.cdll.LoadLibrary(_OBJC)
        ctypes.cdll.LoadLibrary(_FOUNDATION)
        if appkit:
            ctypes.cdll.LoadLibrary(_APPKIT)
        objc.objc_getClass.restype = _id
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = _id
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        self.objc = objc
        send = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        if not send:
            raise OSError("objc_msgSend not found")
        self.send = ctypes.CFUNCTYPE(_id, _id, _id)(send)
        self.send_text = ctypes.CFUNCTYPE(_id, _id, _id, ctypes.c_char_p)(send)
        self.send_one = ctypes.CFUNCTYPE(_id, _id, _id, _id)(send)
        self.send_two = ctypes.CFUNCTYPE(None, _id, _id, _id, _id)(send)
        self.send_rect = ctypes.CFUNCTYPE(_id, _id, _id, ctypes.POINTER(Rect), _id, _id)(send)
        self.send_type = ctypes.CFUNCTYPE(_id, _id, _id, ctypes.c_ulong, _id)(send)
        self.length = ctypes.CFUNCTYPE(ctypes.c_ulong, _id, _id)(send)
        self.utf8 = ctypes.CFUNCTYPE(ctypes.c_char_p, _id, _id)(send)

    def cls(self, name: str) -> Optional[int]:
        return self.objc.objc_getClass(name.encode())

    def sel(self, name: str) -> Optional[int]:
        return self.objc.sel_registerName(name.encode())

    def call(self, target: Optional[int], name: str) -> Optional[int]:
        return self.send(target, self.sel(name))

    def string(self, text: str) -> Optional[int]:
        return self.send_text(self.cls("NSString"), self.sel("stringWithUTF8String:"),
                              text.encode())

    def data(self, value: Optional[int]) -> bytes:
        # An NSData's bytes.
        if not value:
            return b""
        size = self.length(value, self.sel("length"))
        start = self.send(value, self.sel("bytes"))
        return ctypes.string_at(start, size) if start and size else b""
