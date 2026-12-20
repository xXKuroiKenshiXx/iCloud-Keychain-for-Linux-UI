"""Find the browsers on this computer and connect the autofill extension to them.

Qt-free so it can be tested. The browser list, the profile files read to tell whether the
extension is loaded, and the Chromium extension ID trick follow Arthur Lee's icp-gui
(https://github.com/Mrarthtato/icp-gui, MIT).

Connecting a browser means:
- copying `extension/` to a fixed folder in the user's data directory, so the folder the
  browser loads (and so the extension ID Chromium derives from its path) stays the same when
  the app moves or an AppImage is mounted somewhere new;
- writing a host launcher there that starts this app's native host;
- writing the native-messaging manifest into each folder the browser reads.

Adding the extension itself takes one step in the browser: Chromium-family browsers only load
unpacked extensions from their extensions page, and Firefox release builds only keep add-ons
signed by Mozilla, so there it is added as a temporary add-on.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
from pathlib import Path

FIREFOX, CHROMIUM = "firefox", "chromium"
SYSTEM, FLATPAK, SNAP = "system", "flatpak", "snap"
HOST_NAME = "org.icp.native"
GECKO_ID = "icp-linux@local"     # browser_specific_settings.gecko.id in extension/manifest.json
FLATPAK_TALK = "org.freedesktop.Flatpak"
FIREFOX_DEBUG_URL = "about:debugging#/runtime/this-firefox"


@dataclasses.dataclass(frozen=True)
class Spec:
    key: str
    name: str
    family: str
    bins: tuple = ()
    opt: tuple = ()             # absolute paths of tarball/opt installs
    data: str = ""              # Firefox family: profile root under home; Chromium: config dir
    flatpak: str = ""
    snap: str = ""
    scheme: str = "chrome"      # Chromium family: <scheme>://extensions


SPECS = (
    Spec("firefox", "Firefox", FIREFOX,
         ("firefox", "firefox-esr", "firefox-developer-edition", "firefox-nightly", "firefox-beta"),
         ("/opt/firefox/firefox",), ".mozilla/firefox", "org.mozilla.firefox", "firefox"),
    Spec("zen", "Zen", FIREFOX, ("zen-browser", "zen"),
         ("/opt/zen-browser-bin/zen-bin", "/opt/zen/zen"), ".zen", "app.zen_browser.zen"),
    Spec("librewolf", "LibreWolf", FIREFOX, ("librewolf",), ("/opt/librewolf/librewolf",),
         ".librewolf", "io.gitlab.librewolf-community"),
    Spec("floorp", "Floorp", FIREFOX, ("floorp",), ("/opt/floorp/floorp",), ".floorp",
         "one.ablaze.floorp"),
    Spec("waterfox", "Waterfox", FIREFOX, ("waterfox",), ("/opt/waterfox/waterfox",),
         ".waterfox", "net.waterfox.waterfox"),
    Spec("chrome", "Google Chrome", CHROMIUM, ("google-chrome-stable", "google-chrome"),
         ("/opt/google/chrome/chrome",), "google-chrome", "com.google.Chrome"),
    Spec("chromium", "Chromium", CHROMIUM, ("chromium", "chromium-browser"), (), "chromium",
         "org.chromium.Chromium", "chromium"),
    Spec("brave", "Brave", CHROMIUM, ("brave", "brave-browser", "brave-browser-stable"),
         ("/opt/brave.com/brave/brave",), "BraveSoftware/Brave-Browser", "com.brave.Browser",
         "brave", scheme="brave"),
    Spec("edge", "Microsoft Edge", CHROMIUM, ("microsoft-edge-stable", "microsoft-edge"),
         ("/opt/microsoft/msedge/msedge",), "microsoft-edge", "com.microsoft.Edge", scheme="edge"),
    Spec("vivaldi", "Vivaldi", CHROMIUM, ("vivaldi", "vivaldi-stable"),
         ("/opt/vivaldi/vivaldi",), "vivaldi", "com.vivaldi.Vivaldi", scheme="vivaldi"),
    Spec("opera", "Opera", CHROMIUM, ("opera",), ("/usr/lib/x86_64-linux-gnu/opera/opera",),
         "opera", "com.opera.Opera", "opera", scheme="opera"),
    Spec("helium", "Helium", CHROMIUM, ("helium", "helium-browser"),
         ("/opt/helium-browser-bin/helium",), "net.imput.helium", scheme="helium"),
    Spec("thorium", "Thorium", CHROMIUM, ("thorium-browser",),
         ("/opt/chromium.org/thorium/thorium",), "thorium"),
)


@dataclasses.dataclass(frozen=True)
class Install:
    """One browser install found on this computer."""
    spec: Spec
    kind: str                   # SYSTEM | FLATPAK | SNAP
    launch: tuple               # argv that starts it; empty if only its profile was found
    root: Path                  # what the browser sees as home for its data

    @property
    def key(self) -> str:
        return f"{self.spec.key}:{self.kind}"

    @property
    def label(self) -> str:
        return self.spec.name + {SYSTEM: "", FLATPAK: " (Flatpak)", SNAP: " (Snap)"}[self.kind]

    def data_dir(self) -> Path:
        """Firefox family: the profiles root. Chromium family: the user data dir."""
        if self.spec.family == FIREFOX:
            legacy = self.root / self.spec.data
            if self.spec.data.startswith(".mozilla/"):
                # Firefox 147+ keeps new profiles under $XDG_CONFIG_HOME/mozilla.
                xdg = self.root / ".config" / "mozilla" / self.spec.data.split("/", 1)[1]
                if xdg.is_dir():
                    return xdg
            return legacy
        if self.kind == FLATPAK:
            return self.root / "config" / self.spec.data
        if self.kind == SNAP:
            return self.root / self.spec.data
        return self.root / ".config" / self.spec.data

    def host_dirs(self) -> list[Path]:
        if self.spec.family == CHROMIUM:
            return [self.data_dir() / "NativeMessagingHosts"]
        dirs = [self.root / self.spec.data.split("/")[0] / "native-messaging-hosts",
                self.root / ".mozilla" / "native-messaging-hosts",
                self.root / ".config" / "mozilla" / "native-messaging-hosts"]
        return list(dict.fromkeys(dirs))


# --- discovery ------------------------------------------------------------------------------

def _home() -> Path:
    return Path.home()


def _flatpak_installed(app_id: str) -> bool:
    return any(Path(p).expanduser().is_dir() for p in
               (f"/var/lib/flatpak/app/{app_id}", f"~/.local/share/flatpak/app/{app_id}"))


def scan() -> list[Install]:
    """Every supported browser found, as a system package, Flatpak or Snap."""
    found = []
    home = _home()
    for spec in SPECS:
        exe = next((p for p in (shutil.which(b) for b in spec.bins) if p), None)
        exe = exe or next((p for p in spec.opt if os.access(p, os.X_OK)), None)
        system = Install(spec, SYSTEM, (exe,) if exe else (), home)
        if exe or system.data_dir().is_dir():
            found.append(system)
        if spec.flatpak and _flatpak_installed(spec.flatpak):
            found.append(Install(spec, FLATPAK, ("flatpak", "run", spec.flatpak),
                                 home / ".var" / "app" / spec.flatpak))
        if spec.snap and Path(f"/snap/bin/{spec.snap}").exists():
            found.append(Install(spec, SNAP, (f"/snap/bin/{spec.snap}",),
                                 home / "snap" / spec.snap / "common"))
    return found


# --- where things live ----------------------------------------------------------------------

def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser() / "icp"


def extension_dir() -> Path:
    """The fixed folder browsers load the extension from."""
    return _data_home() / "extension"


def bundled_extension() -> Path | None:
    """The extension shipped with this copy of the app: the AppImage's copy, else the
    repository checkout's."""
    candidates = []
    if os.environ.get("APPDIR"):
        candidates.append(Path(os.environ["APPDIR"]) / "usr" / "share" / "icp" / "extension")
    candidates.append(Path(__file__).resolve().parents[2] / "extension")
    return next((c for c in candidates if (c / "manifest.json").is_file()), None)


