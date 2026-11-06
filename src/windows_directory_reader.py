"""Complete Windows directory listings using a larger native query buffer."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import os
import stat
from types import SimpleNamespace


_FILE_ATTRIBUTE_DIRECTORY = 0x10
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_IO_REPARSE_TAG_SYMLINK = 0xA000000C
_ERROR_NO_MORE_FILES = 18
_FIND_EX_INFO_BASIC = 1
_FIND_FIRST_EX_LARGE_FETCH = 2


class _FindData(ctypes.Structure):
    _fields_ = [
        ("attributes", wintypes.DWORD),
        ("creation", wintypes.FILETIME),
        ("access", wintypes.FILETIME),
        ("write", wintypes.FILETIME),
        ("size_high", wintypes.DWORD),
        ("size_low", wintypes.DWORD),
        ("reparse_tag", wintypes.DWORD),
        ("reserved", wintypes.DWORD),
        ("name", wintypes.WCHAR * 260),
        ("short_name", wintypes.WCHAR * 14),
    ]


@dataclass
class _DirectoryEntry:
    """Only the DirEntry operations consumed by directory discovery.

    Ordinary entries retain enumeration metadata. Like Windows DirEntry,
    only symbolic links require a following stat; junctions retain their
    directory attribute and other reparse entries retain their own metadata.
    """

    name: str
    path: str
    attributes: int
    reparse_tag: int
    modified: float
    size: int
    _stat: object = field(default=None, init=False, repr=False)

    def _is_symlink(self):
        return (bool(self.attributes & _FILE_ATTRIBUTE_REPARSE_POINT)
                and self.reparse_tag == _IO_REPARSE_TAG_SYMLINK)

    def is_file(self):
        if self._is_symlink():
            try:
                return stat.S_ISREG(self.stat().st_mode)
            except FileNotFoundError:
                return False
        return not self.attributes & _FILE_ATTRIBUTE_DIRECTORY

    def stat(self):
        if self._stat is None:
            if self._is_symlink():
                self._stat = os.stat(self.path)
            else:
                self._stat = SimpleNamespace(st_mtime=self.modified,
                                             st_size=self.size)
        return self._stat


def _load_find_api():
    # Loading the DLL here keeps imports safe on non-Windows platforms.
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.FindFirstFileExW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(_FindData),
        ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    api.FindFirstFileExW.restype = wintypes.HANDLE
    api.FindNextFileW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FindData)]
    api.FindNextFileW.restype = wintypes.BOOL
    api.FindClose.argtypes = [wintypes.HANDLE]
    api.FindClose.restype = wintypes.BOOL
    return api


def _native_error(stage, number):
    # Preserve the numeric code without adding a path or provider text.
    error = OSError(f"Directory enumeration failed during {stage}")
    error.winerror = ctypes.c_int32(number).value
    return error


def read_directory_entries_large_fetch(directory):
    """Return entries only after native exhaustion and successful handle close.

    A failed open or partial read raises OSError; no prefix can be cached as
    a complete snapshot. Paths are joined as supplied, without normalization.
    """
    if os.name != "nt":
        raise OSError("Native directory enumeration requires Windows")
    api = _load_find_api()
    data = _FindData()
    handle = api.FindFirstFileExW(
        os.path.join(directory, "*.*"), _FIND_EX_INFO_BASIC,
        ctypes.byref(data), 0, None, _FIND_FIRST_EX_LARGE_FETCH)
    if handle == ctypes.c_void_p(-1).value:
        raise _native_error("FindFirstFileExW", ctypes.get_last_error())

    entries = []
    complete = False
    try:
        while True:
            if data.name not in (".", ".."):
                # Copy every field before FindNextFileW reuses the buffer.
                ticks = (data.write.dwHighDateTime << 32) | data.write.dwLowDateTime
                seconds, fraction = divmod(ticks, 10_000_000)
                entries.append(_DirectoryEntry(
                    data.name, os.path.join(directory, data.name),
                    data.attributes, data.reparse_tag,
                    seconds - 11_644_473_600 + fraction / 10_000_000,
                    (data.size_high << 32) | data.size_low))
            if not api.FindNextFileW(handle, ctypes.byref(data)):
                number = ctypes.get_last_error()
                if number != _ERROR_NO_MORE_FILES:
                    raise _native_error("FindNextFileW", number)
                complete = True
                break
    finally:
        closed = api.FindClose(handle)
        # Preserve an earlier read failure if closing also fails.
        if not closed and complete:
            raise _native_error("FindClose", ctypes.get_last_error())
    return entries
