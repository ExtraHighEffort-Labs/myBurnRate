# Running a multi-user server

Cloud mode (`BURNRATE_CLOUD_SERVER=1`) is a myBurnRate server for several people. Each person has an account and their own database.

There is no public myBurnRate Cloud service today. This page is for people who want to run one themselves. For your own computers only, [a hub](self-hosting.md) is simpler and does not need to be on the internet.

You are responsible for the data of everyone who signs up. What their computers send is listed in [Privacy](privacy.md#sync).

## How it works

- **Sign-in data** is in `/data/cloud/auth.db`: accounts, hashed email codes, pairing codes, sessions, computer tokens and a log of account actions.
- **Usage** is in one database per person, `/data/cloud/users/<user_id>/spend.db`. It is created only after the person confirms their email address.
- **There is no website.** People use the desktop app, which connects over HTTPS.
- **Email** goes out through [Resend](https://resend.com). It sends 6-digit codes for sign-up, password reset and email change, and security notices.
- **Limits** are 5 computers and 250 MiB of database per person.

## 1. Prerequisites

1. A Linux server with Docker Engine and Docker Compose v2.
2. A domain name that points to the server, for example `cloud.example.com`.
3. A Resend account with your sending domain verified, and an API key that can only send.

## 2. Configure & Launch

```sh
git clone https://github.com/ExtraHighEffort-Labs/myBurnRate.git
cd myBurnRate/deploy/cloud
cp .env.example .env
chmod 600 .env
```

Edit `.env` and replace every example value:

| Variable | Example |
| --- | --- |
| `BURNRATE_CLOUD_DOMAIN` | `cloud.example.com` |
| `BURNRATE_RESEND_API_KEY` | Your Resend key |
| `BURNRATE_EMAIL_FROM` | `myBurnRate <no-reply@example.com>` |

Set the sender address yourself. The default belongs to this project, and Resend will refuse it for your account.

Start the server and check it:

```sh
docker compose up -d --build
curl -sS https://cloud.example.com/api/hub/info
```

The answer should contain `"service":"burnrate"` and `"mode":"cloud"`.

If another web server already uses ports 80 and 443, set `BURNRATE_CLOUD_HTTP_BIND=127.0.0.1:8080` and `BURNRATE_CLOUD_HTTPS_BIND=127.0.0.1:8443`, and forward to them.

### Connect a computer

On each computer, add this to the `.env` file in the [data folder](privacy.md#what-it-saves) and restart the app:

```sh
BURNRATE_CLOUD_URL=https://cloud.example.com
```

Then create an account or sign in under **Settings → Computers**. More computers can join with an 8-character code instead of the password. A computer added with a code cannot change the password or email, delete the account, or remove another computer.

An account on this server is separate from an account on a hub.

### Keep trusted computers signed in

A session normally lasts 30 days and renews up to 90 days after the password sign-in. For computers you trust, set `BURNRATE_TRUSTED_MACHINE_IDS` in `.env` to their IDs, separated by commas, and restart the server. A listed computer stays signed in until nobody has used the app on it for 90 days. This works only for sessions started with a password. Sending usage does not count as using the app. To end access at once, remove the computer or end its session.

## 3. Continuous Backups & Per-User Snapshots

Use both. The first copies sign-in data all the time. The second copies everything once a day.

- **Sign-in data.** Fill in the `LITESTREAM_*` values in `.env` for an S3 or Cloudflare R2 bucket, then run:

  ```sh
  docker compose --profile backups up -d
  ```

- **All databases.** Run this every day, for example with cron. It copies `auth.db` and each person's database while the server runs, and checks each copy:

  ```sh
  docker compose exec -T cloud-hub python -m spend_app.cloud.backup \
    --cloud-root /data/cloud --out /data/cloud/backups
  ```

The daily copies are on the same disk as the originals. Copy them to another computer. Nothing deletes old copies for you.

When a person deletes their account, their data goes away at once on the server but stays in these backups. Decide how long you keep them and tell your users.

## 4. Moving to a Dedicated VPS Later

Everything is in the `cloud_data` volume.

1. Stop the old server with `docker compose stop`.
2. Copy the volume to the new server. `docker volume ls` shows its full name, and `docker volume inspect <name>` shows its folder on disk. Keep owners and permissions, for example with `rsync -aHAX`.
3. Copy `.env`, start the new server with `docker compose up -d --build`, and point the domain to it.

Computers keep working. They need no change if the domain stays the same.

## Moving a hub's history here

`stage_history.py` prepares the history of a one-person hub for an account on this server. On the hub, run:

```sh
python deploy/cloud/stage_history.py <hub-database> <new-private-folder>
```

It reads the hub's database without changing it. It writes a new database and a list that matches old computers to new ones. The result holds no account and no working sign-in.

There is no command for the last step. You have to match the result to the person's verified account and computers by hand. Before you do:

- Check that the database fits the person's limit, with room for new usage.
- Never replace the database of an account that already has usage.
- Keep the hub running until every computer has caught up and the totals match.
- Keep both files private.
