# Rebrickable Storage – Architecture

Version 0.11 · Streamlit ≥ 1.68 · Python 3.11

This document describes how the application is built. The code is the source of truth;
module paths are given so you can jump straight to it.

---

## 1. Overview

```
Browser ──websocket──► Streamlit server (one process, one script thread per session)
                         │
                         ├─ app.py                 entry point, runs on every rerun
                         │    navigation → auth → session binding → sidebar → page
                         ├─ app_pages/*.py         the five pages (thin, compose ui/sections)
                         ├─ ui/                    shared UI widgets (theme, feedback, API key, texts)
                         │   └─ sections/          page sections (account, parts, sets)
                         └─ core/                  logic, no page layout
                              auth · data · parts · state · external · labels · export · infrastructure
                         │
       ┌─────────────────┼──────────────────────────────┐
  user_data/          cache/                        resources/
  per-user files      shared, rebuildable           shared reference data
                         │
          Rebrickable API v3  ·  BrickArchitect website
```

Streamlit re-executes `app.py` top to bottom on every interaction. Speed therefore comes
from (a) caching everything that is pure, (b) fragments for parts of the page that change
often, and (c) rendering heavy content only when it is visible.

---

## 2. Request flow (`app.py`)

1. `st.set_page_config` (wide, collapsed sidebar).
2. **`st.navigation(PAGES, position="top")` – before authentication.**
   streamlit-authenticator renders a cookie component and sleeps during `login()`; if the
   page is not resolved first, the component's rerun loses the URL and every deep link
   (`/Find_Wanted_Parts`) ends on Welcome.
3. Theme CSS, `init_paths()`.
4. `AuthManager` (kept in `st.session_state`) → `authenticator.login(location="unrendered")`:
   silent cookie re-login, no form.
5. `bind_session_to_user(username)` – clears data keys when the user of this browser
   session changes (logout → other login). `ensure_session_state_keys()`.
6. Inactivity timeout → `force_logout()` + flash message + rerun.
7. Pending re-login cookie after a form login (see §4) → `cookie_controller.set_cookie()`.
8. `show_flashes()` – toasts queued before a rerun.
9. Sidebar: user, logout button; sets metadata loaded once per session.
10. `pg.run()` – the page; footer with version (`core/version.py`).

Pages live in **`app_pages/`**, not `pages/`: a `pages/` directory next to the main script
makes Streamlit start in legacy multipage mode for the first run after a restart, running
the page without `app.py`.

---

## 3. Modules

| Package | Module | Responsibility |
|---------|--------|----------------|
| `app_pages` | `1_Welcome.py` | Login/register tabs; dashboard (metrics, first steps, page links). |
| | `2_Help_How_To.py` | Guide with stable heading anchors and sidebar contents. |
| | `3_My_Account.py` | Composes the account sections (`ui/sections/account.py`). |
| | `4_My_Parts_and_Sets.py` | Composes the parts and sets sections (`ui/sections/parts.py`, `sets.py`). |
| | `5_Find_Wanted_Parts.py` | Wanted list store, inputs 1-2-3, generate, location cards (fragments), exports, set search, saved progress. |
| `ui` | `theme.py` | CSS for light/dark themes. |
| | `feedback.py` | `flash()` / `show_flashes()` – toasts that survive `st.rerun()`. |
| | `api_key.py` | Shared API key form (validate → save, masked display, replace/remove popover). |
| | `shared_content.py` | Texts for Welcome (about, features, getting started). |
| `ui/sections` | `context.py` | `UserContext` (paths, user folders, lazy BA mapping), `require_login()`. |
| | `account.py` | Password / e-mail change, API key, colours + sticker list, custom images, BrickArchitect sync, custom mapping rules. |
| | `parts.py` | Parts lists upload/validation/delete, collection images precompute, labels per location. |
| | `sets.py` | Sets import/manual entry, inventories (all / selected), sets table. Per-user `SetsManager` passed explicitly – no module globals, modules are shared by all sessions. |
| `core/auth` | `auth.py` | `AuthManager`: shared config with lock + atomic save, cookie key, login form with lockout, registration, password change, e-mail change (renames the username and moves the data folder, with rollback), logout. |
| | `api_keys.py` | Per-user Rebrickable key file (chmod 600). |
| | `security.py` | Upload validation (size/extension/content), audit logger, session timeout. |
| `core/data` | `preprocess.py` | Robust CSV reading, validation, `load_wanted_files`, `load_collection_files`, `merge_wanted_collection`. |
| | `sets.py` | `SetsManager`: sets metadata (atomic JSON), CSV import, inventories (shared cache + API), part search in sets. |
| | `colors.py`, `color_similarity.py` | Rebrickable colours, swatches, CIE-Lab similarity matrix, alternative colours. |
| | `stickers.py` | Sticker sheet part numbers (Rebrickable category 58) from the public `parts.csv.gz`, used to drop sticker sheets from wanted lists. |
| `core/parts` | `mapping.py` | RB→BA mapping from the Excel file + custom rules (cached per file mtime). |
| | `custom_mapping.py` | Wildcard rules CSV (`*`, `**`, `?`). |
| | `images.py` | Image lookup (BA cache → custom → Rebrickable), precompute, negative caches. |
| `core/state` | `find_wanted_parts.py` | Render helpers: part detail, location actions, set search, missing parts export. |
| | `progress.py` | Summary table and overall progress. |
| | `progress_manager.py` | Save/load/rename/delete progress JSON files. |
| `core/external` | `rebrickable_api.py` | API client with global per-key rate limiter. |
| | `ba_part_*.py`, `download_helpers.py` | BrickArchitect scraping/downloads (labels, images, mapping), resumable. |
| `core/labels` | `labels.py`, `lbx_merger.py` | Label ZIP per location, merged `.lbx` files. |
| `core/export` | `pdf_pickup_list.py` | PDF pickup list (fpdf2). |
| `core/infrastructure` | `paths.py` | Folder layout, env overrides, safe filenames, upload saving, collection file management. |
| | `session.py` | Session keys, user binding, `short_key()`, `is_admin()`. |

