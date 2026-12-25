# core/infrastructure/session.py
import os
import streamlit as st
from hashlib import md5

# Session keys that survive a change of logged-in user (auth + infrastructure)
_PRESERVED_KEYS = {
    "auth_manager", "_paths_instance", "_session_owner", "_flash_messages",
    # streamlit-authenticator state and its cookie component
    "logout", "authentication_status", "name", "username", "email", "roles", "init",
    "last_activity", "_login_recorded_for",
}


def bind_session_to_user(username) -> None:
    """
    Make sure session data never leaks between accounts.

    When the logged-in user changes (logout, timeout, another user logging in
    on the same browser tab) every data key of the previous user is removed
    from the session: collection, merged pickup lists, found counters, set
    inventories, progress state, widget values ...
    """
    owner = st.session_state.get("_session_owner")
    if owner == username:
        return
    if owner is not None:
        for key in list(st.session_state.keys()):
            if key in _PRESERVED_KEYS or str(key).startswith("FormSubmitter"):
                continue
            try:
                del st.session_state[key]
            except KeyError:
                pass
    st.session_state["_session_owner"] = username


def is_admin(username) -> bool:
    """
    Whether ``username`` may change resources shared by all users
    (BrickArchitect mapping database, custom mapping rules, colors database).

    Set ``ADMIN_USERS`` to a comma separated list of usernames to allow
    these actions. When it is not set nobody is an admin (secure default:
    a fresh install exposed to a network must not hand shared-resource
    control to whoever registers first). The public ``demo`` account is
    never an admin, even if listed.
    """
    if not username or username.lower() == "demo":
        return False
    admins = os.getenv("ADMIN_USERS", "").strip()
    if not admins:
        return False
    return username.lower() in {a.strip().lower() for a in admins.split(",") if a.strip()}


def ensure_session_state_keys():
    # ---------------------------------------------------------------------
    # --- Session-state initialization
    # ---------------------------------------------------------------------
    if "collection_df" not in st.session_state:
        st.session_state["collection_df"] = None
    if "found_counts" not in st.session_state:
        st.session_state["found_counts"] = {}
    if "locations_index" not in st.session_state:
        st.session_state["locations_index"] = {}
#    if "ba_mapping" not in st.session_state:
#        st.session_state["ba_mapping"] = None
#    if "mapping_warnings" not in st.session_state:
#        st.session_state["mapping_warnings"] = {"missing_mappings": set(), "missing_images": set()}
    if "expanded_loc" not in st.session_state:
        st.session_state["expanded_loc"] = None
    if "merged_df" not in st.session_state:
        st.session_state["merged_df"] = None
    if "merged_source_hash" not in st.session_state:
        st.session_state["merged_source_hash"] = None
    if "start_processing" not in st.session_state:
        st.session_state["start_processing"] = False
    
    # Sets management session state
    if "sets_metadata" not in st.session_state:
        st.session_state["sets_metadata"] = None
    if "sets_inventories_cache" not in st.session_state:
        st.session_state["sets_inventories_cache"] = {}
    if "sets_data_loaded" not in st.session_state:
        st.session_state["sets_data_loaded"] = False

    # Progress management session state
    if "current_progress_filename" not in st.session_state:
        st.session_state["current_progress_filename"] = None
    if "loaded_progress_wanted_files" not in st.session_state:
        st.session_state["loaded_progress_wanted_files"] = None
    if "loaded_progress_found_counts" not in st.session_state:
        st.session_state["loaded_progress_found_counts"] = None
    if "loaded_progress_set_found_counts" not in st.session_state:
        st.session_state["loaded_progress_set_found_counts"] = None
    if "_session_restored_from_progress" not in st.session_state:
        st.session_state["_session_restored_from_progress"] = False

def short_key(*args) -> str:
    return md5("::".join(map(str, args)).encode("utf-8")).hexdigest()


def found_input_key(generation, part, color, location, row_idx) -> str:
    """Widget key for a found-count input, scoped to one pickup list.

    The generation changes whenever a new wanted list / progress is loaded,
    so stale widget values from the previous list can never re-sync into
    the new list's found counts (same part+colour+location+row would
    otherwise collide).
    """
    return short_key("found_input", generation, part, color, location, row_idx)