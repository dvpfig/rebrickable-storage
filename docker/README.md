# Self-hosting Rebrickable Storage with Docker

The image `dvpfig/rebrickable-storage` is built by GitHub Actions for every published
release: `:latest` always points to the newest release, `:<version>` (e.g. `:0.11.0`)
pins one.

## 1. Data folders

```bash
mkdir -p /srv/appdata/rebrickable-storage/{user_data,cache,resources}
```

| Folder | Content | Backup? |
|--------|---------|---------|
| `user_data/` | accounts (`auth_config.yaml`), audit log, per-user parts lists, sets, progress, API keys, custom images | **yes** |
| `resources/` | BrickArchitect mapping file, custom mapping rules, colours | yes (small) |
| `cache/` | images, labels, set inventories – rebuilt on demand | optional |

## 2. `.env` next to `docker-compose.yml`

```env
APP_DATA_LOCATION=/srv/appdata
# python -c "import secrets; print(secrets.token_urlsafe(32))"
COOKIE_SECRET_KEY=<paste output of the command above>
# users allowed to change shared resources (comma separated)
ADMIN_USERS=you@example.com
# optional
#CREATE_DEMO_USER=true    # only for a public demo instance
#ALLOW_REGISTRATION=false # close registration once your users exist
#SESSION_TIMEOUT_MINUTES=90
#MAX_FILE_SIZE_MB=1.0
#MAX_LOGIN_ATTEMPTS=5
#LOGIN_LOCKOUT_MINUTES=15
```

`COOKIE_SECRET_KEY` is required (the container runs with `APP_ENV=production`). Keep it
stable – changing it logs every user out.

## 3. Start / update

```bash
cd docker
docker compose up -d                          # start
docker compose pull && docker compose up -d   # update to the newest release
docker compose logs -f                        # logs
```

The app listens on port 8501 (`http://<host>:8501`). To use another port, change
`ports:` to e.g. `"8080:8501"`. For internet access put it behind a reverse proxy with
HTTPS and websocket support (Streamlit uses `/_stcore/stream`).

The container has a health check on `/_stcore/health`.

## 4. First start

* No demo account is created unless `CREATE_DEMO_USER=true`. (Installations
  from before this change may still have a `demo` user in
  `user_data/auth_config.yaml` - remove it there if you do not want it.)
* Register your own account and add it to `ADMIN_USERS`.
* As admin, open **My Account → BrickArchitect Sync** and run Step 1 and Step 2 once to
  create the mapping file (or copy an existing `base_part_mapping_*.xlsx` to `resources/`).

## 5. Upgrading from 0.10

* New optional settings: `ADMIN_USERS`, `CREATE_DEMO_USER`, `MAX_LOGIN_ATTEMPTS`,
  `LOGIN_LOCKOUT_MINUTES`. **Set `ADMIN_USERS`**, otherwise every user except `demo` can
  change the shared resources.
* The new `docker-compose.yml` runs with `APP_ENV=production` and **requires
  `COOKIE_SECRET_KEY` in `.env`** – `docker compose up` refuses to start without it.
  (With the old compose file the app still starts: it generates a random cookie key and
  stores it in `auth_config.yaml`.)
* Installations that used the old built-in default cookie key get a new random key, so
  every user has to log in once more after the update.
* No data migration is needed; existing users, lists, sets and progress files keep working.

## 6. Publishing a release (maintainers)

1. Bump `APP_VERSION` in `core/version.py` and add a `CHANGELOG.md` entry.
2. Push, then publish a GitHub release with tag `vX.Y.Z`.
3. The workflow builds and pushes `dvpfig/rebrickable-storage:latest` and `:X.Y.Z`.
4. On the server: `docker compose pull && docker compose up -d`.