---

## 4. Authentication and sessions

* **Library:** streamlit-authenticator 0.4.2, credentials in `user_data/auth_config.yaml`
  (bcrypt hashes).
* **Shared config:** `_get_shared_config()` is an `st.cache_resource` holding one parsed
  config and an `RLock` for the whole process. All sessions mutate the same dict and
  save it atomically (temp file + `os.replace`, chmod 600). Before, every session kept its
  own copy and the last writer won.
* **Cookie key:** `COOKIE_SECRET_KEY` (required with `APP_ENV=production`, at least 32
  characters; known placeholder values from the example files are always rejected, since
  a known key allows forging login cookies). The environment key is never copied into
  the config file. Without it (development) a random key is generated once and stored
  in the config (the old hard-coded default is replaced automatically).
* **Login form** (`render_login_form`): counts failed attempts per user, locks the account
  for `LOGIN_LOCKOUT_MINUTES` after `MAX_LOGIN_ATTEMPTS`, and releases it afterwards
  (`_refresh_lockouts`). streamlit-authenticator itself never resets the counter.
* **Re-login cookie:** written by a browser component. Welcome reruns right after a
  successful login (to show the dashboard), which would discard the component, so it sets
  `_pending_auth_cookie` and `app.py` writes the cookie in the next run.
* **Timeout:** `SESSION_TIMEOUT_MINUTES` of inactivity → logout with a message.
* **Isolation:** `bind_session_to_user()` drops all data keys when the username of a
  browser session changes.
* **Admins:** `is_admin(username)` – only users listed in `ADMIN_USERS`; if unset,
  nobody, and `demo` is never an admin. Admin-only: colours refresh, BrickArchitect
  mapping sync, custom mapping replace/save/reset.
* **Demo account:** opt-in via `CREATE_DEMO_USER=true`; the Welcome hint is shown only
  when the account exists. Registration can be closed with `ALLOW_REGISTRATION=false`.

---

## 5. Data model and storage

```
user_data/<user>/collection_parts/*.csv   Part, Color, Quantity, [Location], [Notes]
user_data/<user>/collection_sets/*.csv    imported sets exports (source groups)
user_data/<user>/collection_sets.json     {"sets": [{set_number, set_name, quantity, source_csv,
                                            inventory_fetched, part_count, ...}]}
user_data/<user>/progress/<name>.json     found_counts, set_found_counts, merged_df_csv,
                                          locations_index, wanted_csv_files, wanted_files_content
cache/set_inventories/<set>.json          shared inventories (one download serves all users)
cache/images, images_rb, labels           shared BrickArchitect / Rebrickable files
resources/base_part_mapping_<date>.xlsx   BA↔RB mapping (latest file is used, re-scanned every 30 s)
resources/custom_rb_ba_mapping.csv        wildcard rules
resources/colors.csv                      Rebrickable colours
```

* JSON metadata is written atomically; a corrupt file is renamed to `.corrupt-<timestamp>`
  instead of being overwritten.
* Set numbers are validated (`SET_NUMBER_RE`) and normalised (`75083` → `75083-1`)
  before being used in file names. Uploaded file names go through `safe_filename()`.
* Deleting sets never deletes the shared inventory cache.

---

## 6. Find Wanted Parts – data flow

```
wanted CSV(s) ──► wanted_store (session: name + bytes, survives page switches)
                     │ NamedBytes (in-memory file, cache-hashable by content)
                     ▼
              load_wanted_files(exclude_spares)      → Part, Color, Quantity_wanted (aggregated)
collection CSVs ─► load_collection_files            → Part, Color, Quantity, Location, Second_location
                     │
                     ▼
              merge_wanted_collection(wanted, collection, rb_to_similar)
                     │   one row per (Part, Color, Location):
                     │   exact · similar parts (same BA number) · other colours (Available=False) · ❌ Not Found
                     ▼
              merged_df (session) ──► location cards (fragments) ──► found_counts
                     │                                        │
                     ├─► exports: CSV (callable), PDF, missing parts
                     ├─► set search (SetsManager.search_parts) ──► set_found_counts
                     └─► ProgressManager.save/load
```

