# core/infrastructure/paths.py
import re
import streamlit as st
from pathlib import Path
import os


def _dir_from_env(var: str, default: Path) -> Path:
    """Optional absolute/relative directory override from the environment."""
    value = os.getenv(var, "").strip()
    return Path(value).expanduser().resolve() if value else default


def safe_filename(name: str, default: str = "upload.csv") -> str:
    """
    Reduce a user supplied file name to a safe base name.

    Directory components are dropped ("../../x.csv" -> "x.csv"), characters
    outside letters/digits/space/._-()[] are replaced and leading dots are
    removed so uploads can never escape the user's folder or create hidden
    files.
    """
    base = Path(str(name).replace("\\", "/")).name
    base = re.sub(r"[^\w .\-()\[\]]", "_", base).strip().lstrip(".")
    return base[:120] or default


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically: temp file in the same
    directory, fsync, then rename over the target. A crash or concurrent
    reader never sees a truncated file - the previous content stays until
    the new content is complete. Zero-byte cache files were previously
    trusted as valid images/labels forever.
    """
    import tempfile
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    atomic_write_bytes(path, text.encode(encoding))


def file_mtime_ns(path) -> int:
    """Modification time for cache keys: 0 when the file does not exist.

    Path-keyed caches never notice a file being replaced in place (admin
    sync rewriting the mapping, colours re-download); including the mtime
    in the key makes the new content visible without a restart.
    """
    try:
        return Path(path).stat().st_mtime_ns if path else 0
    except OSError:
        return 0


def contained_path(base: Path, *parts: str):
    """Join ``parts`` under ``base``, or return None if the result escapes.

    The containment check for any path built from user-supplied names (part
    numbers from CSVs, progress file names, zip entry names): absolute
    parts, ``..`` segments and symlinks pointing outside all return None
    instead of a path outside ``base``.
    """
    base_resolved = Path(base).resolve()
    candidate = base_resolved.joinpath(*(str(part) for part in parts)).resolve()
    return candidate if candidate.is_relative_to(base_resolved) else None

class Paths:
    """
    Centralized path management for the application.
    
    Handles all file system paths including cache directories, user data,
    and resource files. Ensures cross-platform compatibility.
    """
    def __init__(self):
        """Initialize all application paths and create necessary directories."""
        try:
            # Go up 2 levels: core/infrastructure/paths.py -> core/ -> root/
            self.root = Path(__file__).resolve().parents[2]
        except NameError:
            self.root = Path(os.getcwd()).resolve()

        # Data folders (overridable for custom deployments)
        self.global_cache_dir = _dir_from_env("RBS_CACHE_DIR", self.root / "cache")
        self.cache_images = self.global_cache_dir / "images"
        self.cache_images_rb = self.global_cache_dir / "images_rb"
        self.cache_labels = self.global_cache_dir / "labels"
        self.cache_set_inventories = self.global_cache_dir / "set_inventories"
        self.resources_dir = _dir_from_env("RBS_RESOURCES_DIR", self.root / "resources")
        self.user_data_dir = _dir_from_env("RBS_USER_DATA_DIR", self.root / "user_data")

        self._mapping_checked_at = 0.0
        self._mapping_path = None

        self.colors_path = self.resources_dir / "colors.csv"

        # Auto-download colors.csv from Rebrickable if not present
        if not self.colors_path.exists():
            from core.data.colors import ensure_colors_csv
            if not ensure_colors_csv(self.colors_path):
                st.warning(
                    "⚠️ Could not download colors.csv from Rebrickable. "
                    "Color information will be unavailable until the file is downloaded. "
                    "Use 'My Account' → Rebrickable Colors Database to retry."
                )

        for d in [self.global_cache_dir, self.cache_images, self.cache_images_rb, self.cache_labels, self.cache_set_inventories, self.resources_dir, self.user_data_dir]:
            d.mkdir(parents=True, exist_ok=True)
    
    def get_user_uploaded_images_dir(self, username: str) -> Path:
        """
        Get the user-specific uploaded images directory.
        
        Args:
            username: Username for the directory
            
        Returns:
            Path: Path to user's uploaded images directory
        """
        user_images_dir = self.user_data_dir / username / "images_uploaded"
        user_images_dir.mkdir(parents=True, exist_ok=True)
        return user_images_dir
    
    
    def get_user_collection_parts_dir(self, username: str) -> Path:
        """
        Get the user-specific collection parts directory.
        
        Args:
            username: Username for the directory
            
        Returns:
            Path: Path to user's collection parts directory
        """
        collection_parts_dir = self.user_data_dir / username / "collection_parts"
        collection_parts_dir.mkdir(parents=True, exist_ok=True)
        return collection_parts_dir

    def get_user_collection_sets_dir(self, username: str) -> Path:
        """
        Get the user-specific collection sets directory.
        
        Args:
            username: Username for the directory
            
        Returns:
            Path: Path to user's collection sets directory
        """
        collection_sets_dir = self.user_data_dir / username / "collection_sets"
        collection_sets_dir.mkdir(parents=True, exist_ok=True)
        return collection_sets_dir

    def get_user_progress_dir(self, username: str) -> Path:
        """
        Get the user-specific progress directory.
        Creates the directory if it doesn't exist.

        Args:
            username: Username for the directory

        Returns:
            Path: Path to user's progress directory (user_data/{username}/progress/)
        """
        progress_dir = self.user_data_dir / username / "progress"
        progress_dir.mkdir(parents=True, exist_ok=True)
        return progress_dir


    @property
    def mapping_path(self):
        """
        Latest ``base_part_mapping_YYYY-MM-DD.xlsx`` (or None). Re-checked at
        most every 30 s, so a BrickArchitect sync done in one session is
        picked up by all other sessions too.
        """
        import time
        now = time.monotonic()
        if self._mapping_path is None or now - self._mapping_checked_at > 30:
            from core.external.ba_part_mappings import find_latest_mapping_file
            self._mapping_path = find_latest_mapping_file(self.resources_dir)
            self._mapping_checked_at = now
        return self._mapping_path

    @property
    def has_mapping(self) -> bool:
        """Check if a valid mapping file is available."""
        return self.mapping_path is not None


def show_missing_mapping_error(stop: bool = True):
    """
    Display a user-friendly error when no mapping file is found,
    with a navigation link to the page where it can be created.
    
    Args:
        stop: If True, call st.stop() after displaying the error.
    """
    st.error("❌ **No mapping file found!**")
    st.warning(
        "⚠️ No BA vs RB mapping file was found in the resources directory. "
        "Please create one by going to **My Account** and using "
        "**'🔄 Sync latest Parts from BrickArchitect' → 'Get full list of BA parts'**."
    )
    st.page_link(
        "app_pages/3_My_Account.py",
        label="👤 Go to My Account",
        icon="➡️",
    )
    st.info(
        "💡 The mapping file should be named in the format: "
        "`base_part_mapping_YYYY-MM-DD.xlsx`"
    )
    if stop:
        st.stop()

def init_paths() -> Paths:
    """
    Initialize and return the Paths object.
    Caches the instance in session state to avoid redundant directory scanning
    and mkdir calls across reruns and pages.
    
    Returns:
        Paths: Configured Paths instance
    """
    try:
        # Cache in session state to avoid re-creating on every rerun
        if "_paths_instance" not in st.session_state:
            st.session_state["_paths_instance"] = Paths()
        return st.session_state["_paths_instance"]
    except Exception:
        # Fallback if session state is unavailable (e.g., during testing)
        return Paths()


def save_uploadedfiles(uploadedfiles_list, user_collection_dir: Path) -> list:
    """
    Save uploaded files to the user's collection directory.

    File names are sanitised; an existing file with the same name is
    replaced (this is how a parts list is updated).

    Returns:
        List of saved file names.
    """
    saved = []
    user_collection_dir.mkdir(parents=True, exist_ok=True)
    for uploadedfile in uploadedfiles_list or []:
        name = safe_filename(uploadedfile.name)
        target = (user_collection_dir / name).resolve()
        if target.parent != user_collection_dir.resolve():
            continue
        atomic_write_bytes(target, bytes(uploadedfile.getbuffer()))
        saved.append(name)
    return saved


def clear_collection_caches() -> None:
    """Clear only the caches that depend on the user's collection files."""
    from core.data import preprocess
    for fn in (preprocess.load_collection_files, preprocess._get_collection_parts_cached):
        try:
            fn.clear()
        except Exception:
            pass


