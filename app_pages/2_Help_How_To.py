"""
Help / How To page – step-by-step guide for every page of the app.

Headings use explicit anchors so the sidebar table of contents keeps
working when a title or emoji changes.
"""
import streamlit as st

st.title("📖 Help / How To")
st.caption("Everything the app can do, page by page. Use the contents in the sidebar to jump to a topic.")

# Offset anchor targets below the fixed top navigation bar
st.markdown("<style>[id] { scroll-margin-top: 80px; }</style>", unsafe_allow_html=True)

TOC = {
    "Getting started": [
        ("quick-start", "🗺️ Quick start – typical workflow"),
        ("csv-formats", "📄 CSV files from Rebrickable"),
    ],
    "👤 My Account": [
        ("account", "🔑 Password and e-mail"),
        ("api-key", "🔑 Rebrickable API key"),
        ("colors-db", "🎨 Colors database and sticker sheets"),
        ("custom-images", "🖼️ Custom images"),
        ("ba-sync", "🔄 BrickArchitect sync"),
        ("custom-mapping", "🧩 Custom RB→BA mapping rules"),
    ],
    "🧱 My Parts & Sets": [
        ("upload-parts", "📤 Upload parts lists"),
        ("manage-parts", "📂 Manage parts lists"),
        ("precompute-images", "🖼️ Precompute collection images"),
        ("labels", "🏷️ Labels by location"),
        ("import-sets", "📤 Import sets / add manually"),
        ("inventories", "🔄 Set inventories"),
        ("sets-table", "📋 Browse and delete sets"),
    ],
    "🔍 Find Wanted Parts": [
        ("wanted-upload", "1️⃣ Wanted parts"),
        ("collection-select", "2️⃣ Your parts collection"),
        ("where-to-look", "3️⃣ Where to look (A / B)"),
        ("generate", "🚀 Generate the pickup list"),
        ("locations", "🧩 Location cards and found counts"),
        ("export", "⬇️ Export CSV / PDF / missing parts"),
        ("set-search", "📦 Search missing parts in sets"),
        ("progress", "💾 Save and load progress"),
    ],
    "Other": [
        ("theme", "🎨 Light / dark theme"),
        ("accounts", "👤 Accounts, sessions and admins"),
        ("tips", "💡 Tips and troubleshooting"),
    ],
}

with st.sidebar:
    st.markdown("---")
    st.markdown("### 📑 Contents")
    lines = []
    for group, items in TOC.items():
        lines.append(f"**{group}**")
        lines.extend(f"- [{title}](#{anchor})" for anchor, title in items)
        lines.append("")
    st.markdown("\n".join(lines))


def section(anchor: str, title: str, level: int = 3) -> None:
    """Heading with a stable anchor."""
    if level == 2:
        st.header(title, anchor=anchor)
    else:
        st.subheader(title, anchor=anchor)


# =====================================================================
# Getting started
# =====================================================================
section("quick-start", "🗺️ Quick start – typical workflow", level=2)
st.markdown("""
| # | Page | What to do |
|---|------|-----------|
| 1 | **Welcome** | Log in or create an account. The dashboard shows what is already set up. |
| 2 | **👤 My Account** | Save your Rebrickable API key. First run only: BrickArchitect sync (mapping file, labels, images) – usually done once by an admin. |
| 3 | **🧱 My Parts & Sets** | Upload your Rebrickable parts lists (with *Location*). |
| 4 | **🧱 My Parts & Sets** | Import your sets (optional) and retrieve their inventories (only needed for searching inside sets). |
| 5 | **🔍 Find Wanted Parts** | Upload the parts list of the MOC/set to build, then **🚀 Generate pickup list**. |
| 6 | **🔍 Find Wanted Parts** | Open each location, collect the parts and enter how many you found. |
| 7 | **🔍 Find Wanted Parts** | Search your owned sets for what is still missing, export a PDF, save progress. |
""")

