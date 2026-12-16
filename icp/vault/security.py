"""Local password security checks: reused and weak passwords, like Apple's Security
Recommendations.

Apple does not sync a "weak" or "reused" flag; every Passwords client works them out on its
own from the vault. This module does the same, offline, and never sends a password anywhere.

- **Reused**: the same password saved for two or more different websites. Websites that share
  one account (google.com and youtube.com, or a renamed domain) count as one website, using
  Apple's own list from apple/password-manager-resources (`data/apple-shared-credentials.json`,
  MIT licence, see `data/README.md`).
- **Weak**: an approximation of Apple's "easily guessed" check, whose exact rules Apple does
  not publish: short passwords, a single kind of character, repeated or sequential characters,
  common passwords, and passwords that contain the account name.
"""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path

_DATA = Path(__file__).with_name("data") / "apple-shared-credentials.json"

# Second-level labels under which the registrable domain takes three labels (example.co.uk).
_SECOND_LEVEL = {"co", "com", "net", "org", "gov", "edu", "ac", "gob", "mil", "ne", "or", "go"}

_COMMON = {
    "123456", "123456789", "12345678", "12345", "1234567", "1234567890", "111111", "000000",
    "password", "password1", "password123", "qwerty", "qwerty123", "qwertyuiop", "abc123",
    "iloveyou", "admin", "welcome", "monkey", "dragon", "letmein", "football", "baseball",
    "sunshine", "princess", "master", "shadow", "superman", "michael", "trustno1", "login",
    "starwars", "passw0rd", "p@ssw0rd", "contraseña", "contrasena", "asdfghjkl", "zxcvbnm",
    "1q2w3e4r", "1qaz2wsx", "q1w2e3r4", "aa123456", "secret", "hello123", "freedom",
}
_ROWS = ("abcdefghijklmnopqrstuvwxyz", "0123456789", "qwertyuiop", "asdfghjkl", "zxcvbnm")


def registrable_domain(host: str) -> str:
    """`www.mail.example.co.uk` -> `example.co.uk`; an IP or a bare name is returned as is."""
    host = (host or "").strip().lower().rstrip(".")
    host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", host).split("/")[0].split(":")[0]
    labels = [label for label in host.split(".") if label]
    if len(labels) <= 2 or all(label.isdigit() for label in labels):
        return ".".join(labels)
    take = 3 if labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2 else 2
    return ".".join(labels[-take:])


@functools.lru_cache(maxsize=1)
def _shared_groups() -> dict[str, str]:
    """Maps each domain in Apple's list to one representative of the websites it shares with."""
    parent: dict[str, str] = {}

    def find(domain: str) -> str:
        parent.setdefault(domain, domain)
        while parent[domain] != domain:
            parent[domain] = parent[parent[domain]]
            domain = parent[domain]
        return domain

    try:
        entries = json.loads(_DATA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for entry in entries:
        domains = list(entry.get("shared") or []) + list(entry.get("from") or []) + list(entry.get("to") or [])
        domains = [registrable_domain(d) for d in domains if d]
        for other in domains[1:]:
            parent[find(other)] = find(domains[0])
    return {domain: find(domain) for domain in parent}


def website_key(domain: str) -> str:
    """One key per website account: domains that share credentials get the same key."""
    base = registrable_domain(domain)
    return _shared_groups().get(base, base)


def _has_run(text: str, length: int = 4) -> bool:
    if re.search(r"(.)\1{%d}" % (length - 1), text):
        return True
    for row in _ROWS:
        for sequence in (row, row[::-1]):
            for start in range(len(sequence) - length + 1):
                if sequence[start:start + length] in text:
                    return True
    return False


def is_weak(password: str, username: str = "") -> bool:
    if not password:
        return False
    lowered = password.lower()
    if len(password) < 8 or lowered in _COMMON:
        return True
    classes = sum(bool(re.search(p, password)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^a-zA-Z0-9]"))
    if classes == 1 and len(password) < 12:
        return True
    if len(set(lowered)) <= 3:
        return True
    name = username.split("@")[0].lower()
    if len(name) >= 4 and name in lowered:
        return True
    return len(password) < 12 and _has_run(lowered)


def assess(items: list[dict]) -> list[dict]:
    """Adds `weak` (bool) and `reusedWith` (sorted other websites) to each login dict, in place,
    and returns the list. Wi-Fi networks are skipped: Apple does not audit them."""
    sites_by_password: dict[str, set[str]] = {}
    for item in items:
        if item.get("wifi") or not item.get("password"):
            continue
        sites_by_password.setdefault(item["password"], set()).add(website_key(str(item.get("domain") or "")))
    for item in items:
        password = str(item.get("password") or "")
        if item.get("wifi") or not password:
            item["weak"], item["reusedWith"] = False, []
            continue
        own = website_key(str(item.get("domain") or ""))
        item["weak"] = is_weak(password, str(item.get("username") or ""))
        item["reusedWith"] = sorted(sites_by_password[password] - {own})
    return items
