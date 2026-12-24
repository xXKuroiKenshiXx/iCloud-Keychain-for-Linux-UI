"""Filesystem locations. Everything lives under $XDG_CONFIG_HOME/icp."""

import os
from pathlib import Path


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    d = Path(base) / "icp"
    d.mkdir(parents=True, exist_ok=True)
    # Tokens and identity are sensitive; keep the directory private.
    # Only when needed: a chmod that changes nothing still counts as a change to the folder,
    # and the window reloads the vault whenever this folder changes.
    if d.stat().st_mode & 0o777 != 0o700:
        os.chmod(d, 0o700)
    return d


def device_file() -> Path:
    return config_dir() / "device.json"


def session_file() -> Path:
    return config_dir() / "session.enc"


def fallback_key_file() -> Path:
    return config_dir() / "master.key"


def vault_file() -> Path:
    return config_dir() / "vault.enc"


def aliases_file() -> Path:
    return config_dir() / "aliases.enc"


def sync_lock_file() -> Path:
    return config_dir() / "sync.lock"


def sync_attempt_file() -> Path:
    return config_dir() / "sync.attempt"
