import os
import tempfile
import unittest
from unittest import mock

from icp.gui import extras
from icp.hme.client import HmeAlias


def alias(address, label="", active=True):
    return HmeAlias(anonymous_id="id", address=address, label=label, note="note",
                    forward_to="me@icloud.com", is_active=active, domain="shop.example",
                    created_at=1700000000.0)


class AliasTests(unittest.TestCase):
    def test_aliases_become_sorted_rows_without_passwords(self):
        rows = extras.alias_items([alias("b@privaterelay.appleid.com", "Zebra"),
                                   alias("a@privaterelay.appleid.com", "", active=False)])
        self.assertEqual([r["name"] for r in rows], ["a@privaterelay.appleid.com", "Zebra"])
        first = rows[0]
        self.assertTrue(first["alias"])
        self.assertEqual(first["password"], "")
        self.assertFalse(first["active"])
        self.assertEqual(first["forwardTo"], "me@icloud.com")
        self.assertEqual(first["site"], "shop.example")

    def test_unreadable_cache_gives_no_rows_and_is_not_deleted(self):
        import icp.hme.store
        with mock.patch.object(icp.hme.store, "load_aliases", side_effect=ValueError("bad key")) as load:
            self.assertEqual(extras.load_alias_items(), [])
        load.assert_called_once_with(strict=True)  # strict reads raise instead of deleting the cache


class WifiTests(unittest.TestCase):
    def test_wpa_settings(self):
        settings = extras.wifi_settings("Home", "correct horse")
        self.assertEqual(settings["802-11-wireless"]["ssid"], ("ay", b"Home"))
        self.assertEqual(settings["802-11-wireless-security"]["psk"], ("s", "correct horse"))

    def test_rejects_passwords_that_are_not_wpa(self):
        for password in ("short", "x" * 64):
            with self.assertRaises(extras.WifiError):
                extras.wifi_settings("Home", password)
        extras.wifi_settings("Home", "a" * 64)  # a 64-digit hex key is valid

    def test_rejects_bad_network_names(self):
        for ssid in ("", "n" * 33):
            with self.assertRaises(extras.WifiError):
                extras.wifi_settings(ssid, "correct horse")


class AutostartTests(unittest.TestCase):
    def test_open_at_login_writes_and_removes_the_entry(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": home}):
            self.assertFalse(extras.open_at_login())
            extras.set_open_at_login(True)
            self.assertTrue(extras.open_at_login())
            text = extras.autostart_file().read_text()
            self.assertIn("Exec=", text)
            self.assertIn("gui", text)
            extras.set_open_at_login(False)
            self.assertFalse(extras.open_at_login())
            extras.set_open_at_login(False)  # removing twice is fine


if __name__ == "__main__":
    unittest.main()
