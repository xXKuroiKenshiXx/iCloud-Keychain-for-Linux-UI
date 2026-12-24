"""Liquid Glass window (Qt Quick). `Controller` exposes the IcpBridge to QML: the sign-in
flow, the vault, verification codes, and a live debug log of everything the engine does."""

from __future__ import annotations

import argparse
import csv
import secrets
import string
import json
import logging
import re
import os
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import (QCoreApplication, QEvent, QFileSystemWatcher, QMimeData, QObject, QTimer, QUrl,
                          pyqtProperty, pyqtSignal, pyqtSlot)
from PyQt6.QtGui import QGuiApplication, QIcon, QImage
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PyQt6.QtQml import QQmlApplicationEngine, QQmlNetworkAccessManagerFactory
from PyQt6.QtQuick import QQuickImageProvider

from . import browsers, extras, i18n, icons
from ..vault import pairing
from . import setup as anisette_setup
from .bridge import IcpBridge

QML_DIR = Path(__file__).resolve().parent / "qml"
LOG_LIMIT = 2000
CLIPBOARD_CLEAR_MS = 30_000
CLIPBOARD_CHOICES = (10, 30, 60, 90)   # seconds


def mask_account(value: str) -> str:
    """Keeps an Apple Account recognizable in logs without writing it out."""
    name, at, domain = (value or "").partition("@")
    return (name[:2] + "***" + at + domain) if at else (value[:2] + "***" if value else "")


def harden_process() -> None:
    """Private file modes for everything the window writes, and no core dumps that could
    hold decrypted passwords."""
    os.umask(0o077)
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, ValueError, OSError):
        pass


class _LogForwarder(logging.Handler):
    """Sends engine log records to the debug console, from any thread."""

    def __init__(self, controller: "Controller"):
        super().__init__(logging.INFO)
        self.controller = controller

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.controller.logged.emit(record.levelname.lower(), f"{record.name}: {record.getMessage()}")
        except Exception:  # noqa: BLE001 - logging must never break the engine
            pass


class _OfflineNetwork(QNetworkAccessManager):
    """QML may only load local files; any other URL is replaced with a dead request."""

    def createRequest(self, op, request, data=None):
        if request.url().scheme() not in ("file", "qrc"):
            request = QNetworkRequest(QUrl("file:///nonexistent/blocked"))
        return super().createRequest(op, request, data)


class _OfflineNetworkFactory(QQmlNetworkAccessManagerFactory):
    def create(self, parent):
        return _OfflineNetwork(parent)


def wifi_payload(ssid: str, password: str) -> str:
    """The standard Wi-Fi QR text (WIFI:T:WPA;S:...;P:...;;) with its special characters escaped."""
    def esc(value: str) -> str:
        return "".join("\\" + ch if ch in '\\;,:"' else ch for ch in value)
    kind = "WPA" if password else "nopass"
    return f"WIFI:T:{kind};S:{esc(ssid)};" + (f"P:{esc(password)};" if password else "") + ";"


class _QrProvider(QQuickImageProvider):
    """Draws QR codes from text held in memory under one-time tokens; nothing touches disk."""

    def __init__(self, controller: "Controller"):
        super().__init__(QQuickImageProvider.ImageType.Image)
        self.controller = controller

    def requestImage(self, ident, size):
        from PyQt6.QtCore import QRectF, Qt
        from PyQt6.QtGui import QColor, QPainter
        payload = self.controller._qr_payloads.get(ident.split("#", 1)[0], "")
        if not payload:
            return QImage(), QImage().size()
        import segno
        matrix = segno.make_qr(payload, error="m").matrix
        border, scale = 2, 8
        side = (len(matrix) + border * 2) * scale
        image = QImage(side, side, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("black"))
        for y, row in enumerate(matrix):
            for x, on in enumerate(row):
                if on:
                    painter.drawRect(QRectF((x + border) * scale, (y + border) * scale, scale, scale))
        painter.end()
        return image, image.size()


class _IconProvider(QQuickImageProvider):
    """Serves decrypted icons from memory as image://icons/<key>#<version>."""

    def __init__(self, controller: "Controller"):
        super().__init__(QQuickImageProvider.ImageType.Image)
        self.controller = controller

    def requestImage(self, ident, size):
        key = ident.split("#", 1)[0]
        store = self.controller.icon_store
        data = store.png(key) if store and key else None
        image = QImage.fromData(data) if data else QImage()
        return image, image.size()


SORT_KEYS = ("website", "title", "modified", "created")
SIDEBAR_MODES = ("full", "compact", "hidden")
CSV_HEADER = ["Title", "URL", "Username", "Password", "Notes", "OTPAuth"]


def generate_password() -> str:
    """A strong password in Apple's grouped style (xxxxxx-xxxxxx-xxxxxx): 18 random letters and
    digits from a cryptographic source, with at least one uppercase letter and one digit."""
    alphabet = "abcdefghijkmnopqrstuvwxyz23456789"
    chars = [secrets.choice(alphabet) for _ in range(18)]
    upper, digit = secrets.SystemRandom().sample(range(18), 2)
    chars[upper] = secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ")
    chars[digit] = secrets.choice("23456789")
    text = "".join(chars)
    return "-".join(text[i:i + 6] for i in (0, 6, 12))


def export_rows(items: list[dict]) -> list[list[str]]:
    """Rows for Apple's Passwords CSV format (Title, URL, Username, Password, Notes, OTPAuth)."""
    rows = []
    for item in items:
        site = item.get("site") or ""
        rows.append([str(item.get("display") or item.get("name") or ""),
                     f"https://{site}/" if site else "",
                     str(item.get("username") or ""), str(item.get("password") or ""),
                     str(item.get("notes") or ""), str(item.get("totp") or "")])
    return rows


def friendly_error(text: str, anisette_url: str = "", tr=lambda message: message) -> str:
    """Plain-language explanation for the failures people actually hit; the raw text stays
    in the debug console."""
    low = text.lower()
    if "429" in low or "rate" in low and "limit" in low:
        return tr("Apple is limiting sign-in attempts from this computer. Wait at least an hour before trying again; retrying sooner extends the block.")
    if "503" in low:
        return tr("Apple's sign-in service refused this device identity (HTTP 503). Check that the anisette service is the Windows iCloud one and is running.")
    if "-22406" in low or "incorrect" in low and "password" in low:
        return tr("Apple says the Apple Account email or password is incorrect.")
    if "-22410" in low:
        return tr("Apple rejected the sign-in request (-22410). This usually means the anisette identity does not match; restart the anisette service and try again later.")
    if "anisette" in low or "connection refused" in low or "max retries" in low:
        return tr("The anisette service at {url} isn't answering. Start it, then try again.").format(url=anisette_url)
    if "escrow" in low and ("limit" in low or "attempt" in low):
        return tr("The device passcode was not accepted. Each wrong passcode uses one of about ten recovery attempts; check the device before trying again.")
    if "cancelled" in low:
        return tr("Cancelled. Nothing was changed.")
    return text