def install_extension_files() -> Path:
    """Copies the bundled extension to `extension_dir()`, replacing an older copy."""
    source = bundled_extension()
    if source is None:
        raise FileNotFoundError("The browser extension is missing from this copy of the app.")
    target = extension_dir()
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    return target


def host_command() -> list[str]:
    """The command that starts this app's native host."""
    if os.environ.get("APPIMAGE"):
        return [os.environ["APPIMAGE"], "--host"]
    return [sys.executable, "-m", "icp.vault.host"]


def write_host_launcher(anisette_url: str = "") -> Path:
    """A launcher for the native host. A browser started from the desktop has no shell
    variables, so it carries the anisette URL (background syncs need it) and finds the
    session bus for the keyring."""
    f = _data_home() / "icp-host.sh"
    f.parent.mkdir(parents=True, exist_ok=True)
    env = f"export ICP_ANISETTE_URL={shlex.quote(anisette_url)}\n" if anisette_url else ""
    f.write_text(
        "#!/bin/sh\n"
        "# Written by iCloud Keychain: starts the native host for the browser extension.\n"
        f"{env}"
        'if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]; then\n'
        '  bus="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/bus"\n'
        '  [ -S "$bus" ] && export DBUS_SESSION_BUS_ADDRESS="unix:path=$bus"\n'
        "fi\n"
        f"exec {shlex.join(host_command())} \"$@\"\n")
    f.chmod(0o755)
    return f


