"""App-only credential in the macOS login Keychain, bound to local LiteLLM."""

import ctypes as ct
from functools import lru_cache
import os
import sys
from urllib.parse import urlsplit


_ACCOUNT = b"workbench"
_NOT_FOUND = -25300


def local_service(base_url: str) -> bytes | None:
    url = urlsplit(base_url)
    if (url.scheme not in {"http", "https"} or url.hostname not in {"localhost", "127.0.0.1", "::1"}
            or url.username or url.password or url.query or url.fragment or url.path.rstrip("/") not in {"", "/v1"}):
        return None
    return f"enterprise-agent-os.litellm.{url.scheme}.{url.hostname}.{url.port or (443 if url.scheme == 'https' else 80)}".encode()


@lru_cache(maxsize=1)
def _security():
    library = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    library.SecKeychainFindGenericPassword.argtypes = [
        ct.c_void_p, ct.c_uint32, ct.c_char_p, ct.c_uint32, ct.c_char_p,
        ct.POINTER(ct.c_uint32), ct.POINTER(ct.c_void_p), ct.c_void_p,
    ]
    library.SecKeychainAddGenericPassword.argtypes = [
        ct.c_void_p, ct.c_uint32, ct.c_char_p, ct.c_uint32, ct.c_char_p,
        ct.c_uint32, ct.c_void_p, ct.c_void_p,
    ]
    library.SecKeychainItemFreeContent.argtypes = [ct.c_void_p, ct.c_void_p]
    return library


def read_keychain(service: bytes) -> str | None:
    library = _security()
    size, data = ct.c_uint32(), ct.c_void_p()
    status = library.SecKeychainFindGenericPassword(
        None, len(service), service, len(_ACCOUNT), _ACCOUNT, ct.byref(size), ct.byref(data), None,
    )
    if status == _NOT_FOUND:
        return None
    if status != 0:
        raise OSError(f"Cannot read the workbench Keychain item (OSStatus {status})")
    try:
        return ct.string_at(data, size.value).decode()
    finally:
        library.SecKeychainItemFreeContent(None, data)


def add_keychain(service: bytes, key: str) -> None:
    secret = key.encode()
    status = _security().SecKeychainAddGenericPassword(
        None, len(service), service, len(_ACCOUNT), _ACCOUNT, len(secret), secret, None,
    )
    if status != 0:
        raise OSError(f"Cannot add the workbench Keychain item (OSStatus {status})")


@lru_cache(maxsize=4)
def _workbench_key(service: bytes) -> str:
    try:
        return read_keychain(service) or ""
    except OSError:
        return ""


def workbench_api_key(base_url: str | None = None) -> str:
    if sys.platform == "darwin" and os.getenv("AGENT_WORKBENCH_KEYCHAIN", "").lower() == "true":
        service = local_service(base_url or os.getenv("AGENT_LLM_BASE_URL", ""))
        if service is not None:
            return _workbench_key(service)
    return os.getenv("AGENT_LLM_API_KEY", "").strip()
