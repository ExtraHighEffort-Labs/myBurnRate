# Security policy

myBurnRate reads files that your AI coding tools keep, stores usage records on your computer and runs a small service on `127.0.0.1`. If any of that can leak or be misused, we want to know.

## Supported versions

| Version | Supported |
| --- | --- |
| `0.6.x` | Yes. Fixes ship in the next `0.6.x` release. |
| `0.5.x` and earlier | No. Please update. |

Preview builds and unreleased branches get help when there is time. There are no private fix builds. Every release is built in public from a version tag. To see your version, open **Settings → General** or run `burnrate --version`.

## Reporting a vulnerability

Use GitHub's private form: <https://github.com/ExtraHighEffort-Labs/myBurnRate/security/advisories/new>. Only the maintainer can see it. There is no security email address.

Tell us:

- what the problem is and who it affects
- the version or file you tested
- steps that work without real sign-ins or other people's data
- what an attacker gains, for example reading a key, seeing another computer's data or running code
- whether a real secret may be exposed. Say what kind. Do not paste it.

Do not put details of the problem, keys, session files, `.env` contents, databases or real prompts in a public issue, pull request or discussion. If the problem is already public, tell us that too.

## What to expect

One person maintains this project in their own time. These are targets, not guarantees.

| Step | Target |
| --- | --- |
| We confirm we got your report | 3 business days |
| First assessment | 10 business days |
| Fix or workaround for a confirmed serious problem | Next release, normally within 30 days |
| Public disclosure | When we both agree, normally within 90 days |

Replies come from the maintainer, not a support team. We publish a GitHub security advisory for confirmed problems and credit you unless you prefer not to be named. There is no bug bounty.

Good-faith research is welcome. We will not take legal action if you:

- test only your own copy, server or data
- avoid other people's data and do not disrupt a service
- stop once you have shown the problem
- give us reasonable time to fix it before you publish.

This does not cover testing AI providers, GitHub or anyone else's computer.

## Scope

In scope:

- the local service and its API: access checks, request forgery, DNS rebinding, file paths, injection
- the app window: the bridge between the page and Windows, local files, saved settings
- sync servers: sign-in, computer tokens, separation between computers and between accounts, upgrades
- stored keys, and secrets that reach logs, API answers, `burnrate doctor` or copied diagnostics
- the installer and updater: addresses, redirects, size, hash and signature checks
- prompts, replies, code or tool calls being saved or sent
- a vulnerable dependency inside a released file.

Out of scope:

- provider outages, billing, rate limits and account bans
- a provider changing its file format. That is a normal bug, unless it leaks data
- servers you exposed to the internet yourself
- attacks that need someone else's credentials, physical access, a compromised account or malware already running as you
- local denial of service, social engineering and third-party systems
- scanner output, missing headers or old version numbers without a shown effect.

## Properties we rely on

A change that breaks one of these is a security bug.

### On your computer