section("csv-formats", "📄 CSV files from Rebrickable")
st.markdown("""
All lists are standard Rebrickable CSV exports. Column names are case-insensitive; UTF-8 or Windows
encodings and `,` or `;` separators (Excel) are accepted. The maximum file size is shown on each uploader.

| File | Required columns | Optional columns |
|------|------------------|------------------|
| Parts list (your collection) | `Part`, `Color`, `Quantity` | `Location` (storage box), `Notes` (used as second location) |
| Wanted parts (MOC / set) | `Part`, `Color`, `Quantity` | `Is Spare` (can be ignored) |
| Sets | `Set number`, `Quantity` | `Includes spares`, `Inventory ver` |

*Color* is the Rebrickable color id (e.g. `4` = Red). Lines for the same part/color/location are added up.
Parts without *Location* are listed under **📍 No location**.
""")

st.markdown("---")

# =====================================================================
# My Account
# =====================================================================
section("my-account", "👤 My Account", level=2)
st.markdown("Your personal settings and the reference data shared by all users.")

section("account", "🔑 Password and e-mail")
st.markdown("""
* **🔑 Change password** – current password, then the new one twice (8–20 characters with upper- and
  lower-case letters, a digit and a special character).
* **✉️ Change e-mail** – new address and your current password. You log in with your e-mail address, so
  log in with the new one afterwards; your parts lists, sets, API key and saved progress move with the account.

The shared *demo* account cannot be changed.
""")

section("api-key", "🔑 Rebrickable API key")
st.markdown("""
Needed for set inventories and for part images from Rebrickable.

1. Create a free account on [rebrickable.com](https://rebrickable.com/api/) and generate an API key.
2. Paste it in **🔑 Rebrickable API Key** and click **💾 Save API key**. The key is checked with Rebrickable
   before it is stored.
3. Afterwards only the last 4 characters are shown; use **🔄 Replace or remove key** to change it.

The key is stored per user and never displayed again in full.
""")

section("colors-db", "🎨 Colors database and sticker sheets")
st.markdown("""
Color names and swatches, and the list of Rebrickable **sticker sheets**, are downloaded automatically
from Rebrickable (no API key needed). Sticker sheets are listed as parts in set inventories but nobody keeps
them in a parts collection, so *Find Wanted Parts* ignores them. Admins can refresh both lists.
""")

section("custom-images", "🖼️ Custom images")
st.markdown("""
Upload PNG/JPG images named after the part number (e.g. `3001.png`) for parts without an official image,
download them as ZIP, or delete them all (with confirmation). Single images can also be uploaded directly
from a location card on *Find Wanted Parts*.
""")

section("ba-sync", "🔄 BrickArchitect sync")
st.markdown("""
The BrickArchitect data is shared by all users:

* **📥 Get latest Labels/Images** – download `.lbx` label files and part images, only for the parts in your
  collection or for all parts. Cached files are skipped; **⏹️ Stop** cancels.
* **🔄 Sync latest Parts from BrickArchitect** *(admins)* – builds the BA↔RB part mapping file:
  **Step 1** gets the full list of BA parts, **Step 2** adds the Rebrickable numbers. Both steps resume
  where they stopped.

The mapping file is required for labels, images and similar-part matching. A fresh installation shows a
warning until it exists.
""")

section("custom-mapping", "🧩 Custom RB→BA mapping rules")
st.markdown("""
Extra rules for Rebrickable numbers that are not in the mapping file (e.g. printed parts).

| Pattern | Matches | Example |
|---------|---------|---------|
| `*` | one digit | `3001*` → `30011`, `30012` |
| `**` | any number of digits | `3626?pr**` → `3626apr01` |
| `?` | one letter | `970?**` → `970c01` |

Order used: mapping file → custom rules → leading digits → the original number.
Everyone can download the rules; replacing, editing and resetting them is reserved for admins.
""")

st.markdown("---")

# =====================================================================
# My Parts & Sets
# =====================================================================
section("my-parts-sets", "🧱 My Parts & Sets", level=2)
st.markdown("Your collection: the loose parts (which part is in which storage box) and your LEGO sets.")

section("upload-parts", "📤 Upload parts lists")
st.markdown("""
1. In **📤 Upload Parts CSV**, choose one or more Rebrickable parts CSV files.
2. Each file is checked first: files without `Part`/`Color`/`Quantity` (e.g. a sets list) are rejected with a
   message that stays visible, files without `Location` are accepted with a warning.
3. Valid files are saved to your account and the uploader is cleared, ready for the next file.

Uploading a file with the same name replaces the saved one.
""")

