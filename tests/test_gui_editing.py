"""Editing and adding logins from the window: what is sent, and that a dry run comes first."""

import unittest
from unittest import mock

try:
    from icp.gui import bridge as gui_bridge
    from icp.gui.glass import Controller
except ImportError:  # PyQt6 missing
    gui_bridge = None


@unittest.skipIf(gui_bridge is None, "needs PyQt6")
class EditChangesTests(unittest.TestCase):
    item = {"domain": "example.com", "username": "me", "password": "old", "title": "Ex",
            "notes": "", "uuid": "U1"}

    def test_only_changed_fields_are_sent(self):
        form = {"site": "example.com", "username": "me", "password": "new", "title": "Ex", "notes": ""}
        self.assertEqual(Controller.edit_changes(self.item, form), {"password": "new"})

    def test_website_and_username_changes_are_kept(self):
        form = {"site": " other.com ", "username": "you", "password": "old", "title": "Ex", "notes": "n"}
        self.assertEqual(Controller.edit_changes(self.item, form),
                         {"site": "other.com", "username": "you", "notes": "n"})

    def test_nothing_changed(self):
        form = {"site": "example.com", "username": "me", "password": "old", "title": "Ex", "notes": ""}
        self.assertEqual(Controller.edit_changes(self.item, form), {})


@unittest.skipIf(gui_bridge is None, "needs PyQt6")
class BridgeWriteTests(unittest.TestCase):
    def run_write(self, op, apply, result):
        b = gui_bridge.IcpBridge("http://127.0.0.1:6969")
        events = []
        b.message.connect(events.append)
        lock = mock.Mock()
        with mock.patch("icp.cli.app._write_session", return_value=(lock, "client")), \
             mock.patch("icp.cli.app._patch_vault") as patch_vault, \
             mock.patch("icp.cli.app._append_vault") as append_vault, \
             mock.patch("icp.keychain.write.edit", return_value=result) as edit, \
             mock.patch("icp.keychain.write.create", return_value=result) as create, \
             mock.patch.object(b, "load_vault", return_value=[]):
            b._write_op = (op, apply)
            self.assertEqual(b._write(), 0)
        lock.close.assert_called_once()
        return events, edit, create, patch_vault, append_vault

    def test_dry_run_sends_nothing_and_reports_the_diff(self):
        op = {"kind": "edit", "domain": "example.com", "username": "me", "uuid": "U1",
              "changes": {"password": "new"}}
        events, edit, _, patch_vault, _ = self.run_write(op, False, {"diff": ["password: changed"]})
        self.assertFalse(edit.call_args.kwargs["apply"])
        self.assertEqual(edit.call_args.kwargs["uuid"], "U1")
        patch_vault.assert_not_called()
        self.assertEqual(events, [{"type": "write", "kind": "edit", "applied": False,
                                   "diff": ["password: changed"], "warnings": []}])

    def test_apply_updates_the_local_vault(self):
        op = {"kind": "edit", "domain": "example.com", "username": "me", "uuid": "",
              "changes": {"trash": True}}
        events, edit, _, patch_vault, _ = self.run_write(op, True, {"diff": [], "login": {}})
        self.assertTrue(edit.call_args.kwargs["apply"])
        self.assertIsNone(edit.call_args.kwargs["uuid"])
        patch_vault.assert_called_once()
        self.assertEqual([e["type"] for e in events], ["write", "passwords"])

    def test_add_creates_and_appends(self):
        op = {"kind": "add", "site": "new.com", "username": "me", "password": "pw",
              "title": None, "notes": None}
        _, _, create, _, append_vault = self.run_write(
            op, True, {"diff": ["new login"], "login_item": {}, "warnings": []})
        self.assertEqual(create.call_args.args[1:4], ("new.com", "me", "pw"))
        append_vault.assert_called_once()


if __name__ == "__main__":
    unittest.main()