- **Local only.** The service listens on `127.0.0.1:17331`. API requests need the key of this installation. Two addresses answer without it: `/healthz` says that the service is running, and `/api/hub/info` gives the protocol version.
- **Read-only access to other tools.** Their databases are opened with `mode=ro` and `PRAGMA query_only=ON`, and their files are opened for reading.
- **Claude's sign-in stays unread.** The app reads account IDs, plan and saved usage from `.claude.json`. It does not open Claude's credentials file.
- **No conversations are kept.** The app reads usage out of session files without saving prompts, replies, reasoning, diffs, attachments, code or tool calls. A running session is saved with a fixed tool label or a name the person typed. Names a tool made from a prompt are dropped. Set `BURNRATE_HIDE_LOCAL_TITLES=1` to save only the fixed label. Synced sessions always carry the fixed label.
- **Keys stay out of the database and API answers.** Keys added in the app go to Windows Credential Manager, macOS Keychain or Secret Service. Keys in `.env` are plain text in that file. Known key formats are removed from saved error messages.
- **Private data folder.** On Windows only the user, the system and administrators have access. On macOS and Linux the folder is `0700`.
- **Another tool's sign-in needs a yes.** On a new installation, none of these five checks reads a sign-in, starts a command or sends a request before the person turns it on. Installations from 0.6.42 or earlier keep the checks that were on. An unanswered question is never treated as a yes.
- **Known addresses only.** Requests that carry a key use HTTPS, a fixed list of addresses, timeouts and no proxy settings. They do not follow redirects. Plan checks for Z.AI, OpenCode Go and Muse reuse a sign-in that tool saved. The `agy` and `traycer` commands use their own. The [privacy page](docs/privacy.md#what-leaves-your-computer) lists every address.

### Updates and starting the app

- **Updates are checked before they run.** The app checks the address, size, SHA-256, signature and version. If the running app has a Windows publisher signature, the new installer must have the same publisher. A file that fails is deleted.
- **Starting the window from the service.** `/api/hud/native` starts only the installed `BURNRATE.exe`, after checking its publisher signature against `BURNRATE_NATIVE_BUILD_THUMBPRINTS` and `BURNRATE_NATIVE_THUMBPRINTS`. With no thumbprints set, unsigned and untrusted development builds can start unless `BURNRATE_REQUIRE_SIGNED_NATIVE=1`. Files signed by someone else, changed files and files with an unknown result are always refused.
- **Releases come from tags.** The release workflow builds the Windows and Python files from the version tag. The hub image is built from the release branch, then the same image is published from the signed tag by its digest. If you run a server from source, check the tag and the exact commit. If you run the image, check the digest and its attestation.

### On a sync server

- **Sign-in is required.** A server (`BURNRATE_CENTRAL_SERVER=1`) checks every protected route. The first owner is created with `BURNRATE_SETUP_TOKEN`, the recovery token or `burnrate hub create-owner` on the server. The server must sit behind an HTTP proxy that passes on the caller's address. With a plain TCP forward, every caller looks local.
- **Computers see only themselves.** A computer's token can send its own usage and read its own records. It cannot read totals, plans, accounts or settings. It lasts 90 days and is stored as a SHA-256 hash. Renewing it once cancels the old one. An expired, revoked or unknown token gets `401`, and a request beyond its rights gets `403`. Revoking a computer also ends the owner sessions tied to it.
- **Owner sessions end.** A session lasts 30 days and can be renewed up to 90 days after the password sign-in. Sessions are stored as hashes and tied to a device. Repeated wrong passwords slow down that account and address together.
- **The recovery token is limited.** `BURNRATE_ACCESS_TOKEN` works only for `/api/auth/bootstrap`, `/api/auth/rotate` and creating the first owner. `BURNRATE_ALLOW_ADMIN_BEARER=1` lifts that limit for old automation. Rotating it stores a new hash and shows the new value once. The old value in the environment stops working. Rotate it on the server, not through a connected computer.
- **Owner actions are recorded.** `admin_audit` stores who did what, when and from which address. The database refuses changes and deletes. It holds no tokens, passwords or conversations. It is a local record, not tamper-proof. Archive it on a server you keep for years.
- **A connected computer falls back to its own data.** After sign-out, expiry or rejection it shows only what it recorded itself. A rejection also clears data cached from the server. A stolen computer token can renew itself until you revoke it, so revoke the computer after a theft.
- **Multi-user servers separate people.** With `BURNRATE_CLOUD_SERVER=1`, sign-in data is in `auth.db` and each account has its own `users/<user_id>/spend.db`. The account's database is created only after the emailed 6-digit code is confirmed. A computer added with an 8-character code cannot change the password or email, delete the account, revoke another computer or delete its data. It can disconnect itself.

### In this repository

- **Pull requests are checked.** Before a pull request can merge, CI runs the tests on Windows, macOS and Linux, checks Python and npm dependencies for known problems, and scans for secrets. Draft pull requests are not checked.

## If a secret is exposed

1. Replace it at the provider right away. Treat any key that was pasted into an issue, log or commit as stolen.
2. Do not open a public issue to ask whether it matters.
3. Report it privately. Say what kind of secret it is, the version and where it appeared. Leave out the value.
4. If it is in this repository's history, the maintainer handles the cleanup and publishes an advisory.