section("manage-parts", "📂 Manage parts lists")
st.markdown("""
**📂 Your parts lists** shows the number of lists, pieces and storage locations, and how many lines have
no location. Open **🗑️ Manage / delete files**, select files and confirm in the dialog to delete them.
""")

section("precompute-images", "🖼️ Precompute collection images")
st.markdown("""
**🔄 Precompute collection images** looks up an image for every part of your collection
(BrickArchitect cache → your custom images → Rebrickable, if you saved an API key), so location cards
open instantly. The result lists parts without image, parts confirmed unavailable and parts without
location. **🔍 Get RB img** tries a single part, **🔓 Reset unavailable list** allows a new try.

On *Find Wanted Parts* this step runs automatically when needed.
""")

section("labels", "🏷️ Labels by location")
st.markdown("""
**📦 Generate Labels Zip File** builds a ZIP with the label files of each storage location
(individual and/or merged per location) from the cached BrickArchitect `.lbx` files.
""")

section("import-sets", "📤 Import sets / add manually")
st.markdown("""
* **📤 Upload Sets CSV** – select one or more Rebrickable sets exports and click **📥 Import**.
  Every file becomes a *source group*; sets already in your collection are skipped and invalid set
  numbers are reported.
* **✏️ Add Set Manually** – type one or more set numbers separated by spaces or commas.
  `75083` is read as `75083-1`.
""")

section("inventories", "🔄 Set inventories")
st.markdown("""
To search parts inside sets, the app needs each set's parts list (inventory).

* Inventories already downloaded on this server are linked **instantly, without API calls**.
* **🔄 Retrieve Inventories** downloads the rest from Rebrickable (API key on *My Account*). The app waits
  at least one second between requests (Rebrickable's limit) and shows the estimated time.
* To download only a few sets, select them in the sets table and click **🔄 Retrieve selected**.
* If Rebrickable answers *too many requests*, the run **stops immediately** and tells you how long to wait.
  Inventories downloaded so far are kept – press the button again later.
""")

section("sets-table", "📋 Browse and delete sets")
st.markdown("""
**📋 Your Sets Collection** is a table with set number, name, quantity, part count, inventory status and source.
Filter by source group or search by number/name, select rows and click **🗑️ Delete selected**,
or delete a whole source group. Deleting asks for confirmation; cached inventories are kept.
""")

st.markdown("---")

# =====================================================================
# Find Wanted Parts
# =====================================================================
section("find-wanted", "🔍 Find Wanted Parts", level=2)
st.markdown("The main page: from the parts list of a MOC to a pickup list grouped by storage box.")

section("wanted-upload", "1️⃣ Wanted parts")
st.markdown("""
Upload one or more parts lists of the MOC/set you want to build (the Rebrickable CSV export of its parts).
The box shows the number of part/color lines and pieces. The list stays loaded while you switch pages;
**✖ Clear wanted list** removes it.

Tick **Ignore spare parts** to skip the *Is Spare* lines of set exports. **Ignore sticker sheets** (on by default)
leaves out the sticker sheets of set inventories; the ignored ones are listed under the box.
""")

section("collection-select", "2️⃣ Your parts collection")
st.markdown("""
All your saved parts lists are selected by default – remove the ones you don't want to search
(the box grows and scrolls, so every selected list stays visible).
**➕ Use an extra parts list just for this search** adds a file for this session only (not saved).
""")

section("where-to-look", "3️⃣ Where to look (A / B)")
st.markdown("""
* **🏷️ Parts collection first, then owned sets** (recommended) – pickup list by storage location, then search
  your sets for what is still missing.
* **📦 Owned sets only** – skip the loose parts and search the wanted parts directly in your sets
  (step 2 is not used).
""")

section("generate", "🚀 Generate the pickup list")
st.markdown("""
Click **🚀 Generate pickup list**. The app prepares the part images (first time only) and matches the wanted
parts with your collection:

* **exact matches** – same part and color, per location;
* **similar parts** – other part numbers for the same BrickArchitect part (e.g. old/new molds), shown as
  *(replace with …)* and counted as `have + similar`;
* **other colors** – the part is in your collection, but not in this color: the location is listed with ⚠️
  so you can check it;
* **❌ Not Found** – not in your collection at all.

If a saved progress exists for the same wanted list, you can continue it or start fresh.
Changing the wanted list or the selected parts lists asks you to generate again.
""")

