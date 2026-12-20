"""Qt-free helpers for the window: Hide My Email rows, saving a Wi-Fi network to
NetworkManager, and opening the app at login.

The NetworkManager and autostart ideas follow Arthur Lee's icp-gui
(https://github.com/Mrarthtato/icp-gui, MIT licence)."""

from __future__ import annotations

import os
import shlex
import string
import sys
from pathlib import Path

# ---- Hide My Email --------------------------------------------------------------------------


def alias_items(aliases) -> list[dict]:
    """The window's view of the cached Hide My Email addresses, shaped like login rows so the
    list and detail pane can show them. Read from the local cache only; never the network."""
    items = []
    for alias in aliases:
        label = (alias.label or "").strip()
        items.append({
            "alias": True, "name": label or alias.address, "username": alias.address,
            "site": alias.domain or "", "domain": alias.domain or "", "password": "",
            "notes": alias.note or "", "forwardTo": alias.forward_to or "",
            "active": bool(alias.is_active), "cdat": float(alias.created_at or 0),
            "mdat": float(alias.created_at or 0), "title": label, "totp": "", "group": "",
            "wifi": False, "weak": False, "reusedWith": [], "iconKey": "",
            "display": label or alias.address,
        })
    items.sort(key=lambda item: str(item["name"]).casefold())
    return items


def load_alias_items() -> list[dict]:
    """Cached aliases, or [] when there is no cache or it can't be decrypted (never deleted)."""
    try:
        from ..hme.store import load_aliases
        return alias_items(load_aliases(strict=True))
    except Exception:  # noqa: BLE001 - aliases are optional
        return []


# ---- Wi-Fi -> NetworkManager ----------------------------------------------------------------
_NM = "org.freedesktop.NetworkManager"


class WifiError(Exception):
    """The network couldn't be saved; the message can be shown to the user."""


def wifi_settings(ssid: str, password: str) -> dict:
    """NetworkManager settings for a WPA/WPA2 personal network. iCloud does not record the
    security type, and this is by far the most common one."""
    raw = ssid.encode()
    if not 1 <= len(raw) <= 32:
        raise WifiError("That isn't a valid network name.")
    hex_key = len(password) == 64 and all(c in string.hexdigits for c in password)
    if not (hex_key or 8 <= len(password) <= 63):
        raise WifiError("That password isn't a valid WPA password (8 to 63 characters). "
                        "The network may use a different kind of security.")
    return {
        "connection": {"id": ("s", ssid), "type": ("s", "802-11-wireless")},
        "802-11-wireless": {"ssid": ("ay", raw)},
        "802-11-wireless-security": {"key-mgmt": ("s", "wpa-psk"), "psk": ("s", password)},
    }


def save_wifi(ssid: str, password: str) -> bool:
    """Adds the network over D-Bus (so the password never shows up in a process list). Returns
    False when NetworkManager already has a network with this name, which is left unchanged.
    Blocks while NetworkManager may ask for authorisation: call it off the UI thread."""
    settings = wifi_settings(ssid, password)
    try:
        from jeepney import DBusAddress, MessageFlag, new_method_call
        from jeepney.io.blocking import open_dbus_connection
        from jeepney.wrappers import unwrap_msg
    except ImportError as e:
        raise WifiError("Saving networks needs the jeepney package.") from e

    root = DBusAddress("/org/freedesktop/NetworkManager/Settings", bus_name=_NM,
                       interface=f"{_NM}.Settings")

    def call(conn, address, method, signature=None, body=()):
        message = new_method_call(address, method, signature, body)
        message.header.flags |= MessageFlag.allow_interactive_authorization
        return unwrap_msg(conn.send_and_get_reply(message, timeout=120))

    try:
        with open_dbus_connection(bus="SYSTEM") as conn:
            (paths,) = call(conn, root, "ListConnections")
            for path in paths:
                connection = DBusAddress(path, bus_name=_NM, interface=f"{_NM}.Settings.Connection")
                try:
                    (existing,) = call(conn, connection, "GetSettings")
                except Exception:  # noqa: BLE001 - another user's connection, or just removed
                    continue
                saved = existing.get("802-11-wireless", {}).get("ssid")
                if saved and bytes(saved[1]) == ssid.encode():
                    return False
            call(conn, root, "AddConnection", "a{sa{sv}}", (settings,))
    except Exception as e:  # noqa: BLE001 - no D-Bus, no NetworkManager, or not authorised
        raise WifiError(f"NetworkManager couldn't save the network: {e}") from e
    return True


# ---- open at login --------------------------------------------------------------------------


def autostart_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "autostart" / "icloud-keychain.desktop"


def launch_command() -> str:
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        return shlex.quote(appimage)
    return " ".join(shlex.quote(part) for part in (sys.executable, "-m", "icp", "gui"))


def open_at_login() -> bool:
    return autostart_file().exists()


def set_open_at_login(enabled: bool) -> None:
    f = autostart_file()
    if not enabled:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("[Desktop Entry]\nType=Application\nName=Passwords\n"
                 f"Exec={launch_command()}\nIcon=icloud-keychain\nTerminal=false\n"
                 "X-GNOME-Autostart-enabled=true\n")
