# Rebrickable Storage – LEGO Parts Finder

A self-hosted web app for LEGO builders: keep your loose parts organised by storage
location, and turn the parts list of any MOC or set into a **pickup list grouped by
storage box** – including what you can take from the sets you own.

Built with Python and [Streamlit](https://streamlit.io), using data from
[Rebrickable](https://rebrickable.com) and [BrickArchitect](https://brickarchitect.com).

> Unofficial tool made by LEGO fans for LEGO fans. Not affiliated with the LEGO Group.

## What it does

| Page | What you can do |
|------|-----------------|
| **Welcome** | Log in / register; dashboard with your parts lists, sets, inventories and saved pickup lists. |
| **👤 My Account** | Change password or e-mail; Rebrickable API key; colours database and sticker sheet list; custom part images; BrickArchitect labels, images and part mapping; custom mapping rules. |
| **🧱 My Parts & Sets** | Upload Rebrickable parts lists (with *Location*); collection images; printable labels per location. Import sets CSVs or type set numbers; download set inventories (all or selected, rate-limit safe); searchable, selectable sets table. |
| **🔍 Find Wanted Parts** | Upload a wanted list → **one click** pickup list by location (exact, similar-mold and other-colour matches); mark parts found; search owned sets for missing parts; export CSV / PDF / missing parts; save, load, rename progress. |
| **📖 Help** | Step-by-step guide for every feature. |

Highlights

* Fast, smooth pickup list: location cards are Streamlit *fragments* – editing a found
  count only refreshes that card; content is only rendered when a card is opened.
* Works with real-world CSVs: UTF-8/Windows encodings, `;` separators from Excel,
  `4.0`-style ids, missing *Location* column, duplicates added up.
* Multi-user: per-user data, shared caches (images, labels, inventories, mapping).
* Light, dark or system theme (⋮ menu, top right) – one choice for all pages.
* Security: bcrypt passwords, login lockout, inactivity timeout, signed cookies,
  audit log, admin-only changes to shared resources, file validation.
* Gentle with Rebrickable: ≤ 1 request/s per API key and an immediate stop on HTTP 429.

## Quick start (Docker – recommended)

```bash
mkdir -p /srv/appdata/rebrickable-storage/{user_data,cache,resources}
cd docker
cat > .env <<'EOF'
APP_DATA_LOCATION=/srv/appdata
COOKIE_SECRET_KEY=<python -c "import secrets; print(secrets.token_urlsafe(32))">
ADMIN_USERS=you@example.com
EOF
docker compose up -d
```

Open `http://localhost:8501`, register an account and follow the *First steps* on the
Welcome page. The image `dvpfig/rebrickable-storage:latest` is rebuilt for every
GitHub release; pin a version with e.g. `:0.11.0`. See [docker/README.md](docker/README.md).

## Run locally (development)

```bash
git clone https://github.com/dvpfig/rebrickable-storage.git
cd rebrickable-storage
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # set COOKIE_SECRET_KEY, or APP_ENV=development for a generated key
streamlit run app.py
```

Requires Python 3.11+.

## Typical workflow

1. **My Account** – save your Rebrickable API key. On a new installation an admin runs
   the BrickArchitect sync once (mapping file, labels, images).
2. **My Parts & Sets** – upload your Rebrickable parts lists exported *with locations*;
   import your sets and retrieve their inventories
   (optional, needed to search inside sets).
3. **Find Wanted Parts** – upload the parts list of the MOC, click
   **🚀 Generate pickup list**, open each location and enter what you found.
4. Search your owned sets for the rest, export a PDF to take to your storage, save progress.

## Configuration

All settings are environment variables (see [.env.example](.env.example)):

| Variable | Default | Purpose |
|----------|---------|---------|
| `COOKIE_SECRET_KEY` | – (required when `APP_ENV=production`) | Signs login cookies; keep stable. Placeholder values and keys under 32 characters are rejected in production. |
| `APP_ENV` | – | `production` enforces `COOKIE_SECRET_KEY`. |
| `COOKIE_NAME` / `COOKIE_EXPIRY_DAYS` | `rebrickable_storage_cookie` / `30` | Re-login cookie. |
| `SESSION_TIMEOUT_MINUTES` | `90` | Logout after inactivity. |
| `MAX_FILE_SIZE_MB` | `1.0` | Upload limit per file. |
| `ADMIN_USERS` | empty = nobody | Comma-separated users allowed to change shared resources. |
| `CREATE_DEMO_USER` | `false` | Create the public `demo`/`demo123` account on first start (demo instances only). |
| `ALLOW_REGISTRATION` | `true` | Allow new accounts to register; set `false` once your users exist. |
| `MAX_LOGIN_ATTEMPTS` / `LOGIN_LOCKOUT_MINUTES` | `5` / `15` | Brute-force protection. |
| `RBS_USER_DATA_DIR`, `RBS_CACHE_DIR`, `RBS_RESOURCES_DIR` | `./user_data`, `./cache`, `./resources` | Data folders. |

## Data layout

```
user_data/
  auth_config.yaml            # users (bcrypt hashes), cookie settings – shared
  _audit_logs/                # security audit log
  <username>/
    collection_parts/*.csv    # your parts lists
    collection_sets/*.csv     # imported sets files
    collection_sets.json      # sets metadata + inventory links
    progress/*.json           # saved pickup lists (incl. wanted list)
    images_uploaded/          # your custom part images
    rebrickable_api_key.txt   # your API key (chmod 600)
cache/                        # shared, can be rebuilt
  images/ images_rb/ labels/ set_inventories/
resources/                    # shared reference data
  base_part_mapping_<date>.xlsx, custom_rb_ba_mapping.csv, colors.csv, rb_sticker_parts.txt
```

## Documentation

* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) – code structure, data flow, caching and design decisions
* [CHANGELOG.md](CHANGELOG.md) – release notes
* [docker/README.md](docker/README.md) – self-hosting
* In the app: **📖 Help** page

## Troubleshooting

* **Login does not stick / everybody logged out** – `COOKIE_SECRET_KEY` changed or is missing.
* **Account locked** – wait `LOGIN_LOCKOUT_MINUTES` (default 15); see `user_data/_audit_logs/`.
* **"Mapping file missing"** – an admin runs *My Account → BrickArchitect Sync*, or place a
  `base_part_mapping_*.xlsx` in `resources/`.
* **Rebrickable "too many requests"** – wait the time shown; downloaded inventories are kept.
* **Docker** – `docker compose logs -f`; check `APP_DATA_LOCATION` and folder permissions.

## Contributing

Issues and pull requests are welcome: fork, create a branch, open a PR.

Run the checks CI runs before pushing:

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

Tests live in `tests/` and cover the core logic (CSV loading/matching, sets,
mapping rules, upload validation, progress maths) without network or real
user data. CI (`.github/workflows/ci.yml`) also builds the Docker image and
smoke-tests its health endpoint on every push to `main` and every PR.

## License

GNU General Public License v3.0 – see [LICENSE](LICENSE).

## Acknowledgments

[Rebrickable](https://rebrickable.com) for part, colour and set data ·
[BrickArchitect](https://brickarchitect.com) for part images and labels ·
the LEGO community for ideas and feedback.
