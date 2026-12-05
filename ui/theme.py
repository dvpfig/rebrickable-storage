# ui/theme.py
import streamlit as st

def apply_custom_styles():
    """Apply minimal custom CSS that works with both light and dark Streamlit themes"""
    st.markdown(r"""
    <style>

    /* ---- Primary Action Buttons - Blue color for type="primary" ---- */
    div[data-testid="stButton"] > button[kind="primary"],
    div[data-testid="stDownloadButton"] > button[kind="primary"] {
        background-color: #4A90E2 !important;
        border: #4A90E2 !important;
        color: #FFFFFF !important;
    }
    div[data-testid="stButton"] > button[kind="primary"]:hover,
    div[data-testid="stDownloadButton"] > button[kind="primary"]:hover {
        background-color: #357ABD !important;
    }

    /* ---- Location Cards ---- */
    .location-card {
        background-color: var(--secondary-background-color);
        padding: 0.5rem;
        border-radius: 12px;
        margin-bottom: 0.5rem;
        border: 1px solid var(--border-color);
    }

    .location-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        margin-bottom: 0.6rem;
    }

    .location-title {
        font-size: 1.35rem;
        font-weight: 700;
        margin: 0;
    }

    .loc-btn-row {
        display: flex;
        gap: 6px;
        margin-bottom: 0.6rem;
    }

    /* ---- Location Card Separator ---- */
    .location-separator {
        height: 4px !important;
        background: linear-gradient(90deg, 
            transparent 0%, 
            #888888 10%, 
            #888888 90%, 
            transparent 100%) !important;
        border: none !important;
        margin: 1rem 0 !important;
        border-radius: 2px !important;
    }

    </style>
    """, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Light / Dark / System theme – one choice for the whole app
# ---------------------------------------------------------------------------
# Streamlit's theme switch (⋮ menu → System / Light / Dark) is stored in the
# browser under a localStorage key that contains the URL path of the page the
# browser loaded first ("stActiveTheme-/Find_Wanted_Parts-v2"). With several
# pages this makes the theme look "per page" after a reload or a direct link.
# This script copies every theme change to the keys of all app pages, and on
# load aligns them with the theme currently shown. Static code, no user input.
_THEME_SYNC_JS = """
<script>
(function () {
  if (window.__rbsThemeSync) return;
  window.__rbsThemeSync = true;
  var SLUGS = %(slugs)s;
  var RE = /^stActiveTheme-(.*)-v(\\d+)$/;
  var store = window.localStorage;
  var setItem = Storage.prototype.setItem;
  var removeItem = Storage.prototype.removeItem;

  function siblingKeys(path, ver) {
    var last = path.split("/").pop();
    var base = (last && SLUGS.indexOf(last) >= 0) ? path.slice(0, path.length - last.length) : path;
    if (base.slice(-1) !== "/") base += "/";
    var keys = SLUGS.map(function (s) { return "stActiveTheme-" + base + s + "-v" + ver; });
    if (base.length > 1) keys.push("stActiveTheme-" + base.slice(0, -1) + "-v" + ver);
    return keys;
  }

  Storage.prototype.setItem = function (key, value) {
    setItem.call(this, key, value);
    var m = this === store && RE.exec(key);
    if (m) siblingKeys(m[1], m[2]).forEach(function (k) { if (k !== key) setItem.call(store, k, value); });
  };
  Storage.prototype.removeItem = function (key) {
    removeItem.call(this, key);
    var m = this === store && RE.exec(key);
    if (m) siblingKeys(m[1], m[2]).forEach(function (k) { if (k !== key) removeItem.call(store, k); });
  };

  // Align all pages with the theme of the page that is shown now
  for (var i = 0; i < store.length; i++) {
    var k = store.key(i), m = RE.exec(k || "");
    if (m && m[1] === window.location.pathname) { store.setItem(k, store.getItem(k)); break; }
  }
})();
</script>
"""


def install_theme_sync(page_slugs) -> None:
    """Make the Light / Dark / System choice apply to every page (see above)."""
    import json
    st.html(_THEME_SYNC_JS % {"slugs": json.dumps(list(page_slugs))}, unsafe_allow_javascript=True)
