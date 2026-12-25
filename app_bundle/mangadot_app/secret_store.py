"""Keeps upload tokens unreadable on disk.

On Windows they are sealed for the signed-in Windows user (DPAPI), so a copy of the
file is of no use to anyone else. Other systems have nothing like it built in; there
the file can only be read by its owner. Used by the window and by mangadot.py."""
import base64
import os
import sys

SEALED = "dpapi:"
_FAILED = (OSError, ValueError, AttributeError)


def _dpapi(name, data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(data, len(data))
    source, target = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), Blob()
    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
    call.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     wintypes.DWORD, ctypes.POINTER(Blob)]
    call.restype = wintypes.BOOL
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):    # 1: never show a window
        raise OSError(ctypes.get_last_error(), name)
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(target.data)


def seal(secret: str) -> str:
    """`secret` as it is written to disk. Unchanged where it can't be sealed."""
    if not secret or secret.startswith(SEALED) or sys.platform != "win32":
        return secret
    try:
        return SEALED + base64.b64encode(_dpapi("CryptProtectData", secret.encode())).decode()
    except _FAILED:
        return secret


def unseal(stored: str) -> str:
    """The secret behind `stored`. One that another Windows user sealed comes back as it is."""
    if not stored or not stored.startswith(SEALED) or sys.platform != "win32":
        return stored
    try:
        return _dpapi("CryptUnprotectData", base64.b64decode(stored[len(SEALED):])).decode()
    except _FAILED:
        return stored


def is_foreign(secret) -> bool:
    """Sealed on another PC or by another Windows user, so it has to be added again."""
    return str(secret or "").startswith(SEALED)


def only_for_owner(path):
    """Other systems than Windows: nobody else may read the file."""
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
