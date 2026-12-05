# How Daybook protects your diary

Short version: your password is real cryptographic protection. Touch ID, in
the default build, is convenience. The difference is explained below rather
than glossed over, because a diary is exactly the kind of thing where
believing you have more protection than you do is worse than having less.

## What encryption actually covers

The whole database is a single AES-256-GCM blob at
`~/.daybook/daybook.dbx`. While the diary is unlocked it lives in an
in-memory SQLite database; on every commit it is re-encrypted and written
back with an atomic replace. No decrypted copy is ever written to disk, not
even a temporary one during a flush.

That means these give up nothing:

- a stolen or lost laptop, powered off
- a Time Machine backup, or the file in Dropbox / iCloud / a git repo
- another user account on the same Mac
- anyone reading the raw disk

## Keys

One random 32-byte master key encrypts the database. It is never stored in
the clear. `vault.json` holds it wrapped once per unlock method:

| Route | Derivation | Notes |
| --- | --- | --- |
| Password | scrypt, n=2^17, r=8 | ~128 MB and a few hundred ms per attempt |
| Recovery key | scrypt, same cost | 30 chars over a 32-symbol alphabet, 150 bits |
| Touch ID | none, key held by the Keychain | see the tiers below |

Each wrapper is AES-256-GCM with the wrapper's own random salt and nonce, and
the wrapper's kind is authenticated, so a recovery wrapper cannot be
relabelled as a password wrapper by editing the JSON.

Changing your password rewraps the master key. It does not re-encrypt the
database, so it is instant and cannot corrupt anything. It also does not
invalidate your recovery key; reset that separately if you need to.

`vault.json` and `daybook.dbx` are both written `0600`.

## The two Touch ID tiers

**enforced.** The master key goes into the data-protection keychain behind
`kSecAccessControlBiometryCurrentSet`. securityd releases it only after the
biometric check passes. Nothing in the app can talk it out of that. This
requires the `keychain-access-groups` entitlement, which requires a paid
Apple Developer ID and a provisioning profile.

**convenience** (what you get from `scripts/build_app.sh` by default). The
fingerprint is checked for real by `LAContext.evaluatePolicy`, but the key
itself sits in the legacy login keychain with no enforced gate. Code running
as you on an unlocked Mac can read it directly and never see a prompt.

The app tells you which tier you have, on the Touch ID screen and from
`day touchid`. It does not pretend.

### Why not just put an access control on the legacy keychain?

Because it does nothing. The legacy keychain accepts
`kSecAttrAccessControl` with biometry flags, returns success, and then hands
the data back to a query that explicitly forbids authentication:

```
SecItemAdd    (biometry ACL, legacy keychain)              -> 0    (accepted)
SecItemCopyMatching (kSecUseAuthenticationUIFail)          -> 0    (32 bytes returned)
```

Measured on macOS 26.5. An earlier draft of this app relied on exactly that
and would have shipped a fingerprint prompt guarding nothing. The check lives
on as a regression test:

```bash
DAYBOOK_KEYCHAIN_TESTS=1 uv run pytest tests/test_keychain.py
```

If a future macOS starts enforcing it, that test fails loudly and the
fallback can be deleted.

## Getting the enforced tier

With an Apple Developer ID:

1. Put `keychain-access-groups` back in `packaging/entitlements.plist`, with
   your team prefix:
   `$(AppIdentifierPrefix)com.bharanishraj.daybook`
2. Build with your identity:
   ```bash
   IDENTITY="Developer ID Application: Your Name (TEAMID)" ./scripts/build_app.sh
   ```
3. Re-enable Touch ID in the app. It will report `enforced`.

Claiming that entitlement under an ad-hoc signature makes launchd refuse to
start the app at all, with `POSIX 163 / Launchd job spawn failed`, which is
why it is not there by default.

## The quick-log window

The global shortcut opens a capture window that writes straight into the
unlocked diary. It does not re-authenticate, by design: a capture shortcut
that asks for a fingerprint every time would not get used. While the diary
is unlocked, anyone at your Mac can press the shortcut and add an entry, and
"Lock Now" in the menu bar closes the diary and re-encrypts it.

The window refuses to do anything while the diary is locked; it cannot
unlock it.

## The local API and the MCP endpoint

`day serve` and the app run an HTTP server on 127.0.0.1. Before 0.2.0 it had
no authentication. Any process on the machine, including other users'
processes, could read an unlocked diary, and a web page could too through
DNS rebinding. Since 0.2.0:

- **Token.** `/api/*` and `/mcp` need the token in the `api-token` file, as
  a bearer header or as the `daybook_token` cookie. The file has mode 0600,
  so other users cannot read it. `DAYBOOK_TOKEN` overrides it.
- **Host check.** The server answers only to loopback `Host` names. A page on
  `evil.example` that resolves to 127.0.0.1 gets 421.
- **Origin check.** A browser request from any other origin gets 403.
- **Cookie.** The web UI gets an `HttpOnly`, `SameSite=Strict` cookie only
  from a link that carries the token, which `day serve` prints.

Processes that run as you can read the token file. That is the same trust
boundary as the diary file itself.

## AI clients (MCP)

- An AI client sends what it reads to its model provider. `day mcp` shows
  only the tenants in `mcp.json` (default: work). Change them with
  `day mcp share`.
- The MCP server never asks for the password and has no tool that takes it.
  To unlock an encrypted diary it uses a running, unlocked `day serve`, the
  key stored by `day keyring`, or Touch ID. Otherwise its tools return an
  error that says what to run.
- `day keyring` stores the master key in the OS credential store. It is the
  convenience tier on every OS: anything that runs as you while you are
  logged in can read it. Leave it off if that is not acceptable, and run
  `day serve` when you want an AI client to reach the diary.
- `daybook_delete_entry` needs `confirm=true`, and every tool declares MCP
  hints, so clients can ask you before a change. Hints are advice to the
  client, not enforcement.

## What is deliberately not protected

- **Memory.** While unlocked, the database is decrypted in RAM. Anything that
  can read the process can read the diary. There is no way around that for an
  app that has to display your entries.
- **The plaintext diary you migrated from.** `day encrypt` copies entries in
  and leaves the old `daybook.db` alone rather than deleting data behind your
  back. Delete it yourself once you have checked the migration.
- **Metadata sizes.** The file size roughly tracks how much you have written.
- **The CLI's unlock.** `day` prompts for your password. It gets Touch ID only
  at the convenience tier, for the same signing reason as above.

## If you lose everything

There is no backdoor. Lose the password, the recovery key, and the Keychain
entry, and the diary is unrecoverable. That is the property you asked for
when you chose encryption; it is not a bug to be worked around later.

Keep the recovery key in your password manager.