def _delete_file(csv_file: Path) -> bool:
    try:
        os.remove(csv_file)
        return True
    except PermissionError:
        # On Windows, cached file handles may hold the file open.
        import gc
        gc.collect()
        try:
            os.remove(csv_file)
            return True
        except PermissionError:
            return False
    except FileNotFoundError:
        return True


@st.dialog("🗑️ Delete collection files")
def _confirm_delete_collection_files(paths_to_delete):
    st.markdown(f"Delete **{len(paths_to_delete)}** parts list file(s)? This cannot be undone.")
    for p in paths_to_delete:
        st.caption(f"• {Path(p).name}")
    c1, c2 = st.columns(2)
    if c1.button("Delete", type="primary", width="stretch"):
        failed = [Path(p).name for p in paths_to_delete if not _delete_file(Path(p))]
        clear_collection_caches()
        # Pickup lists built from the old collection are outdated
        st.session_state["collection_df"] = None
        st.session_state.pop("collection_files_selected", None)
        from ui.feedback import flash
        if failed:
            flash(f"Could not delete: {', '.join(failed)} (file in use, reload and retry)", "error")
        else:
            flash(f"Deleted {len(paths_to_delete)} file(s).")
        st.rerun()
    if c2.button("Cancel", width="stretch"):
        st.rerun()


def manage_default_collection(user_collection_dir: Path):
    """
    List the user's collection CSV files (name, size, date) and allow
    deleting a selection after confirmation.
    """
    from datetime import datetime
    files = sorted(user_collection_dir.glob("*.csv"))
    if not files:
        st.info("📭 No parts lists uploaded yet.")
        return

    labels = {}
    for f in files:
        stat = f.stat()
        labels[str(f)] = (
            f"{f.name}  ·  {stat.st_size / 1024:.0f} KB  ·  "
            f"{datetime.fromtimestamp(stat.st_mtime):%Y-%m-%d}"
        )
    selected = st.multiselect(
        "Select files to delete",
        options=list(labels.keys()),
        format_func=lambda k: labels[k],
        key="collection_files_to_delete",
        placeholder="Choose files…",
        wrap=True,
    )
    if st.button(f"🗑️ Delete selected ({len(selected)})", disabled=not selected, key="delete_collection_files"):
        _confirm_delete_collection_files(selected)
