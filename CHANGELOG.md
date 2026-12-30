# Changelog

## Unreleased

### Fixed
* **Image fetch-storm protection.** When an image host is down or
  rate-limiting, a per-host circuit breaker now pauses image requests
  after consecutive failures (cooldown doubling from 60s to 10 minutes)
  instead of every page rerun hammering the host again.
* **Colour-cell escaping and button contrast.** Colour names and rgb
  values from the downloaded colours file are escaped/validated before
  rendering (stored-XSS hardening), and the primary button colour now
  meets WCAG AA contrast with white text in both themes.
* **Session revocation.** Changing your password or e-mail now signs out
  other browsers: login cookies issued before the change are rejected on
  their next page load (previously a stolen or forgotten 30-day cookie
  kept working after a password change). A cookie for a renamed/removed
  account no longer crashes page loads. Repeated wrong current-password
  guesses in the change-password/e-mail forms are capped per session.
* **Mapping determinism and similar-stock allocation.** The prefix fallback
  for unmapped part numbers depended on mapping row order and could guess
  between several BrickArchitect parts; it now maps only when unambiguous.
  Conflicting mapping rows keep the first and log a warning, and duplicate
  rows merge their similar parts instead of overwriting. Similar stock is
  allocated (exact needs reserve first, then similar draws down what is
  left, capped at each line's remaining need) so the same physical pieces
  are never promised to two wanted lines.
* **Atomic writes everywhere.** Files are now written to a temp file and
  renamed over the target (image/label caches, custom mapping, colours,
  API key, uploaded lists/images, unavailable-image lists, the
  BrickArchitect mapping workbook and its progress file, merged label
  files), so a crash or concurrent reader never sees a truncated file.
  Zero-byte cache images left by interrupted downloads are treated as
  missing and refetched instead of trusted forever.
* **Release and backup safety.** `docker compose` now refuses to start when
  `APP_DATA_LOCATION` is unset (instead of mounting at the host root) and
  supports pinning `RBS_VERSION` so updates happen deliberately, with a
  documented backup/restore/rollback procedure (including that backups
  contain password hashes and API keys). A release-tag check
  (`scripts/check_release_version.py`) fails when the tag and `APP_VERSION`
  differ; the release workflow additionally runs lint + tests before
  pushing, tags `:latest` only for full releases, drops unused write
  permissions and builds arm64 images.
* **Reference-data caches notice replacements.** Part names, similar-part
  mappings, mapping counts and colours were cached by file path only, so an
  admin BrickArchitect sync (or colours re-download) that replaced the file
  in place was invisible until restart. Cache keys now include the file
  modification time, and the pickup page's collection/merged hashes include
  the mapping, custom-mapping and colours versions (plus API-key presence),
  so regenerating after a sync actually uses the new data.
* **Progress counts and quantity validation.** Over-finding one line in owned
  sets could mask another line that was entirely missing (progress showed
  complete); found counts are now capped per part/colour line, and location
  totals in the summary, PDF and location cards allocate each wanted line
  across its locations instead of repeating the full quantity per location.
  Quantities in uploaded CSVs are validated: fractions, negatives and
  non-numeric values are rejected with the offending values named instead of
  being silently coerced, and zero-quantity rows no longer corrupt matching.
* **Path containment.** Part numbers from uploaded CSVs, progress file names
  and label-zip entry names can no longer escape their directory (a crafted
  part number could previously read another user's uploaded image, a crafted
  progress name could delete files outside the progress folder, and a
  crafted label zip could write outside its temp directory).
* **Transient failures are no longer recorded as permanent.** A network error
  or HTTP 5xx during the BrickArchitect sync used to checkpoint pages as done
  and write "N/A" mappings forever; failed pages/rows are now retried on the
  next run, and stopping mid-page saves what was collected without marking
  the page complete. Likewise, image downloads distinguish a definitive 404
  from a transient failure: only the former is remembered as unavailable,
  and a cached/custom image now wins over a stale unavailable mark.
* **Find Wanted Parts works without a BrickArchitect mapping file.** The page
  no longer blocks on the admin-only mapping sync: exact matching, pickup
  lists and exports work immediately, with a warning that similar-part
  suggestions, part names and BrickArchitect images arrive once an admin
  runs the sync.
* **Found counts no longer carry into a new wanted list.** Uploading/clearing a
  wanted list, changing the spare/sticker options, loading saved progress or
  starting from zero now resets the found counts and scopes the count inputs
  to the new list, so stale values cannot reappear as already-found parts.
* **Sets metadata can no longer be silently lost.** All changes to
  `collection_sets.json` are locked read-modify-write steps shared across
  sessions, a long inventory fetch merges its results instead of saving a
  stale list over newer edits, and a read error is reported instead of being
  treated as an empty collection that the next save would make permanent.

### Security (breaking defaults - check your configuration)
* **Admins:** empty `ADMIN_USERS` now means *nobody* is an admin (previously every
  registered user except `demo`). Set `ADMIN_USERS` to your username to keep
  shared-resource updates (BrickArchitect sync, colours, custom mapping) working.
* **Demo account:** no longer created by default; opt in with `CREATE_DEMO_USER=true`.
  Existing installations keep their `demo` user until removed from
  `user_data/auth_config.yaml`.
* **Cookie key:** placeholder `COOKIE_SECRET_KEY` values from the example files are
  rejected, production requires at least 32 characters, and the environment key is no
  longer copied into `auth_config.yaml` (so it stays out of data backups).
* **Registration:** new `ALLOW_REGISTRATION=false` closes sign-ups once your users exist.

## v0.11.0 – 2026-12

Usability, speed and robustness release, based on a full review of the app on Streamlit 1.68.

### New
* **New page layout** – **👤 My Account** (account, API key, colours, custom images, BrickArchitect
  sync, custom mapping rules) and **🧱 My Parts & Sets** (parts lists, collection images, labels, then
  sets and inventories) replace *My Parts* and *My Sets*; old links redirect.
* **Change password and e-mail** on My Account (e-mail = login name: the account and its data move
  to the new address, the session stays logged in).
* **Sticker sheets are ignored** in wanted lists (Rebrickable *Stickers* category, list downloaded
  automatically; option *Ignore sticker sheets*, the ignored sheets are listed).
* **🔄 Retrieve selected** – download the inventories of selected sets only.
* **One-click pickup list** – "🚀 Generate pickup list" runs the image precompute (only when the
  collection changed) and the matching together, with progress in a status box.
* **Faster location cards** – each card is a fragment: changing a found count refreshes only that
  card, content is rendered only when opened, and cards stay open while their status changes.
* **Welcome dashboard** – parts lists, sets, inventories and saved pickup lists at a glance,
  first-steps hint and links to the pages.
* **Wanted list stays loaded** when switching pages; saved progress now also stores the wanted
  list, so loading it restores everything.
* **Saved progress** in the sidebar: save under a name, load / rename / delete (with confirmation).
* **Sets table** with search, source filter, multi-row selection and bulk delete; manual entry of
  several set numbers at once (`75083` → `75083-1`); several sets CSVs per import.
* **Set search** with a multiselect ("Select all", add a source group), found counters capped to
  what each set provides, sets quantity and spare parts honoured.
* **Shared inventory cache is linked instantly** – sets already downloaded on the server need no
  API call.
* **Collection metrics** on My Parts (lists, pieces, locations, lines without location).
* **Admin role** (`ADMIN_USERS`) for changes to shared resources (colours, mapping sync, custom
  mapping rules).
* **New Help page** and documentation (README, docs/ARCHITECTURE.md, docker/README.md).
* Version shown in the footer.
* **Light / Dark / System theme** in the ⋮ menu (top right), applied to all pages and
  remembered by the browser; light and dark variants with the app colours.

### Rebrickable API
* At most **1 request per second per API key**, shared by all sessions.
* **Stop at the first HTTP 429** (bulk inventory download), wait for `Retry-After`, show the
  remaining time; downloaded inventories are kept.
* Error messages no longer include raw API responses.

### Fixes
* Deep links and page refresh (e.g. `/Find_Wanted_Parts`) no longer jump back to Welcome.
* First page load after a server restart no longer runs a page without the app shell
  (`pages/` → `app_pages/`).
* Login is remembered again after a page reload (re-login cookie was dropped by a rerun).
* Login lockout now really locks for `LOGIN_LOCKOUT_MINUTES` and releases afterwards; failed
  attempts are persisted.
* Concurrent sessions no longer overwrite each other's user registrations (shared, locked,
  atomic auth config).
