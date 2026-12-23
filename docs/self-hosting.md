# Running your own hub

A hub is a myBurnRate server that you run. It collects the usage of your computers so you can see them together. You need one only if you use AI coding tools on more than one computer. There is no public hub or public Cloud service to join.

A hub belongs to one person. To host several people, see [running a multi-user server](cloud-deployment.md).

What a computer sends to a hub is listed in [Privacy](privacy.md#sync).

## Keep it private

Never put a hub on the public internet. It holds your project names, usage, costs and plans. Put it on a private network. This guide uses [Tailscale](https://tailscale.com/), which connects your own computers.

Create the owner account right after the hub starts. The first account needs the setup token, the recovery token or a command on the hub itself. After that, nobody else can register.

You need a computer that is always on. Choose one way to install:

- [Docker](#docker-tailnet-only-recommended), if you already use Docker.
- [Without Docker](#without-docker-caddy-on-the-tailnet), on Linux with Python 3.12.

## Docker (tailnet-only, recommended)

You need Docker with Compose and Tailscale on the hub computer. [Turn on HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates) in Tailscale.

```sh
git clone https://github.com/ExtraHighEffort-Labs/myBurnRate.git
cd myBurnRate/deploy/hub
export BURNRATE_TAILNET_IP=100.x.y.z
export BURNRATE_DOMAIN=burnrate.<tailnet>.ts.net
export BURNRATE_ACCESS_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker compose up -d
```

`BURNRATE_TAILNET_IP` is the hub computer's Tailscale address. `BURNRATE_DOMAIN` is its full Tailscale name. Save the access token in a password manager. Do not put it in a web address or a shared file. The variables must also be set for later `docker compose` commands. You can keep them in a file named `.env` in this folder that only you can read.

[`compose.yaml`](../deploy/hub/compose.yaml) starts three things:

- **`publish-check`** stops the start if `BURNRATE_TAILNET_IP` is empty, a hostname, a public address or `0.0.0.0`.
- **`hub`** runs `ghcr.io/extrahigheffort-labs/myburnrate-hub`, which this repository builds for x86-64 and ARM. It keeps its database in the `hub-data` volume.
- **`caddy`** adds HTTPS and listens only on the Tailscale address, port 443.

**The certificate needs one more step.** Caddy gets the certificate for a `.ts.net` name [from Tailscale on the same computer](https://caddyserver.com/docs/automatic-https). The Caddy container cannot reach Tailscale unless you share its socket. Create `compose.override.yaml` next to `compose.yaml`:

```yaml
services:
  caddy:
    volumes:
      - /var/run/tailscale/tailscaled.sock:/var/run/tailscale/tailscaled.sock
```

Then run `docker compose up -d` again. This also lets the Caddy container control Tailscale on that computer. If you do not want that, install [without Docker](#without-docker-caddy-on-the-tailnet) and use [Tailscale Serve](#with-tailscale-serve-instead-of-caddy).

### First-run setup right after deploy

1. **Create the owner account now.** On the hub:

   ```sh
   docker compose exec hub burnrate hub create-owner owner@example.com
   ```

   Without Docker, run `BURNRATE_CENTRAL_SERVER=1 .venv/bin/burnrate hub create-owner owner@example.com` in `/opt/burnrate`, as the user that runs the hub. Or set a random `BURNRATE_SETUP_TOKEN` before you start the hub and enter it in the app's **Create account** form. Remove the setup token afterwards.
2. **Connect other computers.** On each one, open myBurnRate and go to **Settings → Computers**. Enter the hub's address, your email and your password.
3. **Check it.** Your computers appear in the list with the time of their last sync.

A sign-in lasts 30 days and renews while you use the app, up to 90 days after you typed your password. The tokens that send usage last 90 days and renew by themselves.

Forgot the password? Run `burnrate hub reset-password owner@example.com` on the hub the same way. It signs out every session.

### Update the hub

**Update the hub before your other computers.** A newer computer can send model names that an older hub has no price for. That usage shows `—` until you update the hub. No usage is lost.

Back up first. Then:

```sh
git pull
docker compose pull
docker compose up -d
```

`compose.yaml` names the hub image of the latest release by its digest. If you set `BURNRATE_HUB_IMAGE` yourself, change it too. This prints the digest of a version:

```sh
docker buildx imagetools inspect ghcr.io/extrahigheffort-labs/myburnrate-hub:<version>
```

Images up to 0.6.42 are at `ghcr.io/extrahigheffort/myburnrate-hub`.

For logs, run `docker compose logs -f hub`.

### Back up the running hub

Run this in `deploy/hub`. It copies the database while the hub is running, checks the copy and prints where it is.

```sh
(
  set -eu
  backup_dir=$(mktemp -d ./burnrate-backup.XXXXXXXX)
  snapshot=$(docker compose exec -T hub python - <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from spend_app.config import load_settings, load_user_env
from spend_app.db import backup_database

load_user_env()
source = load_settings().database_path
with NamedTemporaryFile(prefix="burnrate-backup-", suffix=".db", delete=False) as temp:
    snapshot = Path(temp.name)
try:
    backup_database(source, snapshot)
    with closing(sqlite3.connect(snapshot.as_uri() + "?immutable=1", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("SQLite snapshot failed quick_check")
except BaseException:
    snapshot.unlink(missing_ok=True)
    raise
print(snapshot.as_posix(), end="")
PY
  )
  trap 'docker compose exec -T hub rm -f -- "$snapshot"' EXIT
  docker compose cp "hub:$snapshot" "$backup_dir/spend.db.partial"
  mv "$backup_dir/spend.db.partial" "$backup_dir/spend.db"
  printf 'Backup saved to %s/spend.db\n' "$backup_dir"
)
```

Keep the backup somewhere private. If the copy fails, a `spend.db.partial` file may stay behind. Do not use it.

To test a backup, copy `spend.db` to another folder and open the copy with `sqlite3 -readonly ./restore-test/spend.db`. Run `PRAGMA integrity_check;`, then look for rows you know:

```sql
SELECT raw_id, occurred_at, input_tokens, output_tokens, cost_usd
FROM usage_events
ORDER BY occurred_at DESC
LIMIT 10;
```

**After you restore a backup,** the hub is missing what your computers sent since then. They notice at their next sync and send it again. If the backup is more than 20,000 usage changes old, a computer sends its whole history again. That takes longer, and usage you deleted on that computer since the backup can stay on the hub. A computer on version 0.6.20 or earlier does not catch up by itself. Sign out there and sign in again.

## Without Docker (Caddy on the tailnet)

On a Linux computer with Python 3.12, Git and Tailscale:

```sh
git clone https://github.com/ExtraHighEffort-Labs/myBurnRate.git /opt/burnrate
cd /opt/burnrate
python3.12 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-build.txt
.venv/bin/pip install --no-deps .
BURNRATE_CENTRAL_SERVER=1 \
BURNRATE_ACCESS_TOKEN='<long-random-value>' \
BURNRATE_ALLOWED_HOSTS='<hub-machine>.<tailnet>.ts.net' \
BURNRATE_ALLOWED_ORIGINS='https://<hub-machine>.<tailnet>.ts.net' \
BURNRATE_TRUSTED_PROXIES='127.0.0.1,::1' \
.venv/bin/python -m spend_app serve --host 127.0.0.1 --port 17331
```

1. Check that it starts, then run the same command as a systemd service with `Restart=always`. Name it `burnrate-hub`, which the update command expects. Set `BURNRATE_SUMMARY_PREWARM=0` too, so background work does not slow down your computers' requests.
2. Put HTTPS in front of `127.0.0.1:17331`, with Caddy on the Tailscale address or with [Tailscale Serve](#with-tailscale-serve-instead-of-caddy). If you use another port than 443, add it to `BURNRATE_ALLOWED_ORIGINS`.
3. [Create the owner account](#first-run-setup-right-after-deploy) at once.

### With Tailscale Serve instead of Caddy

Tailscale Serve adds HTTPS by itself. Use it with the install without Docker. In the Docker setup the hub listens only inside its container, so Serve cannot reach it.

```sh
tailscale serve --bg --https=443 http://127.0.0.1:17331
```

Your other computers reach the hub at `https://<hub-machine>.<tailnet>.ts.net`. Put that name in `BURNRATE_ALLOWED_HOSTS`. `tailscale serve reset` turns it off.

Everyone on your tailnet can reach the address, so the owner account and access token still matter.

**Do not use Tailscale Funnel.** [Funnel](https://tailscale.com/docs/features/tailscale-funnel) puts the hub on the public internet. myBurnRate does not support that. It never sets up Tailscale for you.

### Update a hub without Docker

[Back up](#back-up-a-hub-without-docker) first, and update the hub [before your other computers](#update-the-hub). On the hub:

```sh
cd /opt/burnrate
git fetch --no-tags origin refs/tags/v<version>:refs/tags/v<version>
git checkout --detach v<version>
sh scripts/install-hub-runtime.sh
.venv/bin/python -I -B scripts/verify-runtime.py
sudo systemctl restart burnrate-hub
curl --fail http://127.0.0.1:17331/healthz
```

The last command should print `{"status":"ok"}`.

You can do the same from your own computer over SSH:

```sh
burnrate hub update --ssh hub.example.com --tag v<version>
```

This command also checks the maintainer's signature on the version tag, and it refuses to run if the checkout has local changes. It needs the signing key in `/etc/burnrate/release-allowed-signers` on the hub, in Git's [allowed signers format](https://git-scm.com/docs/git-config#Documentation/git-config.txt-gpgsshallowedSignersFile). The key is not in this repository. Without it, use the commands above.

| Option | Variable | Default |
| --- | --- | --- |
| `--ssh` | `BURNRATE_HUB_SSH` | None. The SSH host or alias of the hub |
| `--path` | `BURNRATE_HUB_PATH` | `/opt/burnrate` |
| `--service` | `BURNRATE_HUB_SERVICE` | `burnrate-hub` |
| `--preflight` | `BURNRATE_HUB_PREFLIGHT` | None. See below |
| `--require-host-preflight` | | Off. Stop if no check is set |
| `--dry-run` | | Off. Print the steps only |

**Your own check before the restart.** Set `--preflight` to the full path of a program on the hub, for example `/usr/local/sbin/hub-check`. The update runs `sudo <path> burnrate` after it installs the new version and before it restarts the service. If the program is missing or fails, the service is not restarted.

Maintainers who use `scripts/deploy-prod.ps1 -DeployHub` pass the hub's SSH name with `-HubHost`. For a hub without Docker the script requires `BURNRATE_HUB_PREFLIGHT`.

### Back up a hub without Docker

Stop the service, copy the whole data folder and your service settings, and start it again. The data folder is `~/.local/share/BURNRATE` of the user that runs the hub, unless you set `BURNRATE_DATA_ROOT`. Do not copy only `spend.db` while the hub runs. The latest changes can be in the `-wal` file next to it.

## Protection built into the hub

- **Address check.** With `BURNRATE_CENTRAL_SERVER=1`, the hub does not start on a public address or on `0.0.0.0`. It accepts your own computer, private networks and Tailscale addresses. `BURNRATE_HUB_ALLOW_PUBLIC=1` turns this off. Use it only if a firewall protects the hub.
- **Caller address.** Limits on wrong passwords use the address that the proxy passes on. The hub trusts that information only from the addresses in `BURNRATE_TRUSTED_PROXIES`, which are `127.0.0.1,::1` by default. It refuses wildcards.
- **Recovery token.** `BURNRATE_ACCESS_TOKEN` can create the first owner, open a recovery session (`POST /api/auth/bootstrap`) and replace itself (`POST /api/auth/rotate`). `BURNRATE_ALLOW_ADMIN_BEARER=1` lets old scripts use it for everything. After you replace it, the old value in the environment no longer works. Changing the environment variable does not undo that.
- **Record of owner actions.** The latest 500 are at `GET /api/auth/audit` for a signed-in owner. The hub never deletes them.

Private builds can include a hub address, so do not treat the address as a secret.

## Auth model upgrade and rollback

Read this before you update a hub that is several versions old, or before you go back to an older version.

**Before you update,** back up the database and settings together, and note the version you are on.

**The first start** upgrades the sign-in tables in one step. Passwords keep working. Older computer tokens work for 180 days from the day they were made, and the app replaces them. If one has expired, sign in again on that computer.

**After the update,** check that:

- a request without sign-in gets `401`
- each computer still syncs
- the owner sees every computer.

**To go back,** stop the hub, keep a copy of its database, restore the full backup from before the update, and start the old version. There is no way to convert the new database back. Keep in mind:

- Sign-ins and token changes made after the backup are lost.
- Old tokens in the backup may work again. Replace the recovery token and reconnect your computers before the hub is reachable.
- The old version does not have the newer sign-in limits. Moving forward to a fixed version is better if there is one.
