"""Pairing a browser with the vault, like the iCloud Passwords extension on Windows: the
extension asks for a six-digit code that the desktop app shows, and once it is entered that
browser gets its own token. The native host serves logins only to a paired browser.

Two small files in the config folder (0600):
- `pairing-code.json`: the current code, valid for two minutes and five tries.
- `paired-browsers.json`: SHA-256 hashes of the issued tokens (never the tokens themselves),
  with the browser's name and when it was paired, so the app can list and remove them.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from .. import paths

CODE_SECONDS = 120
MAX_TRIES = 5


def _dir() -> Path:
    return paths.config_dir()


def _code_file() -> Path:
    return _dir() / "pairing-code.json"


def _paired_file() -> Path:
    return _dir() / "paired-browsers.json"


def _read(f: Path, default):
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return default


def _write(f: Path, data) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(data, handle)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_code(now: float | None = None) -> dict:
    """Starts pairing: a fresh six-digit code, replacing any earlier one."""
    now = time.time() if now is None else now
    code = f"{secrets.randbelow(1_000_000):06d}"
    data = {"code": code, "expires": now + CODE_SECONDS, "tries": 0}
    _write(_code_file(), data)
    return {"code": code, "expires": data["expires"]}


def cancel_code() -> None:
    _code_file().unlink(missing_ok=True)


def pending_code(now: float | None = None) -> dict | None:
    now = time.time() if now is None else now
    data = _read(_code_file(), None)
    if not isinstance(data, dict) or data.get("expires", 0) <= now or data.get("tries", 0) >= MAX_TRIES:
        return None
    return {"code": data["code"], "expires": data["expires"]}


def pair(code: str, browser: str = "", now: float | None = None) -> str | None:
    """Checks a code typed into the extension. Returns a new token, or None. The code works
    once; after MAX_TRIES wrong codes it stops working and a new one must be shown."""
    now = time.time() if now is None else now
    data = _read(_code_file(), None)
    if not isinstance(data, dict) or data.get("expires", 0) <= now or data.get("tries", 0) >= MAX_TRIES:
        return None
    if not hmac.compare_digest(str(data.get("code", "")), str(code or "").strip()):
        data["tries"] = data.get("tries", 0) + 1
        _write(_code_file(), data)
        return None
    cancel_code()
    token = secrets.token_urlsafe(32)
    browsers = [b for b in _read(_paired_file(), []) if isinstance(b, dict)]
    browsers.append({"id": secrets.token_hex(6), "hash": _hash(token),
                     "browser": (browser or "Browser")[:60], "paired": now})
    _write(_paired_file(), browsers)
    return token


def is_paired(token: str | None) -> bool:
    if not token:
        return False
    digest = _hash(str(token))
    return any(hmac.compare_digest(b.get("hash", ""), digest)
               for b in _read(_paired_file(), []) if isinstance(b, dict))


def paired_browsers() -> list[dict]:
    """For the app: id, browser name and pairing time (no hashes)."""
    return [{"id": b.get("id", ""), "browser": b.get("browser", ""), "paired": b.get("paired", 0)}
            for b in _read(_paired_file(), []) if isinstance(b, dict)]


def forget(browser_id: str) -> None:
    browsers = [b for b in _read(_paired_file(), []) if isinstance(b, dict) and b.get("id") != browser_id]
    _write(_paired_file(), browsers)