# --- extension identity and state ----------------------------------------------------------

def predicted_chromium_id(path: Path | None = None) -> str:
    """The ID Chromium gives an unpacked extension loaded from `path`: the first 16 bytes of
    the SHA-256 of its absolute path, hex-encoded with 0-f mapped to a-p."""
    path = extension_dir() if path is None else path
    digest = hashlib.sha256(os.path.realpath(path).encode()).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _is_ours(path: str) -> bool:
    if not path:
        return False
    manifest = _read_json(Path(path) / "manifest.json") or {}
    gecko = ((manifest.get("browser_specific_settings") or {}).get("gecko") or {}).get("id")
    return gecko == GECKO_ID


@dataclasses.dataclass
class Status:
    extension: str              # "installed" | "disabled" | "missing"
    ext_id: str                 # Chromium: the real ID if loaded, else the predicted one
    host: bool                  # host manifest present and pointing at this extension
    sandbox_ok: bool            # Flatpak: may start programs outside its sandbox
    temporary: bool = False     # Firefox: loaded as a temporary add-on

    @property
    def ready(self) -> bool:
        return self.extension == "installed" and self.host and self.sandbox_ok


def _chromium_extension(inst: Install) -> tuple[str, str]:
    state, ext_id = "missing", ""
    data = inst.data_dir()
    for prefs in [*data.glob("Default/*Preferences"), *data.glob("Profile */*Preferences")]:
        if prefs.name not in ("Preferences", "Secure Preferences"):
            continue
        settings = ((_read_json(prefs) or {}).get("extensions") or {}).get("settings") or {}
        for eid, v in settings.items():
            if not isinstance(v, dict) or not _is_ours(v.get("path", "")):
                continue
            ext_id = eid
            if v.get("state", 1) == 1 and not v.get("disable_reasons"):
                return "installed", eid
            state = "disabled"
    return state, ext_id


def _firefox_extension(inst: Install) -> tuple[str, bool]:
    state = "missing"
    for f in inst.data_dir().glob("*/extensions.json"):
        for addon in (_read_json(f) or {}).get("addons", []):
            if addon.get("id") == GECKO_ID:
                if addon.get("active"):
                    return "installed", addon.get("location") == "app-temporary"
                state = "disabled"
    return state, False


def flatpak_talk_granted(app_id: str) -> bool:
    for f in (Path("~/.local/share/flatpak/overrides").expanduser() / app_id,
              Path("/var/lib/flatpak/overrides") / app_id):
        try:
            if f"{FLATPAK_TALK}=talk" in f.read_text():
                return True
        except OSError:
            pass
    return False