class Controller(QObject):
    logged = pyqtSignal(str, str)          # level, text (thread-safe entry point)
    iconFetched = pyqtSignal(str, bytes, str, bool)   # key, png, site name, ok (from worker)
    changed = pyqtSignal()
    vaultChanged = pyqtSignal()
    logChanged = pyqtSignal()
    promptChanged = pyqtSignal()
    toast = pyqtSignal(str)
    iconsChanged = pyqtSignal()
    languageChanged = pyqtSignal()
    setupChanged = pyqtSignal()
    sortChanged = pyqtSignal()
    appearanceChanged = pyqtSignal()
    setupReport = pyqtSignal(str, str)     # kind, text (from the installer thread)
    wifiSaved = pyqtSignal(str, str)       # ssid, outcome (from the NetworkManager thread)
    browsersChanged = pyqtSignal()
    keepDone = pyqtSignal(bool)
    writeChanged = pyqtSignal()
    pairingChanged = pyqtSignal()

    def __init__(self, anisette_url: str | None = None, bridge=None):
        super().__init__()
        self.bridge = bridge or IcpBridge(anisette_url)
        self.bridge.message.connect(self._on_message)
        self.bridge.finished.connect(self._on_finished)
        self.logged.connect(self._append_log)
        self._items: list[dict] = []
        self._log: list[dict] = []
        self._seen_once: set[str] = set()
        self._status = ""
        self._error = ""
        self._prompt = {"kind": "", "message": "", "devices": []}
        self._stage = "signin"
        self._busy = False
        self._pending: list[dict] | None = None
        self._raw: list[dict] = []
        self._aliases: list[dict] = []
        self._copied: str | None = None
        self.icon_store: icons.IconStore | None = None
        self._prefs = self._read_prefs()
        self._language = i18n.resolve(self._prefs.get("language", "system"))
        self._language_revision = 0
        self._icon_jobs: list[tuple[str, str]] = []
        self._icon_lock = threading.Lock()
        self._icon_thread: threading.Thread | None = None
        self._icon_revision = 0
        self._qr_payloads: dict[str, str] = {}
        self._anisette_state = -1          # -1 unknown, 0 not answering, 1 answering
        self.iconFetched.connect(self._on_icon)
        self.anisetteChecked.connect(lambda ok: self._set(anisette_state=1 if ok else 0))
        self._icons_tick = QTimer(self, singleShot=True, interval=120)
        self._icons_tick.timeout.connect(self._bump_icons)
        handler = _LogForwarder(self)
        logging.getLogger("icp").addHandler(handler)
        logging.getLogger("icp").setLevel(logging.INFO)
        self._append_log("info", f"Anisette service: {self.bridge.anisette_url}")
        self._setup = {"phase": "idle", "step": "", "error": "", "missing": [], "command": "",
                       "candidates": [], "log": []}
        self.setupReport.connect(self._on_setup_report)
        configured = self._prefs.get("anisette") or {}
        if configured.get("mode") == "url" and configured.get("url") and not anisette_url:
            self._apply_url(configured["url"])
        hints = QGuiApplication.styleHints() if QGuiApplication.instance() else None
        if hints is not None and hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(lambda *_: self._appearance_updated())
        self.wifiSaved.connect(self._on_wifi_saved)
        self._browsers: list = []
        self._pairing: dict | None = None
        self._paired_count = 0
        self._pairing_tick = QTimer(self)
        self._pairing_tick.setInterval(1000)
        self._pairing_tick.timeout.connect(self._on_pairing_tick)
        self._pairing_tick.start()      # also notices codes the extension asks for
        self.keepDone.connect(self._on_keep_done)
        self._write_op: dict | None = None      # the edit/add waiting for confirmation
        self._write_preview: dict = {}
        self._writing = False
        self._watcher = QFileSystemWatcher(self)
        self._reload_tick = QTimer(self, singleShot=True, interval=800)
        self._reload_tick.timeout.connect(self._reload_from_disk)
        self._watcher.fileChanged.connect(lambda *_: self._reload_tick.start())
        self._watcher.directoryChanged.connect(lambda *_: self._reload_tick.start())
        QTimer.singleShot(0, self._watch_vault)
        app = QGuiApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._clear_copied)
        QTimer.singleShot(0, self._load_saved)
        QTimer.singleShot(0, self._autostart_anisette)

    # ---- properties ------------------------------------------------------------------
    @pyqtProperty("QVariantList", notify=vaultChanged)
    def items(self):
        return self._items

    @pyqtProperty("QVariantList", notify=logChanged)
    def log(self):
        return self._log

    @pyqtProperty("QVariantList", notify=vaultChanged)
    def aliases(self):
        return self._aliases

    @pyqtProperty(str, notify=changed)
    def status(self):
        return self._status

    @pyqtProperty(str, notify=changed)
    def error(self):
        return self._error

    @pyqtProperty(bool, notify=changed)
    def busy(self):
        return self._busy

    @pyqtProperty(str, notify=changed)
    def stage(self):
        """signin | working | prompt | done"""
        return self._stage

    @pyqtProperty(bool, notify=vaultChanged)
    def signedIn(self):
        return bool(self._items) or self.bridge.signed_in()

    @pyqtProperty("QVariantMap", notify=promptChanged)
    def prompt(self):
        return self._prompt

    # ---- language ------------------------------------------------------------------------
    def _t(self, text: str) -> str:
        return i18n.translate(text, self._language)

    @pyqtSlot(str, int, result=str)
    def tr(self, text: str, revision: int) -> str:
        return self._t(text)

    @pyqtProperty(int, notify=languageChanged)
    def languageRevision(self):
        return self._language_revision

    @pyqtProperty(str, notify=languageChanged)
    def languagePreference(self):
        return self._prefs.get("language", "system") if self._prefs.get("language") in i18n.LANGUAGES else "system"

    @pyqtProperty("QVariantList", notify=languageChanged)
    def languageOptions(self):
        system = i18n.LANGUAGES[i18n.system_language()]
        options = [{"code": "system", "name": self._t("System ({lang})").format(lang=system)}]
        options += [{"code": code, "name": name} for code, name in i18n.LANGUAGES.items()]
        return options

    @pyqtSlot(str)
    def setLanguage(self, code: str) -> None:
        self._prefs["language"] = code if code in i18n.LANGUAGES else "system"
        self._write_prefs()
        self._language = i18n.resolve(self._prefs["language"])
        self._language_revision += 1
        self._append_log("info", f"Language: {self._language}")
        self.languageChanged.emit()
        self.changed.emit()

    @pyqtProperty(int, notify=iconsChanged)
    def iconRevision(self):
        return self._icon_revision

    @pyqtProperty(int, notify=changed)
    def anisetteState(self):
        return self._anisette_state

    @pyqtProperty(str, notify=appearanceChanged)
    def appearance(self):
        value = self._prefs.get("appearance", "system")
        return value if value in ("system", "light", "dark") else "system"

    @pyqtProperty(bool, notify=appearanceChanged)
    def darkMode(self):
        if self.appearance != "system":
            return self.appearance == "dark"
        try:
            from PyQt6.QtCore import Qt
            return QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light
        except Exception:  # noqa: BLE001 - unknown scheme means dark, the app's home look
            return True

    @pyqtSlot(str)
    def setAppearance(self, value: str) -> None:
        self._prefs["appearance"] = value if value in ("system", "light", "dark") else "system"
        self._write_prefs()
        self._appearance_updated()

    def _appearance_updated(self) -> None:
        self.appearanceChanged.emit()
        app = QGuiApplication.instance()
        if app is not None:
            app.setWindowIcon(QIcon(str(QML_DIR / ("icon-dark.svg" if self.darkMode else "icon-light.svg"))))

    @pyqtProperty(bool, notify=changed)
    def animations(self):
        return bool(self._prefs.get("animations", True))

    @pyqtProperty(str, notify=sortChanged)
    def sortKey(self):
        value = self._prefs.get("sort", "website")
        return value if value in SORT_KEYS else "website"

    @pyqtProperty(bool, notify=sortChanged)
    def sortDescending(self):
        return bool(self._prefs.get("sort_desc", False))

    @pyqtProperty(str, notify=changed)
    def sidebarStyle(self):
        value = self._prefs.get("sidebar", "full")
        return value if value in ("full", "compact") else "full"

    @pyqtProperty(str, notify=changed)
    def sidebarMode(self):
        return self.sidebarStyle if self._prefs.get("sidebar_visible", True) else "hidden"

    @pyqtSlot()
    def toggleSidebar(self) -> None:
        self._prefs["sidebar_visible"] = not self._prefs.get("sidebar_visible", True)
        self._write_prefs()
        self.changed.emit()

    @pyqtSlot(bool)
    def setAnimations(self, enabled: bool) -> None:
        self._prefs["animations"] = bool(enabled)
        self._write_prefs()
        self.changed.emit()

    @pyqtSlot(str, bool)
    def setSort(self, key: str, descending: bool) -> None:
        self._prefs["sort"] = key if key in SORT_KEYS else "website"
        self._prefs["sort_desc"] = bool(descending)
        self._write_prefs()
        self.sortChanged.emit()
        QTimer.singleShot(0, self._publish)   # after the menu has closed

    @pyqtSlot(str)
    def setSidebarMode(self, mode: str) -> None:
        if mode == "hidden":
            self._prefs["sidebar_visible"] = False
        else:
            self._prefs["sidebar"] = mode if mode in ("full", "compact") else "full"
            self._prefs["sidebar_visible"] = True
        self._write_prefs()
        self.changed.emit()

    @pyqtSlot(result=str)
    def generatePassword(self) -> str:
        return generate_password()

    @pyqtSlot(str, result=bool)
    def exportCsv(self, file_url: str) -> bool:
        """Writes every password to a CSV in Apple's format, readable only by this user."""
        path = QUrl(file_url).toLocalFile() or file_url
        if not path:
            return False
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(CSV_HEADER)
                writer.writerows(export_rows(self._items))
            os.chmod(path, 0o600)
        except OSError as error:
            self._set(error=self._t("Couldn't export: {error}").format(error=error))
            self.toast.emit(self._t("Couldn't export: {error}").format(error=error))
            return False
        self._append_log("info", f"Exported {len(self._items)} passwords to a CSV file")
        self.toast.emit(self._t("Exported {n} passwords").format(n=len(self._items)))
        return True

    @pyqtProperty(bool, notify=changed)
    def fetchIcons(self):
        return bool(self._prefs.get("fetch_icons", True))

    @pyqtProperty("QVariantMap", notify=setupChanged)
    def setup(self):
        return self._setup

    @pyqtProperty(str, notify=changed)
    def anisetteUrl(self):
        return self.bridge.anisette_url

    @pyqtProperty(str, constant=True)
    def dataDir(self):
        try:
            from .. import paths
            return str(paths.vault_file().parent)
        except Exception:  # noqa: BLE001
            return ""

    # ---- actions -----------------------------------------------------------------------
    # ---- signing out -----------------------------------------------------------------------
    @pyqtProperty(bool, notify=vaultChanged)
    def quickSignIn(self):
        """True when this computer is still a keychain member, so sign-in needs no passcode."""
        try:
            from ..auth import session
            from ..octagon import client as octagon
            data = session.load() or {}
            return not data.get("username") and octagon.is_joined(data)
        except Exception:  # noqa: BLE001
            return False

    @pyqtProperty(str, notify=vaultChanged)
    def lastAccount(self):
        return str(self._prefs.get("last_account") or "")

    @pyqtSlot(bool)
    def signOut(self, remove_computer: bool) -> None:
        """Signs out. Without `remove_computer` the keychain membership stays so the next
        sign-in needs only the Apple Account password; with it everything local is erased."""
        if self.bridge.busy:
            return
        from .. import paths
        from ..auth import session
        try:
            data = session.load() or {}
        except Exception:  # noqa: BLE001 - an unreadable session is erased below
            data = {}
        if data.get("username"):
            self._prefs["last_account"] = data["username"]
        archived = session.archive_caches()
        if archived:
            self._append_log("info", "Kept a backup of " + ", ".join(archived) + " as *.old.enc")
        if remove_computer:
            session.clear()
            try:
                paths.device_file().unlink()
            except OSError:
                pass
            if self._ensure_store():
                self.icon_store.clear()
            self._prefs.pop("last_account", None)
            self._append_log("info", "Signed out and removed this computer")
        else:
            keep = {}
            if data.get("octagon"):
                keep["octagon"] = data["octagon"]
            if (data.get("mme") or {}).get("cloudKitUserId"):
                keep["mme"] = {"cloudKitUserId": data["mme"]["cloudKitUserId"]}
            session.save(keep)
            self._append_log("info", "Signed out; this computer stays in the keychain")
        self._write_prefs()
        self._clear_prompt()
        self._set_items([])
        self._set(stage="signin", status="", error="")
        self.toast.emit(self._t("Signed out"))

    @pyqtSlot(str, str)
    def signIn(self, email: str, password: str) -> None:
        email = email.strip()
        if not email or not password:
            self._set(error=self._t("Enter your Apple Account email and password."))
            return
        if self._anisette_state == 0:
            self.checkAnisette()
            self._set(error=friendly_error("anisette", self.bridge.anisette_url, self._t))
            return
        self._append_log("info", f"Sign-in started for {mask_account(email)}")
        self._pending = None
        self._set(error="", stage="working", busy=True, status=self._t("Signing in…"))
        try:
            self.bridge.start(email, password)
        except RuntimeError as error:
            self._set(error=self._t("Another operation is already running."), stage="signin", busy=False)

    @pyqtSlot()
    def sync(self) -> None:
        if self.bridge.busy:
            return
        self._append_log("info", "Sync started")
        self._pending = None
        self._set(error="", busy=True, status=self._t("Syncing…"))
        self.bridge.sync()

    @pyqtSlot(str)
    def answer(self, value: str) -> None:
        kind = self._prompt.get("kind", "")
        if kind == "code":
            value = "".join(ch for ch in value if ch.isdigit())
            if len(value) != 6:
                self._set(error=self._t("Enter the six digits shown on your device."))
                return
        elif kind == "device":
            choices = {str(d.get("index")) for d in self._prompt.get("devices", [])}
            if value not in choices:
                self._set(error=self._t("Choose one of the devices."))
                return
        elif kind in {"password", "passcode"} and not value:
            self._set(error=self._t("This field cannot be empty."))
            return
        self._append_log("info", f"Answered {kind or 'prompt'}" + ("" if kind in {"password", "passcode"} else f": {value}" if kind != "code" else ""))
        self._clear_prompt()
        self.bridge.respond(kind, value)

    @pyqtSlot(bool)
    def confirm(self, accepted: bool) -> None:
        self._append_log("info", "Escrow join confirmed" if accepted else "Escrow join declined")
        self._clear_prompt()
        self.bridge.respond("confirm", accepted)

    @pyqtSlot()
    def cancel(self) -> None:
        self._append_log("warning", "Cancel requested")
        self.bridge.cancel()

    @pyqtSlot(str)
    def copy(self, text: str) -> None:
        """Copies `text`, marked so KDE's clipboard history skips it, and clears it after the
        chosen time (or on quit) unless something else was copied meanwhile."""
        data = QMimeData()
        data.setText(text)
        data.setData("x-kde-passwordManagerHint", b"secret")
        clipboard = QGuiApplication.clipboard()
        clipboard.setMimeData(data)
        self._copied = text
        seconds = self.clipboardSeconds
        QTimer.singleShot(seconds * 1000, lambda: self._clear_copied(text))
        self.toast.emit(self._t("Copied — clears in {n} seconds").format(n=seconds))

    def _clear_copied(self, text: str | None = None) -> None:
        clipboard = QGuiApplication.clipboard()
        target = self._copied if text is None else text
        if clipboard is not None and target is not None and clipboard.text() == target:
            clipboard.clear()
        if text is None or text == self._copied:
            self._copied = None

    @pyqtProperty(int, notify=changed)
    def clipboardSeconds(self):
        value = self._prefs.get("clipboard_seconds", CLIPBOARD_CLEAR_MS // 1000)
        return value if value in CLIPBOARD_CHOICES else CLIPBOARD_CLEAR_MS // 1000

    @pyqtSlot(int)
    def setClipboardSeconds(self, seconds: int) -> None:
        self._prefs["clipboard_seconds"] = seconds if seconds in CLIPBOARD_CHOICES else CLIPBOARD_CLEAR_MS // 1000
        self._write_prefs()
        self.changed.emit()

    # ---- open at login ----------------------------------------------------------------------
    @pyqtProperty(bool, notify=setupChanged)
    def openAtLogin(self):
        return extras.open_at_login()

    @pyqtSlot(bool)
    def setOpenAtLogin(self, enabled: bool) -> None:
        try:
            extras.set_open_at_login(enabled)
        except OSError as error:
            self._append_log("error", f"Could not change open at login: {error}")
        self.setupChanged.emit()

    # ---- Wi-Fi -> NetworkManager ------------------------------------------------------------
    @pyqtSlot(str, str)
    def saveWifi(self, ssid: str, password: str) -> None:
        def work():
            try:
                outcome = "added" if extras.save_wifi(ssid, password) else "exists"
            except extras.WifiError as error:
                self.logged.emit("error", str(error))
                outcome = "failed"
            self.wifiSaved.emit(ssid, outcome)
        threading.Thread(target=work, daemon=True).start()

    def _on_wifi_saved(self, ssid: str, outcome: str) -> None:
        text = {"added": "Saved “{ssid}” to this computer's Wi-Fi networks",
                "exists": "This computer already knows “{ssid}”",
                "failed": "Couldn't save “{ssid}” to this computer"}[outcome]
        self._append_log("info" if outcome != "failed" else "error", text.format(ssid=ssid))
        self.toast.emit(self._t(text).format(ssid=ssid))

    # ---- editing and adding logins (icp/keychain/write.py) -----------------------------------
    # Every change is first a dry run: the records are built and checked locally, and the
    # window shows what would change. Only "Save to iCloud" sends it.
    @staticmethod
    def edit_changes(item: dict, form: dict) -> dict:
        """The fields of `form` that differ from `item`, as write.Changes arguments."""
        changes = {}
        site = str(form.get("site", "")).strip()
        if site and site != str(item.get("domain", "")):
            changes["site"] = site
        username = str(form.get("username", ""))
        if "username" in form and username != str(item.get("username", "")):
            changes["username"] = username
        for key in ("password", "title", "notes"):
            if key in form and str(form[key]) != str(item.get(key, "") or ""):
                changes[key] = str(form[key])
        return changes

    @pyqtProperty("QVariantMap", notify=writeChanged)
    def writePreview(self):
        return self._write_preview

    def _start_write(self, op: dict, apply: bool) -> None:
        if self.bridge.busy:
            self.toast.emit(self._t("Wait for the current operation to finish"))
            return
        self._write_op = op
        self._writing = True
        self._pending = None
        self._set(error="", busy=True, status=self._t("Checking the change…") if not apply
                  else self._t("Saving to iCloud Keychain…"))
        self.bridge.write(op, apply)

    @pyqtSlot("QVariantMap", "QVariantMap")
    def previewEdit(self, item, form) -> None:
        item, form = dict(item), dict(form)
        changes = self.edit_changes(item, form)
        if not changes:
            self.toast.emit(self._t("Nothing changed"))
            return
        self._start_write({"kind": "edit", "domain": item.get("domain", ""),
                           "username": item.get("username", ""), "uuid": item.get("uuid", ""),
                           "changes": changes}, False)

    @pyqtSlot("QVariantMap")
    def previewDelete(self, item) -> None:
        item = dict(item)
        self._start_write({"kind": "edit", "domain": item.get("domain", ""),
                           "username": item.get("username", ""), "uuid": item.get("uuid", ""),
                           "changes": {"trash": True}}, False)

    @pyqtSlot("QVariantMap")
    def previewAdd(self, form) -> None:
        form = dict(form)
        site, username, password = (str(form.get(k, "")).strip() for k in ("site", "username", "password"))
        if not site or not username or not password:
            self.toast.emit(self._t("Website, user name and password are required"))
            return
        self._start_write({"kind": "add", "site": site, "username": username,
                           "password": str(form.get("password", "")),
                           "title": str(form.get("title", "")) or None,
                           "notes": str(form.get("notes", "")) or None}, False)

    @pyqtSlot()
    def applyWrite(self) -> None:
        if self._write_op:
            op, self._write_preview = self._write_op, {}
            self.writeChanged.emit()
            self._start_write(op, True)

    @pyqtSlot()
    def cancelWrite(self) -> None:
        self._write_op = None
        self._write_preview = {}
        self.writeChanged.emit()

    def _on_write_event(self, event: dict) -> None:
        if event.get("applied"):
            self._append_log("info", "Saved to iCloud Keychain: " + "; ".join(event.get("diff") or []))
            self.toast.emit(self._t("Saved to iCloud Keychain"))
            self._write_op = None
            return
        op = self._write_op or {}
        self._write_preview = {"kind": "delete" if (op.get("changes") or {}).get("trash") else op.get("kind", ""),
                               "diff": list(event.get("diff") or []),
                               "warnings": list(event.get("warnings") or []),
                               "rekey": bool({"site", "username"} & set(op.get("changes") or {}))}
        self.writeChanged.emit()

    # ---- browser extension -------------------------------------------------------------------
    def _browser_rows(self) -> list:
        """Every supported browser: the installed ones with their state, then the rest."""
        rows, found = [], set()
        for inst in browsers.scan():
            st = browsers.status(inst)
            keep = browsers.keep_option(inst) if inst.spec.family == browsers.FIREFOX else ""
            found.add(inst.spec.key)
            rows.append({"key": inst.key, "name": inst.label, "family": inst.spec.family,
                         "installed": True, "ready": st.ready, "connected": st.host,
                         "extension": st.extension, "temporary": st.temporary,
                         "canOpen": bool(inst.launch), "sandboxOk": st.sandbox_ok,
                         "address": browsers.extensions_url(inst),
                         "setupCommand": browsers.flatpak_permission_command(inst)
                         if inst.kind == browsers.FLATPAK else "",
                         "keep": keep, "unsignedOk": st.unsigned_ok,
                         "flatpakCommand": browsers.flatpak_permission_command(inst)
                         if not st.sandbox_ok else "",
                         "step": self._t(browsers.next_step(inst, st, keep))})
        for spec in browsers.supported():
            if spec.key not in found:
                rows.append({"key": spec.key, "name": spec.name, "family": spec.family,
                             "installed": False, "ready": False, "connected": False,
                             "extension": "missing", "temporary": False, "canOpen": False,
                             "sandboxOk": True, "keep": "", "unsignedOk": False,
                             "flatpakCommand": "", "step": self._t("Not installed")})
        return rows

    @pyqtProperty("QVariantList", notify=browsersChanged)
    def browsers(self):
        return self._browsers

    @pyqtProperty(str, constant=True)
    def extensionFolder(self):
        return str(browsers.extension_dir())

    @pyqtSlot()
    def refreshBrowsers(self) -> None:
        try:
            self._browsers = self._browser_rows()
        except OSError as error:
            self._append_log("error", f"Could not look for browsers: {error}")
            self._browsers = []
        self.browsersChanged.emit()

    def _install(self, key: str):
        return next((i for i in browsers.scan() if i.key == key), None)

    @pyqtSlot(str)
    def connectBrowser(self, key: str) -> None:
        inst = self._install(key)
        if inst is None:
            return
        try:
            browsers.connect(inst, self.bridge.anisette_url or "")
            self._append_log("info", f"Connected the extension host to {inst.label}")
        except OSError as error:
            self._append_log("error", f"Could not connect {inst.label}: {error}")
            self.toast.emit(self._t("Couldn't connect {name}").format(name=inst.label))
        self.refreshBrowsers()

    @pyqtSlot(str)
    def disconnectBrowser(self, key: str) -> None:
        inst = self._install(key)
        if inst is not None:
            browsers.disconnect(inst)
        self.refreshBrowsers()

    @pyqtSlot(str)
    def openBrowserExtensions(self, key: str) -> None:
        """Opens the browser and copies its extensions page address, since browsers refuse
        to open internal pages for other programs."""
        inst = self._install(key)
        if inst is None:
            return
        QGuiApplication.clipboard().setText(browsers.extensions_url(inst))
        browsers.open_browser(inst)
        self.toast.emit(self._t("Paste the copied address into {name}'s address bar").format(name=inst.label))

    @pyqtSlot(str)
    def installExtension(self, key: str) -> None:
        """Firefox forks that accept unsigned add-ons: open the browser's install prompt.
        Otherwise open the browser on its extensions page (address copied)."""
        inst = self._install(key)
        if inst is None:
            return
        try:
            browsers.install_extension_files()
            if inst.spec.family == browsers.FIREFOX and browsers.status(inst).unsigned_ok:
                browsers.install_prompt(inst)
                self.toast.emit(self._t("Confirm the add-on in {name}").format(name=inst.label))
                return
        except OSError as error:
            self._append_log("error", f"Could not prepare the extension: {error}")
        self.openBrowserExtensions(key)

    @pyqtSlot(str)
    def keepInstalled(self, key: str) -> None:
        """Lets a Firefox-family browser keep the add-on after a restart."""
        inst = self._install(key)
        if inst is None:
            return
        option = browsers.keep_option(inst)
        if option == "pref":
            n = browsers.turn_off_signing(inst)
            self._append_log("info", f"Allowed unsigned add-ons in {n} {inst.label} profile(s)")
            self.toast.emit(self._t("Restart {name}, then click Install Extension").format(name=inst.label))
            self.refreshBrowsers()
            return
        if option == "system":
            def work():
                ok, error = browsers.system_install()
                self.logged.emit("info" if ok else "error",
                                 "Installed the add-on for Firefox" if ok else f"Could not install the add-on: {error}")
                self.keepDone.emit(ok)
            threading.Thread(target=work, daemon=True).start()

    def _on_keep_done(self, ok: bool) -> None:
        self.toast.emit(self._t("Restart Firefox and allow the add-on") if ok else self._t("The add-on wasn't installed"))
        self.refreshBrowsers()

    @pyqtSlot()
    def copyExtensionFolder(self) -> None:
        QGuiApplication.clipboard().setText(str(browsers.extension_dir()))
        self.toast.emit(self._t("Copied the extension folder"))

    @pyqtSlot(str)
    def copyText(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self.toast.emit(self._t("Copied"))

    # pairing a browser with a six-digit code, like iCloud Passwords on Windows
    @pyqtProperty(str, notify=pairingChanged)
    def pairingCode(self):
        return self._pairing["code"] if self._pairing else ""

    @pyqtProperty(int, notify=pairingChanged)
    def pairingSecondsLeft(self):
        if not self._pairing:
            return 0
        return max(0, int(self._pairing["expires"] - time.time()))

    @pyqtProperty("QVariantList", notify=pairingChanged)
    def pairedBrowsers(self):
        try:
            return pairing.paired_browsers()
        except OSError:
            return []

    @pyqtSlot()
    def startPairing(self) -> None:
        self._paired_count = len(pairing.paired_browsers())
        self._pairing = pairing.new_code()
        self.pairingChanged.emit()

    @pyqtSlot()
    def cancelPairing(self) -> None:
        pairing.cancel_code()
        self._pairing = None
        self.pairingChanged.emit()

    @pyqtSlot(str)
    def forgetBrowser(self, browser_id: str) -> None:
        pairing.forget(browser_id)
        self.pairingChanged.emit()

    def _on_pairing_tick(self) -> None:
        try:
            pending = pairing.pending_code()
            paired = pairing.paired_browsers()
        except OSError:
            return
        if self._pairing and len(paired) > self._paired_count:
            name = paired[-1].get("browser") or "Browser"
            self._append_log("info", f"Paired with {name}")
            self.toast.emit(self._t("Paired with {name}").format(name=name))
            self._pairing = None
            self.pairingChanged.emit()
            return
        if pending and (not self._pairing or pending["code"] != self._pairing["code"]):
            self._paired_count = len(paired)   # a browser asked for a code
        if pending != self._pairing or pending:
            self._pairing = pending
            self.pairingChanged.emit()

    # ---- reload when a sync elsewhere updates the vault -------------------------------------
    def _watch_vault(self) -> None:
        try:
            from .. import paths
            vault = paths.vault_file()
        except Exception:  # noqa: BLE001
            return
        targets = [str(vault.parent)] + ([str(vault)] if vault.exists() else [])
        current = set(self._watcher.files()) | set(self._watcher.directories())
        missing = [t for t in targets if t not in current and Path(t).exists()]
        if missing:
            self._watcher.addPaths(missing)

    def _reload_from_disk(self) -> None:
        self._watch_vault()
        if self.bridge.busy:
            return
        self._load_saved(quiet=True)

    @pyqtSlot(str, result="QVariantMap")
    def totp(self, uri: str):
        if not uri:
            return {}
        try:
            from ..totp import generate
            return generate(uri) or {}
        except Exception:  # noqa: BLE001 - a malformed code never breaks the detail view
            return {}

    # ---- anisette setup -------------------------------------------------------------------
    def _autostart_anisette(self) -> None:
        """Starts a local Anisette-on-Wine that is already installed, then checks the service."""
        configured = self._prefs.get("anisette") or {}
        if configured.get("mode") == "rs" and anisette_setup.find_rs():
            def start_rs():
                anisette_setup.start_rs()
                for _ in range(20):
                    if anisette_setup.healthy(self.bridge.anisette_url, timeout=1):
                        break
                    time.sleep(1)
                self.anisetteChecked.emit(anisette_setup.healthy(self.bridge.anisette_url, timeout=2))
            threading.Thread(target=start_rs, daemon=True).start()
            return
        if configured.get("mode") == "container":
            def start():
                anisette_setup.autostart_container()
                for _ in range(20):
                    if anisette_setup.healthy(self.bridge.anisette_url, timeout=1):
                        break
                    time.sleep(1)
                self.anisetteChecked.emit(anisette_setup.healthy(self.bridge.anisette_url, timeout=2))
            threading.Thread(target=start, daemon=True).start()
            return
        if configured.get("mode") != "url":
            folder = anisette_setup.find_installed_tool()
            if folder and self.bridge.anisette_url == anisette_setup.DEFAULT_URL:
                self._append_log("info", f"Starting the local anisette service from {folder}")
                threading.Thread(target=self._start_and_check, args=(folder,), daemon=True).start()
                return
        self.checkAnisette()

    def _start_and_check(self, folder) -> None:
        try:
            anisette_setup.start_service(folder)
            for _ in range(25):
                if anisette_setup.healthy(self.bridge.anisette_url, timeout=1):
                    break
                time.sleep(1)
        except Exception as error:  # noqa: BLE001
            self.logged.emit("warning", f"anisette autostart: {error}")
        self.anisetteChecked.emit(anisette_setup.healthy(self.bridge.anisette_url, timeout=2))

    @pyqtSlot()
    def setupRefresh(self) -> None:
        if self._setup.get("kind") == "rs":
            missing = anisette_setup.rs_missing()
            self._setup.update({"missing": missing, "command": anisette_setup.install_command(missing)})
            self.setupChanged.emit()
            if not missing and self._setup.get("phase") == "idle":
                self.setupRs()
            return
        if self._setup.get("kind") == "container":
            missing = [] if anisette_setup.container_runtime() else ["podman"]
            self._setup.update({"missing": missing, "command": anisette_setup.install_command(missing)})
            self.setupChanged.emit()
            if not missing and self._setup.get("phase") == "idle":
                self.setupContainer()
            return
        missing = anisette_setup.missing_tools()
        self._setup.update({"missing": missing, "command": anisette_setup.install_command(missing),
                            "candidates": anisette_setup.find_icloud_dirs()})
        self.setupChanged.emit()

    @pyqtProperty(bool, notify=setupChanged)
    def canInstallTools(self):
        return bool(anisette_setup.install_argv(self._setup.get("missing") or []))

    @pyqtSlot()
    def setupInstallTools(self) -> None:
        if self._setup.get("phase") in ("running", "tools"):
            return
        self._setup.update({"phase": "tools", "error": "", "log": []})
        self.setupChanged.emit()
        self._append_log("info", "Installing setup tools with pkexec")
        anisette_setup.install_tools(list(self._setup.get("missing") or []),
                                     lambda kind, text: self.setupReport.emit(kind, text))

    # ---- applications menu (AppImage) -----------------------------------------------------
    @pyqtProperty(bool, constant=True)
    def runningAppImage(self):
        return bool(anisette_setup.appimage_path())

    @pyqtProperty(bool, notify=setupChanged)
    def inAppMenu(self):
        return anisette_setup.is_integrated()

    @pyqtSlot()
    def addToAppMenu(self) -> None:
        try:
            target = anisette_setup.integrate(QML_DIR / "icon-dark.svg")
        except (OSError, RuntimeError) as error:
            self._append_log("error", f"Could not add to the applications menu: {error}")
            self.toast.emit(self._t("Couldn't add to the applications menu."))
            return
        self._append_log("info", f"Added to the applications menu ({target})")
        self.toast.emit(self._t("Added to your applications menu"))
        self.setupChanged.emit()

    @pyqtSlot()
    def removeFromAppMenu(self) -> None:
        anisette_setup.unintegrate()
        self.toast.emit(self._t("Removed from your applications menu"))
        self.setupChanged.emit()

    @pyqtSlot()
    def setupReset(self) -> None:
        self._setup.update({"phase": "idle", "error": "", "log": [], "kind": "wine"})
        self.setupRefresh()

    @pyqtSlot(str, result=str)
    def setupFolder(self, url: str) -> str:
        """The local path for a picked folder when it holds the iCloud libraries, else ""."""
        path = QUrl(url).toLocalFile() or url
        return path if anisette_setup.is_icloud_dir(path) else ""

    @pyqtSlot(str)
    def setupInstall(self, icloud_folder: str) -> None:
        if self._setup.get("phase") == "running":
            return
        self._setup.update({"phase": "running", "kind": "wine", "step": "copy", "error": "", "log": []})
        self.setupChanged.emit()
        self._append_log("info", "Anisette setup started")
        anisette_setup.Installer(icloud_folder, lambda kind, text: self.setupReport.emit(kind, text)).start()

    @pyqtSlot()
    def setupRs(self) -> None:
        """anisette-rs: native Rust, built at a pinned commit with a fresh private identity."""
        if self._setup.get("phase") in ("running", "tools"):
            return
        missing = anisette_setup.rs_missing()
        if missing:
            self._setup.update({"missing": missing, "command": anisette_setup.install_command(missing), "kind": "rs"})
            self.setupChanged.emit()
            return
        self._setup.update({"phase": "running", "kind": "rs", "step": "download", "error": "", "log": []})
        self.setupChanged.emit()
        self._append_log("info", "Building anisette-rs")
        anisette_setup.RsInstaller(lambda kind, text: self.setupReport.emit(kind, text)).start()

    @pyqtSlot()
    def setupContainer(self) -> None:
        """anisette-v3-server in Podman/Docker; asks to install Podman first when neither exists."""
        if self._setup.get("phase") in ("running", "tools"):
            return
        if not anisette_setup.container_runtime():
            self._setup.update({"missing": ["podman"], "command": anisette_setup.install_command(["podman"]),
                                "kind": "container"})
            self.setupChanged.emit()
            return
        self._setup.update({"phase": "running", "kind": "container", "step": "pull", "error": "", "log": []})
        self.setupChanged.emit()
        self._append_log("info", "Starting anisette-v3-server in a container")
        anisette_setup.start_container(lambda kind, text: self.setupReport.emit(kind, text))

    @pyqtSlot(str)
    def setupUseUrl(self, url: str) -> None:
        url = url.strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            self._setup["error"] = self._t("Enter a URL that starts with http:// or https://.")
            self.setupChanged.emit()
            return
        self._prefs["anisette"] = {"mode": "url", "url": url}
        self._write_prefs()
        self._apply_url(url)
        self._setup.update({"phase": "idle", "error": ""})
        self.setupChanged.emit()
        self.checkAnisette()

    def _apply_url(self, url: str) -> None:
        self.bridge.anisette_url = url
        os.environ["ICP_ANISETTE_URL"] = url
        self.changed.emit()

    def _on_setup_report(self, kind: str, text: str) -> None:
        if kind == "line":
            self._append_log("debug", f"setup: {text}")
            self._setup["log"] = (self._setup.get("log", []) + [text])[-6:]
        elif kind == "step":
            self._append_log("info", f"Anisette setup: {text}")
            self._setup["step"] = text
        elif kind == "done":
            self._setup.update({"phase": "done", "step": "start"})
            self._prefs["anisette"] = {"mode": text if text in ("container", "rs") else "wine"}
            self._write_prefs()
            self._apply_url(anisette_setup.DEFAULT_URL)
            self._append_log("info", "Anisette setup finished")
            self._set(anisette_state=1)
        elif kind == "tools-done":
            self._setup.update({"phase": "idle", "error": ""})
            self.setupRefresh()
        elif kind == "tools-error":
            self._setup.update({"phase": "idle", "error": self._t("Couldn't install automatically. Run the command in a terminal instead.")})
            self._append_log("warning", f"pkexec install failed: {text}")
        elif kind == "error":
            self._setup.update({"phase": "error", "error": text})
            self._append_log("error", f"Anisette setup failed: {text}")
        self.setupChanged.emit()

    @pyqtSlot()
    def checkAnisette(self) -> None:
        """Probes the anisette service in the background and updates `anisetteState`."""
        def probe():
            self.anisetteChecked.emit(anisette_setup.healthy(self.bridge.anisette_url, timeout=3))

        threading.Thread(target=probe, daemon=True).start()

    anisetteChecked = pyqtSignal(bool)

    @pyqtSlot(str, str, result=str)
    def wifiQr(self, ssid: str, password: str) -> str:
        """An image:// URL for this network's join code; the old code is forgotten."""
        self._qr_payloads.clear()
        token = secrets.token_hex(12)
        self._qr_payloads[token] = wifi_payload(ssid, password)
        return f"image://qr/{token}"

    @pyqtSlot()
    def forgetQr(self) -> None:
        self._qr_payloads.clear()

    @pyqtSlot(str, int, result=str)
    def iconSource(self, key: str, revision: int) -> str:
        if not key or not self.icon_store:
            return ""
        entry = self.icon_store.meta.get(key, {})
        return f"image://icons/{key}#{entry.get('v', 0)}" if entry.get("ok") else ""

    @pyqtSlot(str, str, str, int, result=str)
    def displayName(self, key: str, name: str, title: str, revision: int) -> str:
        entry = self.icon_store.meta.get(key, {}) if (key and self.icon_store) else {}
        return (entry.get("name") if not title and entry.get("name") else None) or name

    @pyqtSlot(str, int, result=bool)
    def isCustomIcon(self, key: str, revision: int) -> bool:
        return bool(key and self.icon_store and self.icon_store.meta.get(key, {}).get("custom"))

    @pyqtSlot(str, str)
    def requestIcon(self, key: str, site: str) -> None:
        """Called by rows as they appear: newest requests are fetched first."""
        host = icons.normalize_host(site)
        if host and key and self.fetchIcons and self._ensure_store() and self.icon_store.needs_fetch(key):
            self._enqueue(key, host, front=True)

    @pyqtSlot(bool)
    def setFetchIcons(self, enabled: bool) -> None:
        self._prefs["fetch_icons"] = bool(enabled)
        self._write_prefs()
        self._append_log("info", f"Website icons {'on' if enabled else 'off'}")
        self.changed.emit()
        if enabled:
            self._schedule_icons()

    @pyqtSlot()
    def refreshIcons(self) -> None:
        if not self._ensure_store():
            return
        for entry in self.icon_store.meta.values():
            if not entry.get("ok"):
                entry["at"] = 0
        self._schedule_icons()

    @pyqtSlot()
    def clearIconCache(self) -> None:
        if not self._ensure_store():
            return
        self.icon_store.clear()
        self._icon_jobs = []
        self._append_log("info", "Icon cache cleared")
        self.toast.emit(self._t("Icon cache cleared"))
        self._bump_icons()

    @pyqtSlot(str, str, str)
    def chooseIcon(self, key: str, display: str, file_url: str) -> None:
        if not self._ensure_store() or not key:
            return
        path = QUrl(file_url).toLocalFile() or file_url
        try:
            with open(path, "rb") as handle:
                data = handle.read(icons.MAX_CUSTOM + 1)
            png = icons.sanitize_image(data)
        except (OSError, icons.FetchError) as error:
            self._set(error=self._t("That file can't be used as an icon: {error}").format(error=error))
            return
        self.icon_store.put(key, png, custom=True, name="")
        self._append_log("info", f"Custom icon set for {display}")
        self._bump_icons()

    @pyqtSlot(str, str)
    def resetIcon(self, key: str, site: str) -> None:
        if not self._ensure_store() or not key:
            return
        self.icon_store.remove(key)
        self._bump_icons()
        host = icons.normalize_host(site)
        if host and self.fetchIcons:
            self._enqueue(key, host, front=True)

    @pyqtSlot()
    def copyLog(self) -> None:
        self.copy("\n".join(f"{e['time']} {e['level'].upper():7} {e['text']}" for e in self._log))

    @pyqtSlot()
    def clearLog(self) -> None:
        self._log = []
        self.logChanged.emit()

    # ---- engine events -----------------------------------------------------------------
    def _load_saved(self, quiet: bool = False) -> None:
        self._aliases = extras.load_alias_items()
        try:
            items = self.bridge.load_vault()
        except Exception as error:  # noqa: BLE001
            if quiet:  # a background reload never empties a list that is already showing
                return
            self._append_log("warning", f"Saved vault unavailable: {error}")
            from ..auth.session import SessionError
            if isinstance(error, SessionError):
                self._set(error=self._t("The key for your saved passwords is unavailable. "
                                        "Sign out and sign in again to restore them."))
            items = []
        self._set_items(items)
        if items:
            self._set(stage="done", status=self._t("{n} passwords").format(n=len(items)))
            if not quiet:
                self._append_log("info", f"Opened the local vault with {len(items)} passwords")

    def _on_message(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "status":
            text = str(event.get("message", ""))
            self._append_log("info", text)
            shown = i18n.translate_engine(text.splitlines()[0], self._language) if text else ""
            self._set(status=shown[:160] if shown else self._status)
        elif kind == "prompt":
            self._prompt = {"kind": str(event.get("kind", "")), "message": str(event.get("message", "")),
                            "devices": list(event.get("devices") or [])}
            self.promptChanged.emit()
            self._append_log("info", f"Waiting for {self._prompt['kind']}: {self._prompt['message'].splitlines()[-1]}")
            self._set(stage="prompt", error="")
        elif kind == "passwords":
            self._pending = list(event.get("items") or [])
        elif kind == "write":
            self._on_write_event(event)
        elif kind == "error":
            text = str(event.get("message", "Unknown error"))
            self._append_log("error", text)
            friendly = friendly_error(text, self.bridge.anisette_url, self._t)
            self._set(error=i18n.translate_engine(friendly, self._language) if friendly == text else friendly)
            if self._writing:
                self.toast.emit(self._t("Not saved: {reason}").format(reason=text.split(": ", 1)[-1][:120]))
            if "anisette" in text.lower() or "connection" in text.lower():
                self.checkAnisette()

    def _on_finished(self, code: int) -> None:
        self._clear_prompt()
        writing, self._writing = self._writing, False
        if writing and code == 0 and self._pending is None:     # a dry run: nothing to reload
            self._set(busy=False, status=self._t("{n} passwords").format(n=len(self._items)))
            return
        self._append_log("info" if code == 0 else "error", f"Operation finished (exit {code})")
        if code == 0 and self._pending is not None:
            self._set_items(self._pending)
            self._set(stage="done", busy=False, status=self._t("{n} passwords").format(n=len(self._items)))
            if self._items and not writing:
                self.toast.emit(self._t("Keychain up to date — {n} passwords").format(n=len(self._items)))
        else:
            self._set(busy=False, stage="done" if self._items else "signin",
                      status=self._t("Stopped") if code else self._status)
        self._pending = None

    # ---- icons -------------------------------------------------------------------------
    def _ensure_store(self) -> bool:
        if self.icon_store is None:
            try:
                self.icon_store = icons.IconStore()
            except Exception as error:  # noqa: BLE001 - icons are optional
                self._append_log("warning", f"Icon cache unavailable: {error}")
                return False
        return True

    @staticmethod
    def _subject(item: dict) -> str:
        site = icons.normalize_host(item.get("site") or "")
        return site or "title:" + str(item.get("name") or "").casefold()

    def _set_items(self, raw: list[dict]) -> None:
        self._raw = list(raw)
        self._publish()

    def _publish(self) -> None:
        store = self.icon_store if self._ensure_store() else None
        items = []
        for raw in self._raw:
            item = dict(raw)
            key = store.key_for(self._subject(item)) if store else ""
            entry = store.meta.get(key, {}) if store else {}
            item["iconKey"] = key
            item["icon"] = f"image://icons/{key}#{entry.get('v', 0)}" if entry.get("ok") else ""
            item["display"] = (entry.get("name") if not item.get("title") and entry.get("name") else None) or item["name"]
            item["customIcon"] = bool(entry.get("custom"))
            items.append(item)
        key = self.sortKey
        if key == "title":
            items.sort(key=lambda i: str(i["display"]).casefold())
        elif key == "modified":
            items.sort(key=lambda i: float(i.get("mdat") or 0))
        elif key == "created":
            items.sort(key=lambda i: float(i.get("cdat") or i.get("mdat") or 0))
        else:
            items.sort(key=lambda i: (str(i.get("site") or i["display"]).casefold().removeprefix("www."),
                                      str(i["display"]).casefold()))
        if self.sortDescending:
            items.reverse()
        self._items = items
        self.vaultChanged.emit()

    def _schedule_icons(self) -> None:
        """Queues every missing icon behind the ones rows asked for (explicit refresh)."""
        if not self.fetchIcons or not self._ensure_store():
            return
        for item in self._raw:
            host = icons.normalize_host(item.get("site") or "")
            if host:
                key = self.icon_store.key_for(host)
                if self.icon_store.needs_fetch(key):
                    self._enqueue(key, host, front=False)

    def _enqueue(self, key: str, host: str, *, front: bool) -> None:
        with self._icon_lock:
            self._icon_jobs = [job for job in self._icon_jobs if job[0] != key]
            if front:
                self._icon_jobs.insert(0, (key, host))
            else:
                self._icon_jobs.append((key, host))
            start = not (self._icon_thread and self._icon_thread.is_alive())
            if start:
                self._icon_thread = threading.Thread(target=self._icon_worker, daemon=True)
        if start:
            self._icon_thread.start()

    def _next_icon_job(self):
        with self._icon_lock:
            return self._icon_jobs.pop(0) if self._icon_jobs and self.fetchIcons else None

    def _icon_worker(self) -> None:
        while True:
            job = self._next_icon_job()
            if job is None:
                return
            key, host = job
            try:
                png, name = icons.fetch_site(host)
                self.iconFetched.emit(key, png, name, True)
            except Exception as error:  # noqa: BLE001 - one site never stops the others
                self.logged.emit("debug", f"icon for {host}: {error}")
                self.iconFetched.emit(key, b"", "", False)

    def _on_icon(self, key: str, png: bytes, name: str, ok: bool) -> None:
        if self.icon_store is None:
            return
        self.icon_store.put(key, png if ok else None, name=name)
        self._icons_tick.start()

    def _bump_icons(self) -> None:
        """Rows re-read their icon and name; the list itself is not rebuilt."""
        self._icon_revision += 1
        self.iconsChanged.emit()

    def _prefs_path(self) -> Path | None:
        try:
            from .. import paths
            return paths.vault_file().parent / "gui.json"
        except Exception:  # noqa: BLE001
            return None

    def _read_prefs(self) -> dict:
        path = self._prefs_path()
        try:
            data = json.loads(path.read_text()) if path and path.exists() else {}
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_prefs(self) -> None:
        path = self._prefs_path()
        if not path:
            return
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump({"fetch_icons": bool(self._prefs.get("fetch_icons", True)),
                       "language": self._prefs.get("language", "system"),
                       "anisette": self._prefs.get("anisette") or {},
                       "animations": bool(self._prefs.get("animations", True)),
                       "sort": self.sortKey, "sort_desc": self.sortDescending,
                       "sidebar": self.sidebarStyle,
                       "sidebar_visible": bool(self._prefs.get("sidebar_visible", True)),
                       "appearance": self.appearance,
                       "clipboard_seconds": self.clipboardSeconds,
                       "last_account": str(self._prefs.get("last_account") or "")}, handle)

    # ---- helpers -----------------------------------------------------------------------
    def _clear_prompt(self) -> None:
        self._prompt = {"kind": "", "message": "", "devices": []}
        self.promptChanged.emit()
        if self._stage == "prompt":
            self._set(stage="working")

    def _set(self, **values) -> None:
        for key, value in values.items():
            setattr(self, f"_{key}", value)
        self.changed.emit()

    _EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
    _ONCE = ("Secret Service unavailable",)

    def _append_log(self, level: str, text: str) -> None:
        text = self._EMAIL.sub(lambda m: mask_account(m.group(0)), text)
        once = next((marker for marker in self._ONCE if marker in text), None)
        if once:
            if once in self._seen_once:
                return
            self._seen_once.add(once)
        stamp = time.strftime("%H:%M:%S")
        last = self._log[-1] if self._log else None
        if last and last["base"] == text and last["level"] == level:
            repeat = last["repeat"] + 1
            entry = {**last, "time": stamp, "repeat": repeat, "text": f"{text}  (×{repeat})"}
            self._log = self._log[:-1] + [entry]
        else:
            entry = {"time": stamp, "level": level, "text": text, "base": text, "repeat": 1}
            self._log = (self._log + [entry])[-LOG_LIMIT:]
        self.logChanged.emit()


def create_engine(controller: Controller) -> QQmlApplicationEngine:
    """Loads the window with the controller, the encrypted icon provider, and no network."""
    engine = QQmlApplicationEngine()
    engine._network_factory = _OfflineNetworkFactory()  # kept alive with the engine
    engine.setNetworkAccessManagerFactory(engine._network_factory)
    engine.addImageProvider("icons", _IconProvider(controller))
    engine.addImageProvider("qr", _QrProvider(controller))
    engine.rootContext().setContextProperty("icp", controller)
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    return engine


def create_app(argv: list[str]) -> QGuiApplication:
    """The bundled Qt lacks the module its own file dialog needs, so a packaged copy has to
    use the system's dialog: Change Icon did nothing without it. The desktop's usual theme
    plugin (KDE's, for one) isn't bundled either, hence the portal."""
    before = os.environ.get("QT_QPA_PLATFORMTHEME")
    if os.environ.get("APPDIR") and before not in ("gtk3", "xdgdesktopportal"):
        os.environ["QT_QPA_PLATFORMTHEME"] = "xdgdesktopportal"
    app = QGuiApplication(argv)
    # Programs started from here (browsers) keep the desktop's own setting.
    if before is None:
        os.environ.pop("QT_QPA_PLATFORMTHEME", None)
    else:
        os.environ["QT_QPA_PLATFORMTHEME"] = before
    return app


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="icp-gui")
    parser.add_argument("--anisette", help="anisette service URL (default: $ICP_ANISETTE_URL "
                        "or http://127.0.0.1:6969)")
    parser.add_argument("--classic", action="store_true", help="open the previous Qt Widgets window")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.classic:
        from .window import main as classic_main
        return classic_main((["--anisette", args.anisette] if args.anisette else [])
                            + (["--smoke-test"] if args.smoke_test else []))
    harden_process()
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    app = create_app(sys.argv[:1])
    app.setApplicationName("Passwords")
    app.setDesktopFileName("icloud-keychain")
    controller = Controller(args.anisette)
    controller._appearance_updated()
    engine = create_engine(controller)
    if not engine.rootObjects():
        print("QML failed to load", file=sys.stderr)
        return 1
    print(f"QT_PLATFORM={app.platformName()}", flush=True)
    if args.smoke_test:
        QTimer.singleShot(3000, app.quit)
    code = app.exec()
    # Tear the window down while the controller it reads still exists.
    for root in engine.rootObjects():
        root.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    del engine
    return code
