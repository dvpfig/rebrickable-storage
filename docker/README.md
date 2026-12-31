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

Pin the version in `.env` (`RBS_VERSION=0.11.0`) so an update happens when
you choose, not whenever a release is published. Unset means `:latest`.

```bash
cd docker
docker compose up -d                          # start
docker compose pull && docker compose up -d   # update to RBS_VERSION / newest release
docker compose logs -f                        # logs
```

Before updating: take a backup (section 5), then set `RBS_VERSION` to the
new version. To roll back, set it back to the previous version and run
`docker compose pull && docker compose up -d` again; restore the backup
only if the new version changed data in a way the old one cannot read.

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

## 5. Backup and restore

Back up `user_data/` and `resources/` (section 1). **The backup contains
secrets**: password hashes, per-user Rebrickable API keys and possibly the
cookie key, so encrypt it or store it somewhere only you can read.

Stop the app first so files are consistent, then archive:

```bash
cd docker
docker compose down
tar -czf ~/rebrickable-storage-backup-$(date +%F).tar.gz \
  -C /srv/appdata/rebrickable-storage user_data resources
docker compose up -d
```

Restore (this replaces current data):

```bash
cd docker
docker compose down
rm -rf /srv/appdata/rebrickable-storage/user_data \
       /srv/appdata/rebrickable-storage/resources
tar -xzf ~/rebrickable-storage-backup-YYYY-MM-DD.tar.gz \
  -C /srv/appdata/rebrickable-storage
docker compose up -d
```

Test a restore once (e.g. into a scratch folder) before you rely on it.
`cache/` needs no backup; it is rebuilt on demand. Also keep your `.env`
somewhere safe - without `COOKIE_SECRET_KEY` everyone is logged out, and
without `APP_DATA_LOCATION` compose now refuses to start instead of
mounting folders at the host root.

## 6. Upgrading from 0.10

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

## 7. Publishing a release (maintainers)

1. Bump `APP_VERSION` in `core/version.py`, move the `CHANGELOG.md`
   Unreleased entries under the new version, and merge to `main`.
2. Publish a GitHub release with tag `vX.Y.Z` matching `APP_VERSION`
   exactly. The workflow refuses to build if they differ, runs lint +
   tests before pushing, tags `:latest` only for full releases (never
   prereleases), and builds `linux/amd64` + `linux/arm64`.
3. On the server: back up (section 5), set `RBS_VERSION=X.Y.Z` in `.env`,
   then `docker compose pull && docker compose up -d`.