def status(inst: Install) -> Status:
    temporary = False
    if inst.spec.family == CHROMIUM:
        ext, real_id = _chromium_extension(inst)
        ext_id = real_id or predicted_chromium_id()
        wanted, key = f"chrome-extension://{ext_id}/", "allowed_origins"
    else:
        (ext, temporary), ext_id = _firefox_extension(inst), GECKO_ID
        wanted, key = GECKO_ID, "allowed_extensions"
    host = all(
        wanted in (m.get(key) or []) and Path(m.get("path", "")).exists()
        for m in [_read_json(d / f"{HOST_NAME}.json") or {} for d in inst.host_dirs()])
    sandbox_ok = flatpak_talk_granted(inst.spec.flatpak) if inst.kind == FLATPAK else True
    return Status(ext, ext_id, host, sandbox_ok, temporary)


# --- actions --------------------------------------------------------------------------------

def connect(inst: Install, anisette_url: str = "", ext_id: str = "") -> list[Path]:
    """Copies the extension, writes the host launcher and registers the host with `inst`.
    A Flatpak browser gets a small script inside its sandbox that hands over to the host via
    flatpak-spawn (which needs the permission `flatpak_permission_command` grants)."""
    install_extension_files()
    path = write_host_launcher(anisette_url)
    if inst.kind == FLATPAK:
        inner = inst.root / "data" / "icp" / "icp-host.sh"
        inner.parent.mkdir(parents=True, exist_ok=True)
        inner.write_text(f"#!/bin/sh\nexec flatpak-spawn --host {shlex.quote(str(path))} \"$@\"\n")
        inner.chmod(0o755)
        path = inner
    manifest = {"name": HOST_NAME, "description": "Apple Passwords native messaging host",
                "path": str(path), "type": "stdio"}
    if inst.spec.family == CHROMIUM:
        manifest["allowed_origins"] = [f"chrome-extension://{ext_id or predicted_chromium_id()}/"]
    else:
        manifest["allowed_extensions"] = [GECKO_ID]
    written = []
    for d in inst.host_dirs():
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{HOST_NAME}.json"
        f.write_text(json.dumps(manifest, indent=2) + "\n")
        written.append(f)
    return written


def disconnect(inst: Install) -> None:
    for d in inst.host_dirs():
        (d / f"{HOST_NAME}.json").unlink(missing_ok=True)


def flatpak_permission_command(inst: Install) -> str:
    return f"flatpak override --user --talk-name={FLATPAK_TALK} {inst.spec.flatpak}"


def extensions_url(inst: Install) -> str:
    return FIREFOX_DEBUG_URL if inst.spec.family == FIREFOX else f"{inst.spec.scheme}://extensions"


def next_step(inst: Install, st: Status) -> str:
    """What is still left to do, in a sentence or two (English; the UI translates it)."""
    if st.ready:
        if st.temporary:
            return "Ready until the browser restarts. Firefox removes temporary add-ons when it quits."
        return "Ready. Click the extension's toolbar icon on a login page."
    if not st.host:
        return "Click Connect to let this browser talk to the app."
    if not st.sandbox_ok:
        return "Flatpak keeps this browser from starting the app. Allow it with the command below."
    if st.extension == "disabled":
        return "The extension is turned off. Turn it on in the browser's extensions page."
    if inst.spec.family == CHROMIUM:
        return "Open the extensions page, turn on Developer mode, click Load unpacked and choose the extension folder."
    return "Open the debugging page, click Load Temporary Add-on and choose manifest.json in the extension folder."


def launch(argv: list[str]) -> bool:
    try:
        p = subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    except OSError:
        return False
    # Reap it: browsers often hand off to a running instance and quit at once.
    threading.Thread(target=p.wait, daemon=True).start()
    return True


def open_browser(inst: Install) -> bool:
    """Brings the browser up. Browsers refuse to open their internal pages when another
    program asks, so the page address is copied for the user to paste instead."""
    return bool(inst.launch) and launch([*inst.launch, "--new-window"])
