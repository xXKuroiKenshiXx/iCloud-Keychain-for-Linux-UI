# Vendored data

`apple-shared-credentials.json` is `quirks/shared-credentials.json` from
[apple/password-manager-resources](https://github.com/apple/password-manager-resources)
at commit `82b90762ce91`, used unchanged under its MIT licence:

> Copyright 2020 - 2026 Apple Inc. MIT License; the full text is in
> `LICENSE-apple-password-manager-resources` next to this file.

`icp.vault.security` uses it so websites that share one account (or a renamed domain) do not
count as password reuse. Refresh it by downloading the file again from that path.
