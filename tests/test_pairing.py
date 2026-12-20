"""Pairing a browser with a six-digit code before the native host serves it logins."""

import io
import json
import os
import stat
import struct
import tempfile
import unittest
from unittest import mock

from icp.vault import host, pairing
from icp.vault.host import Credential, CredentialStore


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_right_code_gives_a_token_once(self):
        code = pairing.new_code(now=1000)["code"]
        self.assertRegex(code, r"^\d{6}$")
        token = pairing.pair(code, "Firefox", now=1010)
        self.assertTrue(token)
        self.assertTrue(pairing.is_paired(token))
        self.assertIsNone(pairing.pair(code, "Firefox", now=1011))   # used up
        self.assertEqual([b["browser"] for b in pairing.paired_browsers()], ["Firefox"])

    def test_wrong_and_expired_codes_are_refused(self):
        code = pairing.new_code(now=1000)["code"]
        wrong = "000000" if code != "000000" else "111111"
        self.assertIsNone(pairing.pair(wrong, now=1001))
        self.assertIsNone(pairing.pair(code, now=1000 + pairing.CODE_SECONDS + 1))

    def test_code_stops_working_after_too_many_tries(self):
        code = pairing.new_code(now=1000)["code"]
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(pairing.MAX_TRIES):
            pairing.pair(wrong, now=1001)
        self.assertIsNone(pairing.pair(code, now=1002))
        self.assertIsNone(pairing.pending_code(now=1002))

    def test_only_hashes_are_stored_and_files_are_private(self):
        code = pairing.new_code()["code"]
        token = pairing.pair(code, "Brave")
        f = pairing._paired_file()
        self.assertNotIn(token, f.read_text())
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)

    def test_forget_unpairs(self):
        token = pairing.pair(pairing.new_code()["code"], "Chromium")
        pairing.forget(pairing.paired_browsers()[0]["id"])
        self.assertFalse(pairing.is_paired(token))
        self.assertFalse(pairing.is_paired(""))


class GatedHostTests(PairingTests):
    def setUp(self):
        super().setUp()
        self.store = CredentialStore([Credential(domain="example.com", username="me", password="pw")])

    def test_unpaired_browser_gets_no_logins(self):
        r = host.gated({"cmd": "match", "domain": "example.com"}, self.store)
        self.assertFalse(r["ok"])
        self.assertTrue(r["needsPairing"])
        self.assertNotIn("credentials", r)
        self.assertTrue(host.gated({"cmd": "ping", "token": "made-up"}, self.store)["needsPairing"])

    def test_pairing_then_matching(self):
        code = pairing.new_code()["code"]
        r = host.gated({"cmd": "pair", "code": code, "browser": "Firefox"}, self.store)
        self.assertTrue(r["ok"])
        m = host.gated({"cmd": "match", "domain": "example.com", "token": r["token"]}, self.store)
        self.assertEqual(m["credentials"][0]["password"], "pw")

    def test_extension_can_ask_for_a_code_without_seeing_it(self):
        r = host.gated({"cmd": "requestPairing"}, self.store)
        self.assertEqual(r, {"ok": True})
        self.assertIsNotNone(pairing.pending_code())

    def test_wrong_pair_code_is_explained(self):
        pairing.new_code()
        r = host.gated({"cmd": "pair", "code": "abc"}, self.store)
        self.assertFalse(r["ok"])
        self.assertIn("expired", r["error"])

    def test_serve_with_pairing_gates_every_request(self):
        payload = json.dumps({"cmd": "match", "domain": "example.com"}).encode()
        out = io.BytesIO()
        host.serve(self.store, instream=io.BytesIO(struct.pack("<I", len(payload)) + payload),
                   outstream=out, pairing=True)
        reply = json.loads(out.getvalue()[4:])
        self.assertTrue(reply["needsPairing"])


if __name__ == "__main__":
    unittest.main()