section("locations", "🧩 Location cards and found counts")
st.markdown("""
Each storage location is a card whose title shows its progress and turns ✅ when complete.
Cards render their content only when opened, and changes inside a card only refresh that card –
so long lists stay fast.

Inside a card:
* part image, number and name, color swatch, quantities wanted / available (+ similar);
* a **Found** counter for each part – type a number or use **−/+**;
* **🎨 alternative colors** in the same location, with a slider for how close the colors must be;
* **📌 Also available here (second location)** – parts whose *Notes* point to this location;
* **Mark all found ✔** / **Clear found ✖** for the whole location;
* **🔍 See RB image** for printed parts where the BrickArchitect image is generic;
* parts without any image (e.g. printed minifig parts, sticker sheets) get **🔍 Get RB image** (needs a saved
  Rebrickable API key) and an upload box for your own image. Images found once are kept for everyone.

The **📈 Summary & Progress by Location** table at the bottom shows the overall progress
(**🔄 Refresh** updates it).
""")

section("export", "⬇️ Export CSV / PDF / missing parts")
st.markdown("""
* **💾 Pickup list CSV (with found counts)** – the full table.
* **📄 Generate PDF pickup list** → **⬇️ Download PDF** – printable list by location with images, colors,
  quantities and check boxes, ideal to take to your storage.
* **📥 Export Missing Parts (Rebrickable Format)** in **❌ Not Available** – the parts you don't have, ready
  to import into Rebrickable (e.g. as a list to buy).
""")

section("set-search", "📦 Search missing parts in sets")
st.markdown("""
Only sets with a downloaded inventory are listed (see *My Parts & Sets*).

1. Pick sets in **Sets to search** – type to filter, use **Select all**, or choose a source group and
   click **➕ Add group**.
2. Click **🔍 Search N set(s)**.
3. Each set with useful parts is an expander with missing / available quantities (spare parts marked) and a
   **Found** counter (up to what the set can provide). Parts not in any selected set are listed at the end.

In mode **📦 Owned sets only** the same search runs on the full wanted list.
""")

section("progress", "💾 Save and load progress")
st.markdown("""
In the sidebar of *Find Wanted Parts* (**💾 Saved Progress**):

* **💾 Save progress** – saves the pickup list, found counts and the wanted list itself under the name
  you type (default: date and time).
* **📂 Saved** – choose a saved progress, then **📂** load, **✏️** rename or **🗑️** delete (with confirmation).
  Loading restores everything, including the wanted list – no need to upload it again.
""")

st.markdown("---")

# =====================================================================
# Other
# =====================================================================
section("theme", "🎨 Light / dark theme")
st.markdown("""
Open the **⋮ menu** in the top-right corner and choose **System** (follows your device), **Light** or
**Dark**. The choice applies to all pages and is remembered by your browser.
""")

section("accounts", "👤 Accounts, sessions and admins")
st.markdown("""
* Each user has their own parts lists, sets, API key and saved progress. Images, labels, the mapping file
  and set inventories are shared caches.
* You stay logged in through a cookie; after a period of inactivity you are logged out with a message.
* Too many wrong passwords lock the account for a few minutes.
* Shared resources (colors database, BrickArchitect mapping sync, custom mapping rules) can only be changed
  by **admins**, configured by the server owner with `ADMIN_USERS`.
""")

section("tips", "💡 Tips and troubleshooting")
st.markdown("""
* **No locations in the pickup list** – export your parts lists from Rebrickable *with* the Location column.
* **A part has no image** – click **🔍 Get RB image** or upload a custom image (card or *My Account*).
* **"Too many requests" from Rebrickable** – wait the time shown and try again; nothing is lost.
* **A set is missing in the set search** – retrieve its inventory on *My Parts & Sets* first.
* **Odd numbers after editing a CSV in Excel** – save as *CSV UTF-8*; ids like `4.0` are corrected automatically.
""")

st.caption("Questions or issues? See the [GitHub repository](https://github.com/dvpfig/rebrickable-storage).")