* **Generate** is a single button: images precompute (only if the collection changed,
  tracked by `pickup_collection_hash`) and matching run inside one `st.status`.
* **Matching** builds dictionaries once (`(part, colour) → {location: qty}`,
  `part → locations`), so it is O(n) instead of filtering the collection per wanted part.
* **Location cards** are `@st.fragment`s. A card's expander key contains its status, so
  the open state is tracked separately (`loc_open_<key>`, `on_change` callback) and the
  card stays open while its label changes. Card content is rendered only when open.
* **Found counts** are synchronised from widget state at the start of each card
  (`_sync_found_from_widgets`); "Mark all found"/"Clear found" are callbacks that run
  before the widgets are created.
* **Set search** quantities are per Part+Colour (`missing_quantities`) and capped by what
  each set provides (owned quantity × inventory, spares honoured).

---

## 7. Caching

| Cache | Key | Notes |
|-------|-----|-------|
| `load_wanted_files`, `load_collection_files`, `merge_wanted_collection` | file contents / dataframes | `st.cache_data`; in-memory files are `NamedBytes` (attribute `filename`, not `name` – Streamlit hashes objects with `.name` as files on disk). |
| `_get_collection_parts_cached(dir, fingerprint)` | directory + names/sizes/mtimes | Both arguments hashed (parameters starting with `_` are not, which once shared one result between all users). |
| `_build_enhanced_mapping(path, custom, mtimes)` | file mtimes | `st.cache_resource`; edits to mapping files are picked up automatically. |
| `_collection_inventory` (colour similarity) | collection dataframe | |
| Rebrickable image misses | part number | negative cache, 1 h TTL. |
| Targeted invalidation | – | `clear_collection_caches()`, `fetch_*.clear(args)`; no global `st.cache_data.clear()`. |

---

## 8. Rebrickable API

`core/external/rebrickable_api.py`

* Module-level limiter shared by **all sessions**: at least `MIN_REQUEST_INTERVAL = 1.0` s
  between requests per API key (Rebrickable allows ~1 req/s).
* HTTP 429 → `RateLimitError` with `Retry-After` (capped at 10 min); the key is blocked
  process-wide until then and further calls fail fast. `rate_limit_remaining(key)` drives
  the UI message.
* `SetsManager.fetch_all_inventories()` first links inventories already in the shared
  cache (no API call), then downloads the rest and **stops at the first 429**, returning
  `rate_limited` in its statistics.
* Error messages never contain the raw response body.

---

## 9. UI conventions

* One clear primary action per step (`type="primary"`), numbered sections on Find Wanted Parts.
* Destructive actions use `st.dialog` confirmations.
* Feedback: `st.toast` / `flash()` for results, `st.status` for long tasks, inline
  `st.warning`/`st.error` for validation.
* `persist_state="session"` on selection widgets keeps choices across page switches;
  uploaders are reset with a nonce key after processing.
* Downloads use `on_click="ignore"` (no rerun) and callables for data built on demand.
* Multiselects with many chips use `wrap=True` (Streamlit 1.68 keeps chips in one
  horizontally scrolling row when a multiselect sits directly in a column).
* `.streamlit/config.toml`: upload limit, no usage stats, error details hidden,
  `toolbarMode = "viewer"` (⋮ menu with the theme switch, no developer options), sidebar
  navigation hidden (top navigation is used), `[theme.light]` / `[theme.dark]` variants.
* **Theme:** users pick System / Light / Dark in the ⋮ menu. Streamlit stores the choice
  under a localStorage key containing the URL path of the first loaded page, which made the
  theme differ per page after a reload. `ui/theme.py::install_theme_sync()` (a static script
  via `st.html(unsafe_allow_javascript=True)`, rendered in the sidebar on every run) mirrors
  each change to the keys of all pages (`PAGE_SLUGS` in `app.py`).

---

## 10. Deployment

* `Dockerfile`: python 3.11-slim, volumes `/app/user_data`, `/app/cache`,
  `/app/resources`, health check on `/_stcore/health`.
* `docker/docker-compose.yml`: production settings from `.env`.
* GitHub Actions (`.github/workflows/docker-build-push-image.yml`): on a published release,
  builds and pushes `dvpfig/rebrickable-storage:latest` and `:<version>` (tag without `v`).
* Version shown in the footer: `core/version.py` (`APP_VERSION`) – bump it with each release.

---

## 11. Extending

* New page: add a file in `app_pages/`, register it in `PAGES` in `app.py`, link it with
  `st.page_link("app_pages/<file>.py")`.
* Long-running work: show it in `st.status`, keep the result in `st.session_state`, and
  clear only the caches you invalidate.
* Anything calling Rebrickable must go through `RebrickableAPI` so the limiter applies.
