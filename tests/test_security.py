import unittest

from icp.vault import security


def login(domain, password, username="me@example.com", **extra):
    return {"domain": domain, "password": password, "username": username, **extra}


class ReusedTests(unittest.TestCase):
    def test_same_password_on_two_websites_is_reused(self):
        items = security.assess([login("github.com", "Tr0ub4dor&3x!"), login("gitlab.com", "Tr0ub4dor&3x!")])
        self.assertEqual(items[0]["reusedWith"], ["gitlab.com"])
        self.assertEqual(items[1]["reusedWith"], ["github.com"])

    def test_subdomains_of_one_website_are_not_reuse(self):
        items = security.assess([login("www.example.co.uk", "Tr0ub4dor&3x!"),
                                 login("login.example.co.uk", "Tr0ub4dor&3x!")])
        self.assertEqual([i["reusedWith"] for i in items], [[], []])

    def test_apple_shared_credential_domains_are_one_website(self):
        # Apple lists envato.com and themeforest.net as sharing one account.
        items = security.assess([login("envato.com", "Tr0ub4dor&3x!"), login("themeforest.net", "Tr0ub4dor&3x!")])
        self.assertEqual([i["reusedWith"] for i in items], [[], []])

    def test_wifi_networks_are_never_flagged(self):
        items = security.assess([login("AirPort", "12345678", wifi=True), login("example.com", "12345678")])
        self.assertEqual((items[0]["weak"], items[0]["reusedWith"]), (False, []))
        self.assertEqual(items[1]["reusedWith"], [])


class WeakTests(unittest.TestCase):
    def test_weak_passwords(self):
        for password in ("short1!", "password123", "abcdefghij", "aaaaaaaa1!", "Qwerty1234", "11111111111"):
            self.assertTrue(security.is_weak(password), password)

    def test_password_containing_the_account_name_is_weak(self):
        self.assertTrue(security.is_weak("Martina#2024xyz", "martina@example.com"))

    def test_strong_passwords(self):
        for password in ("Tr0ub4dor&3x!", "xkcd-correct-horse-battery", "vYp9-kd2Q-rT7m-Wz3c"):
            self.assertFalse(security.is_weak(password), password)


class DomainTests(unittest.TestCase):
    def test_registrable_domain(self):
        self.assertEqual(security.registrable_domain("https://www.mail.example.co.uk/login"), "example.co.uk")
        self.assertEqual(security.registrable_domain("accounts.google.com"), "google.com")
        self.assertEqual(security.registrable_domain("192.168.1.1"), "192.168.1.1")


if __name__ == "__main__":
    unittest.main()