* One user's data can no longer remain visible in the session after logout and another login.
* Collection part list cache was shared between users (non-hashed cache argument).
* Crash when uploading a custom image from the pickup list; broken import in custom image upload.
* `ImportError` (`merge_set_results`) in `core.state`.
* Upload of wanted lists failed with an in-memory file error in the cache.
* Save progress ignored the typed name; rename crashed.
* Matching: repeated collection lines for the same part/colour/location are added up into one
  row, "other colour" rows no longer repeat locations already listed for similar parts, ids like
  `4.0` are matched, quantities no longer shown as `5.0` in the CSV export.
* CSV reading: UTF-8 BOM / Windows encodings, `;` separator, blank cells, missing Location column.
* Set search quantities were per part instead of per part+colour; owned set quantity and
  "includes spares" ignored.
* Deleting sets deleted the shared inventory cache for all users.
* Corrupt sets metadata was silently overwritten (now kept as `.corrupt-<timestamp>`).
* Double page titles, stray characters and duplicated texts on Welcome.
* Upload limit shown as 5 MB while the app accepted 1 MB.
* Parts lists selection on Find Wanted Parts showed only one scrolling row of chips; it now
  wraps and scrolls vertically like on My Parts (also the sets picker).
* Theme choice was stored per page by Streamlit (different theme after reloading another page).
* "Solid/Transparent" colour labels were hard to read in dark mode.
* Parts without image (e.g. printed minifig parts, sticker sheets) now always offer **🔍 Get RB image**
  (or a hint to save an API key) and a custom image upload; printed parts no longer call the
  Rebrickable API automatically when a card is opened.
* Uploading a sets CSV as a parts / wanted list now explains that it belongs on *My Sets*; rejected
  files are listed in a message that stays visible, and the other files are still added.

### Security
* Random per-installation cookie key replaces the hard-coded default (users log in once more).
* `CREATE_DEMO_USER` to disable the public demo account; demo hint shown only if it exists.
* Unsafe `eval`-based session loading removed; uploaded file names sanitised; set numbers
  validated before use in paths; API key files chmod 600.
* `client.showErrorDetails = "none"`, usage statistics off, developer options hidden
  from the toolbar (`toolbarMode = "viewer"`).

### Performance
* Matching rewritten with dictionary lookups (≈3× faster on large collections).
* Mapping data cached per file modification time; no global cache clears (targeted invalidation).
* Exports (CSV, custom images ZIP) are built only when downloaded.

### Deployment
* Dockerfile: health check, volumes, smaller build context (`.dockerignore`).
* docker-compose: `APP_ENV=production`, required `COOKIE_SECRET_KEY`, new settings.
* GitHub workflow tags the image with `latest` and the release version.
* Dependencies pinned to tested ranges (Streamlit ≥ 1.68, streamlit-authenticator 0.4.2).
