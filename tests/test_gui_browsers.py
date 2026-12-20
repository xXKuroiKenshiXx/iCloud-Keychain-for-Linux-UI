"""Finding browsers and connecting the extension's native host (no Qt needed)."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from icp.gui import browsers


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.patches = [
            mock.patch.object(browsers, "_home", return_value=self.home),
            mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.home / "data")}),
            mock.patch.object(browsers.shutil, "which", return_value=None),
            mock.patch.object(browsers.os, "access", return_value=False),   # /opt installs
            mock.patch.object(browsers, "_flatpak_installed", return_value=False),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def brave(self):
        (self.home / ".config/BraveSoftware/Brave-Browser").mkdir(parents=True)
        return next(i for i in browsers.scan() if i.spec.key == "brave")

    def test_finds_browsers_by_their_profile_folder(self):
        self.assertEqual(browsers.scan(), [])
        inst = self.brave()
        self.assertEqual(inst.label, "Brave")

    def test_predicted_id_matches_chromiums_rule(self):
        # Chromium maps the first 32 hex digits of sha256(path) onto the letters a-p.
        ext_id = browsers.predicted_chromium_id(Path("/x"))
        self.assertEqual(len(ext_id), 32)
        self.assertTrue(set(ext_id) <= set("abcdefghijklmnop"))

    def test_connect_copies_the_extension_and_registers_the_host(self):
        inst = self.brave()
        self.assertFalse(browsers.status(inst).host)
        written = browsers.connect(inst, "http://127.0.0.1:6969")
        manifest = json.loads(written[0].read_text())
        self.assertEqual(manifest["name"], "org.icp.native")
        self.assertEqual(manifest["allowed_origins"],
                         [f"chrome-extension://{browsers.predicted_chromium_id()}/"])
        self.assertTrue((browsers.extension_dir() / "manifest.json").is_file())
        launcher = Path(manifest["path"]).read_text()
        self.assertIn("ICP_ANISETTE_URL=http://127.0.0.1:6969", launcher)
        self.assertIn("icp.vault.host", launcher)
        st = browsers.status(inst)
        self.assertTrue(st.host)
        self.assertEqual(st.extension, "missing")
        self.assertFalse(st.ready)

    def test_loaded_extension_is_seen_in_chromium_preferences(self):
        inst = self.brave()
        browsers.connect(inst)
        prefs = inst.data_dir() / "Default" / "Preferences"
        prefs.parent.mkdir(parents=True)
        ext_id = browsers.predicted_chromium_id()
        prefs.write_text(json.dumps({"extensions": {"settings": {
            ext_id: {"path": str(browsers.extension_dir()), "state": 1}}}}))
        self.assertTrue(browsers.status(inst).ready)

    def test_firefox_temporary_add_on(self):
        profile = self.home / ".mozilla/firefox/abc.default"
        profile.mkdir(parents=True)
        (profile / "extensions.json").write_text(json.dumps({"addons": [
            {"id": browsers.GECKO_ID, "active": True, "location": "app-temporary"}]}))
        inst = next(i for i in browsers.scan() if i.spec.key == "firefox")
        browsers.connect(inst)
        st = browsers.status(inst)
        self.assertTrue(st.ready)
        self.assertTrue(st.temporary)
        browsers.disconnect(inst)
        self.assertFalse(browsers.status(inst).host)

    def test_firefox_fork_can_turn_off_the_signature_check(self):
        profile = self.home / ".librewolf/abc.default"
        profile.mkdir(parents=True)
        (profile / "prefs.js").write_text("")
        inst = next(i for i in browsers.scan() if i.spec.key == "librewolf")
        self.assertFalse(browsers.status(inst).unsigned_ok)
        self.assertEqual(browsers.keep_option(inst), "pref")   # forks don't enforce signing
        self.assertEqual(browsers.turn_off_signing(inst), 1)
        self.assertEqual(browsers.turn_off_signing(inst), 1)   # idempotent
        self.assertEqual((profile / "user.js").read_text().count(browsers.SIGNING_PREF), 1)
        self.assertTrue(browsers.status(inst).unsigned_ok)
        browsers.connect(inst)
        self.assertIn("Install Extension", browsers.next_step(inst, browsers.status(inst), "pref"))

    def test_release_firefox_without_known_flags_only_takes_a_temporary_add_on(self):
        (self.home / ".mozilla/firefox").mkdir(parents=True)
        inst = next(i for i in browsers.scan() if i.spec.key == "firefox")
        self.assertEqual(browsers.keep_option(inst), "")
        with mock.patch.object(browsers, "build_flags",
                               return_value={"MOZ_REQUIRE_SIGNING": True, "MOZ_UNSIGNED_SYSTEM_SCOPE": True}), \
             mock.patch.object(browsers, "system_installed", return_value=False):
            self.assertEqual(browsers.keep_option(inst), "system")

    def test_xpi_holds_the_extension(self):
        import zipfile
        with zipfile.ZipFile(browsers.build_xpi()) as z:
            self.assertIn("manifest.json", z.namelist())

    def test_appimage_starts_the_host_through_itself(self):
        with mock.patch.dict(os.environ, {"APPIMAGE": "/apps/iCloud.AppImage"}):
            self.assertEqual(browsers.host_command(), ["/apps/iCloud.AppImage", "--host"])


if __name__ == "__main__":
    unittest.main()
