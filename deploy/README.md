# Production hosting

One Linux server with Docker runs everything. Caddy is the only service on the
internet: it gets HTTPS certificates automatically and forwards three addresses.

| Address | Service |
|---|---|
| `app.<domain>` | Web app (it reaches the API through `/api`) |
| `api.<domain>` | Public API for partners and the CLI |
| `mcp.<domain>/mcp` | Online MCP for remote agents |

To use another address for the web app, set `OPENCLAY_APP_HOST` in `deploy/.env`.

On `app.<domain>`, Caddy sends `/authorize`, `/token`, `/register`, `/revoke`
and `/.well-known/oauth-authorization-server` to the API. Those addresses are the
OAuth server that agent platforms use to connect to the MCP.

The API, MCP server, web app and database are only reachable inside Docker's
private network. Sign-in is on (`OPENCLAY_AUTH=on`).

## Set up a server

1. Create a server with at least 2 CPUs, 4 GB of memory and 40 GB of disk. Use Ubuntu 24.04 with Docker installed. Open ports 22, 80 and 443 only.
2. Point three DNS A records at the server: `app`, `api` and `mcp` under your domain.
3. On the server, clone the repository. Then copy `deploy/.env.example` to `deploy/.env`, fill it in and run `chmod 600 deploy/.env`. Generate the database password with `openssl rand -base64 32`.
4. Start the stack:
   ```sh
   docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env up -d --build
   ```
5. Create the first owner. Run this once, and keep the printed session token secret:
   ```sh
   docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env exec api python -m shared.auth owner@example.com
   ```

## Encryption key

Provider keys are encrypted with a master key, kept in the `keys` volume at
`/var/lib/openclay/master.key`. **Without it, a restored database cannot use its
provider keys.** Copy it once, to somewhere safe and separate from the database backups:
```sh
docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env exec api cat /var/lib/openclay/master.key
```

## Backups

The `backup` service writes a compressed `pg_dump` when it starts and every 24
hours after that. It keeps them in the `backups` volume for `BACKUP_KEEP_DAYS`
days. Old backups are deleted only after a new one succeeds. To take one now:
```sh
docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env exec backup sh /backup.sh once
```
Copy the backups off the server regularly, for example to object storage. To
restore, run the following. It checks the dump, stops the API, worker and MCP
server, replaces the database, and starts them again. If anything goes wrong, the
current data stays as it was:
```sh
sh deploy/restore.sh openclay-20261220T030000Z.dump
```

## Monitoring

Every service restarts automatically. Point an uptime checker at
`https://api.<domain>/health` (it returns `{"status":"ok"}`) and at
`https://app.<domain>/`, and alert on failure. To read logs:
```sh
docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env logs -f --tail 100
```

## Update

The server can update itself. Every two minutes it looks for a newer commit on
`main` whose tests have passed. It builds that commit, takes a backup and then
restarts the services, which takes the site down for a few seconds. If a step
fails, it goes back to the version that was running and does not try that commit
again. The server only reads from GitHub, so GitHub holds no key to it.

To turn this on, keep the repository in `/opt/openprospect`, owned by root, and run:
```sh
sudo cp deploy/openprospect-update.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now openprospect-update.timer
```
To see what it did, to pause it, and to see which version is live:
```sh
journalctl -u openprospect-update -n 50
sudo systemctl disable --now openprospect-update.timer
sudo git -C /opt/openprospect log -1 --oneline
```
Without the timer, run `sudo sh deploy/update.sh` to update once. Migrations run
when the API starts. If a failed update had already changed the database, that
change is undone. What people saved in its new places in those minutes is then only
in the backup taken just before undoing it, which the log names.
