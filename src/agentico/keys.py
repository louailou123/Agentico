"""API keys in Windows Credential Manager, under "Agentico/<company>"."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

_advapi = ctypes.WinDLL("advapi32", use_last_error=True)
_GENERIC, _LOCAL_MACHINE, _NOT_FOUND = 1, 2, 1168


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_PCredential = ctypes.POINTER(_Credential)
_advapi.CredWriteW.argtypes = [_PCredential, wintypes.DWORD]
_advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_PCredential)]
_advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
_advapi.CredFree.argtypes = [ctypes.c_void_p]
_advapi.CredFree.restype = None


def _target(vendor: str) -> str:
    return f"Agentico/{vendor}"


def save(vendor: str, key: str) -> None:
    blob = key.encode("utf-8")
    c = _Credential()
    c.Type, c.Persist = _GENERIC, _LOCAL_MACHINE  # this Windows account, kept after a restart
    c.TargetName, c.UserName = _target(vendor), vendor
    c.CredentialBlobSize = len(blob)
    c.CredentialBlob = ctypes.cast(ctypes.create_string_buffer(blob, len(blob)), ctypes.POINTER(ctypes.c_char))
    if not _advapi.CredWriteW(ctypes.byref(c), 0):
        raise ctypes.WinError(ctypes.get_last_error())


def read(vendor: str) -> str | None:
    p = _PCredential()
    if not _advapi.CredReadW(_target(vendor), _GENERIC, 0, ctypes.byref(p)):
        if ctypes.get_last_error() == _NOT_FOUND:
            return None
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize).decode("utf-8")
    finally:
        _advapi.CredFree(p)


def delete(vendor: str) -> None:
    if not _advapi.CredDeleteW(_target(vendor), _GENERIC, 0) and ctypes.get_last_error() != _NOT_FOUND:
        raise ctypes.WinError(ctypes.get_last_error())
