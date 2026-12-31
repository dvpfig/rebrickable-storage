# core/images.py
import streamlit as st
import pandas as pd
import requests
from io import BytesIO
from pathlib import Path
from streamlit import cache_data
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Set, Optional
import logging
import threading
import time
from urllib.parse import urlparse

# Parts recently looked up on Rebrickable without result (process-wide, avoids
# repeating the same API call on every rerun of the pickup list)
_RB_ON_DEMAND_MISSES: Dict[str, float] = {}
_RB_MISS_TTL = 3600  # seconds

# Configuration
MAX_WORKERS = 10  # Thread pool size for parallel image fetching
TIMEOUT = 4  # HTTP request timeout in seconds

# Configure logging
from core.infrastructure.paths import atomic_write_bytes, atomic_write_text, contained_path

logger = logging.getLogger(__name__)


def _usable_cache_file(path) -> bool:
    """A cache file counts only if it has content: a zero-byte file left by
    an interrupted download must be treated as missing and refetched."""
    try:
        return path is not None and path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _part_image_path(directory: Path, part_id: str, ext: str = "png"):
    """Cache path for a part image, or None if the part number (which comes
    from uploaded CSVs) would escape the cache directory."""
    return contained_path(directory, f"{part_id}.{ext}")
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

def _get_unavailable_images_file(user_data_dir: Path) -> Path:
    """
    Get the path to the user-specific unavailable images file.
    
    Args:
        user_data_dir: User-specific data directory
        
    Returns:
        Path to the unavailable images JSON file
    """
    return user_data_dir / "unavailable_images.json"

def _load_unavailable_images(user_data_dir: Path) -> Set[str]:
    """
    Load the set of unavailable images from file.
    
    Args:
        user_data_dir: User-specific data directory
        
    Returns:
        Set of part numbers marked as unavailable
    """
    import json
    
    file_path = _get_unavailable_images_file(user_data_dir)
    
    if file_path.exists():
        try:
            with open(file_path, 'r') as f:
                data = json.load(f)
                return set(data.get("unavailable_parts", []))
        except Exception as e:
            logger.warning(f"Failed to load unavailable images from {file_path}: {e}")
            return set()
    
    return set()

def _save_unavailable_images(unavailable_images: Set[str], user_data_dir: Path):
    """
    Save the set of unavailable images to file.
    
    Args:
        unavailable_images: Set of part numbers marked as unavailable
        user_data_dir: User-specific data directory
    """
    import json
    
    file_path = _get_unavailable_images_file(user_data_dir)
    
    try:
        # Ensure directory exists
        file_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Save as JSON
        atomic_write_text(file_path, json.dumps({
            "unavailable_parts": sorted(list(unavailable_images)),
            "last_updated": str(pd.Timestamp.now())
        }, indent=2))
    except Exception as e:
        logger.error(f"Failed to save unavailable images to {file_path}: {e}")

def _get_ba_unavailable_images_file(user_data_dir: Path) -> Path:
    """Get the path to the user-specific BA-unavailable images file."""
    return user_data_dir / "ba_unavailable_images.json"


def _load_ba_unavailable_images(user_data_dir: Path) -> Set[str]:
    """
    Load the set of BA-unavailable images from file.
    These are parts confirmed unavailable from BA cache, RB cache, user uploads, and BA site,
    but NOT yet checked via Rebrickable API.
    """
    import json

    if not user_data_dir:
        return set()

    file_path = _get_ba_unavailable_images_file(user_data_dir)
    if file_path.exists():
        try:
            with open(file_path, 'r') as f:
                data = json.load(f)
                return set(data.get("ba_unavailable_parts", []))
        except Exception as e:
            logger.warning(f"Failed to load BA-unavailable images from {file_path}: {e}")
            return set()
    return set()


def _save_ba_unavailable_images(ba_unavailable_images: Set[str], user_data_dir: Path):
    """Save the set of BA-unavailable images to file."""
    import json

    if not user_data_dir:
        return

    file_path = _get_ba_unavailable_images_file(user_data_dir)
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(file_path, json.dumps({
            "ba_unavailable_parts": sorted(list(ba_unavailable_images)),
            "last_updated": str(pd.Timestamp.now())
        }, indent=2))
    except Exception as e:
        logger.error(f"Failed to save BA-unavailable images to {file_path}: {e}")


def get_ba_unavailable_images_count(user_data_dir: Path) -> int:
    """Get the count of BA-unavailable images for a user."""
    return len(_load_ba_unavailable_images(user_data_dir))


def clear_ba_unavailable_images_cache(user_data_dir: Path) -> int:
    """Clear the BA-unavailable images cache. Returns the count of cleared entries."""
    ba_unavail = _load_ba_unavailable_images(user_data_dir)
    count = len(ba_unavail)
    if count > 0:
        _save_ba_unavailable_images(set(), user_data_dir)
    return count


def precompute_location_images(collection_df_serialized: bytes, ba_mapping: dict, cache_images_dir, user_uploaded_dir=None, progress_callback=None, cache_rb_dir=None, api_key=None, user_data_dir=None):
    df = pd.read_csv(BytesIO(collection_df_serialized))
    
    # Filter out rows with missing Location or Part
    df_clean = df[df["Location"].notna() & df["Part"].notna()].copy()
    
    if df_clean.empty:
        return {}, {}, {"ba_downloaded": 0, "rb_downloaded": 0, "rb_rate_limit_errors": 0, "rb_other_errors": 0}
    
    # Cleaning of white spaces
    df_clean["Part_cleaned"] = df_clean["Part"].astype(str).str.strip()
    
    # Vectorized mapping using ba_mapping (includes generalized rules)
    df_clean["Part_mapped"] = df_clean["Part_cleaned"].map(
        lambda x: ba_mapping.get(x, x)
    )
    
    # Build reverse mapping: BA part -> original RB part (for Rebrickable API fallback)
    ba_to_rb_map: Dict[str, str] = {}
    for _, row in df_clean.iterrows():
        rb_part = row["Part_cleaned"]
        ba_part = row["Part_mapped"]
        # Keep the original RB part number for API calls
        if ba_part not in ba_to_rb_map:
            ba_to_rb_map[ba_part] = rb_part
    
    # Group by Location and collect unique mapped part IDs per location
    location_parts: Dict[str, Set[str]] = {}
    for location, group in df_clean.groupby("Location"):
        unique_ids = set(group["Part_mapped"].dropna().unique())
        if unique_ids:
            location_parts[location] = unique_ids
    
    # Collect all unique part IDs across all locations for batch processing
    all_unique_ids = set()
    for part_ids in location_parts.values():
        all_unique_ids.update(part_ids)

    # Batch fetch all images in parallel (BA download + cache lookup only, no Rebrickable API)
    # We intentionally do NOT pass api_key here to avoid hitting Rebrickable API limits
    # during pre-fetch. RB images already in cache will still be used (cache_rb_dir is passed).
    # Users can fetch individual RB images on-demand from the pickup list UI.
    image_cache, stats = get_cached_images_batch(
        list(all_unique_ids), 
        cache_images_dir, 
        user_uploaded_dir=user_uploaded_dir,
        progress_callback=progress_callback,
        cache_rb_dir=cache_rb_dir,
        api_key=None,
        user_data_dir=user_data_dir,
        ba_to_rb_map=ba_to_rb_map
    )
    
    # Build part_num -> image_path mapping for quick lookup
    # Map original part numbers (before cleaning/mapping) to their image paths
    part_image_map: Dict[str, str] = {}
    total_parts = len(df_clean)
    current_part = 0
    
    for _, row in df_clean.iterrows():
        current_part += 1
        if progress_callback and current_part % 100 == 0:
            progress_callback(current_part, total_parts, f"Mapping part {current_part}", "Processing")
        
        original_part = str(row["Part"])
        mapped_part = row["Part_mapped"]
        
        if mapped_part in image_cache:
            part_image_map[original_part] = image_cache[mapped_part]
    
    # Build output dictionary with sorted image paths per location
    out = {}
    total_locations = len(location_parts)
    current_location = 0
    
    for location, part_ids in location_parts.items():
        current_location += 1
        if progress_callback:
            progress_callback(current_location, total_locations, location, "Building index")
        
        imgs = []
        for pid in sorted(part_ids):
            img_path = image_cache.get(pid)
            if img_path:
                imgs.append(img_path)
        out[location] = imgs
    
    return out, part_image_map, stats
    

# --- Fetch-storm protection -------------------------------------------------
# A rerun-heavy page can refetch hundreds of images; when a host is down or
# rate-limiting, every rerun would hammer it again. Per-host circuit
# breaker: after consecutive transient failures, requests pause for a
# cooldown that doubles on each reopening (60s -> 600s max). A definitive
# answer (200 or 404) resets it - the host is responding.
_BREAKER_THRESHOLD = 5
_BREAKER_BASE_COOLDOWN = 60.0
_BREAKER_MAX_COOLDOWN = 600.0
_breaker_lock = threading.Lock()
_breaker_state: Dict[str, dict] = {}


def _breaker_open(host: str) -> bool:
    with _breaker_lock:
        state = _breaker_state.get(host)
        return bool(state and time.monotonic() < state["open_until"])


def _breaker_record(host: str, responded: bool) -> None:
    with _breaker_lock:
        state = _breaker_state.setdefault(
            host, {"failures": 0, "open_until": 0.0,
                   "cooldown": _BREAKER_BASE_COOLDOWN})
        if responded:
            state.update(failures=0, open_until=0.0,
                         cooldown=_BREAKER_BASE_COOLDOWN)
            return
        state["failures"] += 1
        if state["failures"] >= _BREAKER_THRESHOLD:
            state["open_until"] = time.monotonic() + state["cooldown"]
            state["cooldown"] = min(state["cooldown"] * 2,
                                     _BREAKER_MAX_COOLDOWN)
            state["failures"] = 0
            logger.warning("Image fetch circuit breaker open for %s", host)


def _host_of(url: str) -> str:
    try:
        return urlparse(url).netloc or url
    except Exception:
        return url


def fetch_image_bytes_status(url: str, _session: Optional[requests.Session] = None):
    """Fetch image bytes, distinguishing a definitive 404 from a transient
    failure. Returns (data, status): status is "ok", "missing" (HTTP 404 -
    the image really is not there) or "error" (network/5xx/non-image -
    worth retrying later, must not be recorded as permanently unavailable).
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    host = _host_of(url)
    if _breaker_open(host):
        return None, "error"
    try:
        if _session:
            r = _session.get(url, headers=headers, timeout=TIMEOUT)
        else:
            r = requests.get(url, headers=headers, timeout=TIMEOUT)
    except Exception:
        _breaker_record(host, responded=False)
        return None, "error"
    if r.status_code == 404:
        _breaker_record(host, responded=True)
        return None, "missing"
    if r.status_code == 200 and r.content:
        content_type = (r.headers.get("Content-Type") or "").lower()
        if content_type and not content_type.startswith("image/"):
            _breaker_record(host, responded=False)
            return None, "error"  # e.g. an HTML error page with status 200
        _breaker_record(host, responded=True)
        return r.content, "ok"
    _breaker_record(host, responded=False)
    return None, "error"


def fetch_image_bytes(url: str, _session: Optional[requests.Session] = None):
    """
    Fetch image bytes from URL, optionally using a session for connection reuse.
    
    Note: Caching removed to ensure fresh fetches when images become available.
    The file-based cache in get_cached_images_batch handles caching instead.
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    host = _host_of(url)
    if _breaker_open(host):
        return None
    try:
        if _session:
            r = _session.get(url, headers=headers, timeout=TIMEOUT)
        else:
            r = requests.get(url, headers=headers, timeout=TIMEOUT)
        if r.status_code == 200 and r.content:
            _breaker_record(host, responded=True)
            return r.content
        _breaker_record(host, responded=r.status_code == 404)
    except Exception:
        _breaker_record(host, responded=False)
        return None
    return None



def _fetch_single_image(identifier: str, cache_dir: Path, session: Optional[requests.Session] = None, cache_rb_dir: Optional[Path] = None, api_key: Optional[str] = None, unavailable_images: Optional[Set[str]] = None, rb_part_num: Optional[str] = None, skip_ba: bool = False) -> tuple[str, str, str]:
    """
    Fetch a single image from URL and save to cache (thread-safe worker function).
    This function assumes the cache has already been checked.
    Returns (identifier, image_path, source) tuple.
    - source can be: "ba" (BrickArchitect), "rb" (Rebrickable), "rb_rate_limit", "rb_other_error", or "" (not found)

    Args:
        identifier: Part number identifier (BA part number for cache/BrickArchitect)
        cache_dir: Path to BrickArchitect cache directory
        session: Optional requests session for connection reuse
        cache_rb_dir: Optional path to Rebrickable cache directory
        api_key: Optional Rebrickable API key for fallback
        unavailable_images: Optional set to track unavailable images (passed from main thread)
        rb_part_num: Optional original RB part number (for Rebrickable API calls)
        skip_ba: If True, skip BrickArchitect download and go straight to Rebrickable API
    """
    # Check if this part is already marked as unavailable
    if unavailable_images is None:
        unavailable_images = set()

    # Use rb_part_num for display; fall back to identifier if not provided
    rb_display = rb_part_num if rb_part_num else identifier

    if identifier in unavailable_images:
        logger.debug(f"[BA:{identifier} RB:{rb_display}] Already marked as unavailable, skipping")
        return (identifier, "", "")

    local_png = _part_image_path(cache_dir, identifier)
    if local_png is None:
        logger.warning(f"Refusing unsafe part number for image cache: {identifier!r}")
        return (identifier, "", "")

    ba_missing = skip_ba  # BA-unavailable list means BA already confirmed 404
    # Try to fetch PNG from BrickArchitect URL (using BA part number) unless skip_ba is set
    if not skip_ba:
        from urllib.parse import quote
        url = f"https://brickarchitect.com/content/parts-large/{quote(identifier, safe='')}.png"
        logger.info(f"[BA:{identifier} RB:{rb_display}] Attempting BrickArchitect: {url}")
        data, ba_status = fetch_image_bytes_status(url, session)
        ba_missing = ba_status == "missing"
        if data:
            try:
                atomic_write_bytes(local_png, data)
                logger.info(f"[BA:{identifier} RB:{rb_display}] Successfully downloaded from BrickArchitect ({len(data)} bytes)")
                return (identifier, str(local_png), "ba")
            except Exception as e:
                logger.error(f"[BA:{identifier} RB:{rb_display}] Failed to save BrickArchitect image: {e}")
                pass
        else:
            logger.warning(f"[BA:{identifier} RB:{rb_display}] Failed to fetch from BrickArchitect")
    else:
        logger.info(f"[BA:{identifier} RB:{rb_display}] Skipping BrickArchitect (BA-unavailable), going straight to Rebrickable API")

    # Fallback to Rebrickable API if BrickArchitect failed
    if cache_rb_dir and api_key:
        try:
            from core.external.rebrickable_api import RebrickableAPI, APIError, RateLimitError

            # Initialize API client
            api_client = RebrickableAPI(api_key)

            # Use original RB part number for API call if provided, otherwise use BA part number
            api_part_num = rb_part_num if rb_part_num else identifier

            logger.info(f"[BA:{identifier} RB:{rb_display}] Attempting Rebrickable API with part: {api_part_num}")

            # Get part info including image URL
            part_info = api_client.get_part_info(api_part_num)

            # Part doesn't exist in Rebrickable (404) - mark as unavailable
            if part_info is None:
                logger.info(f"[BA:{identifier} RB:{rb_display}] Not found in Rebrickable (404) - marking as unavailable")
                unavailable_images.add(identifier)
                return (identifier, "", "")

            if part_info.get("part_img_url"):
                img_url = part_info["part_img_url"]
                logger.info(f"[BA:{identifier} RB:{rb_display}] Found in Rebrickable, image URL: {img_url}")

                # Fetch image from Rebrickable
                rb_data = fetch_image_bytes(img_url, session)
                if rb_data:
                    # Save to Rebrickable cache (using BA part number for consistency)
                    rb_png = _part_image_path(cache_rb_dir, identifier)
                    try:
                        atomic_write_bytes(rb_png, rb_data)
                        logger.info(f"[BA:{identifier} RB:{rb_display}] Successfully downloaded from Rebrickable (saved as {identifier}.png)")
                        return (identifier, str(rb_png), "rb")
                    except Exception as e:
                        logger.error(f"[BA:{identifier} RB:{rb_display}] Failed to save Rebrickable image: {e}")
                        pass
                else:
                    logger.warning(f"[BA:{identifier} RB:{rb_display}] Failed to download from Rebrickable image URL")
                    return (identifier, "", "rb_other_error")
            else:
                # Part exists but has no image URL - mark as unavailable
                logger.info(f"[BA:{identifier} RB:{rb_display}] Exists in Rebrickable but has no image URL - marking as unavailable")
                unavailable_images.add(identifier)
                return (identifier, "", "")

        except RateLimitError as e:
            # Rate limit error (429) - don't mark as unavailable, can retry
            logger.warning(f"[BA:{identifier} RB:{rb_display}] Rebrickable rate limit error (429): {e}")
            return (identifier, "", "rb_rate_limit")
        except APIError as e:
            # Other API errors (network, server errors) - can retry
            logger.warning(f"[BA:{identifier} RB:{rb_display}] Rebrickable API error: {e}")
            return (identifier, "", "rb_other_error")
        except Exception as e:
            # Unexpected error - transient until proven otherwise; do not
            # record it as permanently unavailable.
            logger.error(f"[BA:{identifier} RB:{rb_display}] Unexpected Rebrickable error: {e}")
            return (identifier, "", "rb_other_error")

    # No API key: only a definitive BA 404 may be recorded (as
    # BA-unavailable, to retry via Rebrickable later). A transient BA
    # failure records nothing.
    return (identifier, "", "no_rb_api" if ba_missing else "ba_error")


def get_cached_images_batch(part_ids: List[str], cache_dir: Path, max_workers: int = MAX_WORKERS, user_uploaded_dir: Optional[Path] = None, progress_callback=None, cache_rb_dir: Optional[Path] = None, api_key: Optional[str] = None, user_data_dir: Optional[Path] = None, ba_to_rb_map: Optional[Dict[str, str]] = None) -> tuple[Dict[str, str], Dict[str, int]]:
    """
    Batch fetch images for multiple part IDs in parallel.
    Returns a tuple of (image_dict, stats_dict).
    
    image_dict: mapping part_id -> image_path
    stats_dict: statistics with keys:
        - ba_downloaded: Count of images downloaded from BrickArchitect
        - rb_downloaded: Count of images downloaded from Rebrickable API
        - rb_rate_limit_errors: Count of Rebrickable API rate limit errors (429)
        - rb_other_errors: Count of other Rebrickable API errors (network, server, etc.)
    
    Priority order:
    1. BrickArchitect cache (cache/images/)
    2. Rebrickable cache (cache/images_rb/)
    3. User-uploaded images (user_data/{username}/images_uploaded/)
    4. Download from BrickArchitect
    5. Download from Rebrickable API (if API key available)
    
    Parts in the BA-unavailable list skip steps 1-4 and go directly to step 5
    (Rebrickable API) if an API key is available, otherwise they are skipped entirely.
    
    Args:
        part_ids: List of part identifiers to fetch images for (BA part numbers)
        cache_dir: Path to BrickArchitect image cache directory
        max_workers: Number of parallel workers for fetching
        user_uploaded_dir: Optional path to user-uploaded images directory
        progress_callback: Optional callback function(current, total, item, status) for progress reporting
        cache_rb_dir: Optional path to Rebrickable image cache directory
        api_key: Optional Rebrickable API key for fallback
        user_data_dir: Optional user-specific data directory for unavailable images tracking
        ba_to_rb_map: Optional mapping from BA part numbers to original RB part numbers (for API calls)
    """
    if not part_ids:
        return {}, {"ba_downloaded": 0, "rb_downloaded": 0, "rb_rate_limit_errors": 0, "rb_other_errors": 0}
    
    # Default to empty map if not provided
    if ba_to_rb_map is None:
        ba_to_rb_map = {}
    
    # Load unavailable images from file
    unavailable_images = _load_unavailable_images(user_data_dir)
    
    # Load BA-unavailable images (confirmed unavailable from caches + BA site, not yet checked via RB API)
    ba_unavailable_images = _load_ba_unavailable_images(user_data_dir)
    
    # Initialize statistics
    stats = {
        "ba_downloaded": 0,
        "rb_downloaded": 0,
        "rb_rate_limit_errors": 0,
        "rb_other_errors": 0,
        "no_rb_api": 0
    }
    
    total_parts = len(part_ids)
    
    # Pre-check file existence for all parts (batch file I/O check)
    if progress_callback:
        progress_callback(0, total_parts, "Checking cache", "Starting")
    
    file_cache: Dict[str, Optional[str]] = {}
    png_paths = {pid: p for pid in part_ids if (p := _part_image_path(cache_dir, pid))}
    
    # Also check Rebrickable cache if available
    rb_png_paths = {}
    if cache_rb_dir:
        rb_png_paths = {pid: p for pid in part_ids if (p := _part_image_path(cache_rb_dir, pid))}
    
    # Also check user-uploaded images if available
    user_png_paths = {}
    user_jpg_paths = {}
    if user_uploaded_dir and user_uploaded_dir.exists():
        user_png_paths = {pid: p for pid in part_ids if (p := _part_image_path(user_uploaded_dir, pid))}
        user_jpg_paths = {pid: p for pid in part_ids if (p := _part_image_path(user_uploaded_dir, pid, "jpg"))}
    
    # Batch check files in priority order
    for idx, pid in enumerate(part_ids):
        # Caches first: an image that appeared since (custom upload, sync,
        # another user) must win over a stale unavailable mark.

        # Priority 1: Check BrickArchitect cache
        if pid in png_paths and _usable_cache_file(png_paths[pid]):
            file_cache[pid] = str(png_paths[pid])
        # Priority 2: Check Rebrickable cache
        elif pid in rb_png_paths and _usable_cache_file(rb_png_paths[pid]):
            file_cache[pid] = str(rb_png_paths[pid])
        # Priority 3: Check user-uploaded images (PNG)
        elif pid in user_png_paths and _usable_cache_file(user_png_paths[pid]):
            file_cache[pid] = str(user_png_paths[pid])
        # Priority 3: Check user-uploaded images (JPG)
        elif pid in user_jpg_paths and _usable_cache_file(user_jpg_paths[pid]):
            file_cache[pid] = str(user_jpg_paths[pid])
            
        if progress_callback and (idx + 1) % 100 == 0:
            progress_callback(idx + 1, total_parts, f"Checked {idx + 1} files", "Checking cache")
    
    # Separate cached and uncached parts (excluding unavailable)
    cached_results = {pid: path for pid, path in file_cache.items() if path}
    for pid in cached_results:
        unavailable_images.discard(pid)
        ba_unavailable_images.discard(pid)
    uncached_parts = [pid for pid in part_ids if pid not in cached_results and pid not in unavailable_images and pid not in ba_unavailable_images]
    
    # BA-unavailable parts that have an API key go straight to RB API
    ba_unavail_with_api = [pid for pid in part_ids if pid in ba_unavailable_images and pid not in unavailable_images and pid not in cached_results and api_key]
    
    if progress_callback:
        unavailable_count = len([pid for pid in part_ids if pid in unavailable_images])
        ba_unavail_count = len([pid for pid in part_ids if pid in ba_unavailable_images and pid not in unavailable_images])
        status_msg = f"Found {len(cached_results)} cached"
        if unavailable_count > 0:
            status_msg += f", {unavailable_count} unavailable"
        if ba_unavail_count > 0:
            status_msg += f", {ba_unavail_count} BA-unavailable"
        progress_callback(len(cached_results), total_parts, status_msg, "Cache check complete")
    
    if not uncached_parts and not ba_unavail_with_api:
        _save_unavailable_images(unavailable_images, user_data_dir)
        _save_ba_unavailable_images(ba_unavailable_images, user_data_dir)
        return cached_results, stats
    
    # Fetch uncached images in parallel (Priority 4 & 5: Download from BA or RB)
    all_fetch_parts = len(uncached_parts) + len(ba_unavail_with_api)
    if progress_callback:
        progress_callback(len(cached_results), total_parts, f"Fetching {all_fetch_parts} images", "Downloading")
    
    # Create a session for connection reuse across requests
    session = requests.Session()
    results = cached_results.copy()
    completed_count = len(cached_results)
    
    # Track newly discovered BA-unavailable parts (failed BA but no API key)
    new_ba_unavailable = set()
    
    try:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # Submit normal fetch tasks (full pipeline: BA download -> RB API fallback)
            future_to_pid = {
                executor.submit(_fetch_single_image, pid, cache_dir, session, cache_rb_dir, api_key, unavailable_images, ba_to_rb_map.get(pid, pid)): pid
                for pid in uncached_parts
            }
            
            # Submit BA-unavailable parts with skip_ba=True (go straight to RB API)
            for pid in ba_unavail_with_api:
                future = executor.submit(_fetch_single_image, pid, cache_dir, session, cache_rb_dir, api_key, unavailable_images, ba_to_rb_map.get(pid, pid), True)
                future_to_pid[future] = pid
            
            # Collect results as they complete
            for future in as_completed(future_to_pid):
                pid, img_path, source = future.result()
                if img_path:
                    results[pid] = img_path
                    # If this part was BA-unavailable but now has an RB image, remove from BA-unavailable
                    if pid in ba_unavailable_images:
                        ba_unavailable_images.discard(pid)
                    # Track download source
                    if source == "ba":
                        stats["ba_downloaded"] += 1
                    elif source == "rb":
                        stats["rb_downloaded"] += 1
                elif source == "rb_rate_limit":
                    stats["rb_rate_limit_errors"] += 1
                elif source == "rb_other_error":
                    stats["rb_other_errors"] += 1
                elif source == "ba_error":
                    stats["rb_other_errors"] += 1
                elif source == "no_rb_api":
                    stats["no_rb_api"] += 1
                    # Part failed BA download and has no API key — mark as BA-unavailable
                    if pid not in ba_unavailable_images:
                        new_ba_unavailable.add(pid)
                    
                completed_count += 1
                
                # Report progress every 10 images or at the end
                if progress_callback and (completed_count % 10 == 0 or completed_count == total_parts):
                    progress_callback(completed_count, total_parts, f"Downloaded {completed_count - len(cached_results)}", "Downloading")
    finally:
        session.close()
        # Save updated unavailable images to file
        _save_unavailable_images(unavailable_images, user_data_dir)
        # Save updated BA-unavailable images to file
        if new_ba_unavailable:
            ba_unavailable_images.update(new_ba_unavailable)
        _save_ba_unavailable_images(ba_unavailable_images, user_data_dir)
    
    return results, stats

@cache_data(show_spinner=False)
def _fetch_images_for_parts(part_mapping_items: tuple, cache_images_dir, user_uploaded_dir=None, cache_rb_dir=None, api_key=None, user_data_dir=None):
    """
    Cached inner function that fetches images for pre-resolved part mappings.
    
    Args:
        part_mapping_items: Tuple of (original_part, mapped_part) pairs (hashable for caching)
        cache_images_dir: Path to image cache directory
        user_uploaded_dir: Optional path to user-uploaded images directory
        cache_rb_dir: Optional path to Rebrickable image cache directory
        api_key: Optional Rebrickable API key for fallback
        user_data_dir: Optional user-specific data directory for unavailable images tracking
    
    Returns:
        Tuple of (image_dict, stats_dict)
    """
    part_mapping = dict(part_mapping_items)
    
    # Build reverse mapping: mapped (BA) part -> original (RB) part for Rebrickable API calls
    ba_to_rb_map: Dict[str, str] = {}
    for original_part, mapped_part in part_mapping.items():
        if mapped_part not in ba_to_rb_map:
            ba_to_rb_map[mapped_part] = original_part
    
    # Batch fetch all images (including user-uploaded and Rebrickable fallback)
    unique_mapped_parts = list(set(part_mapping.values()))
    image_cache, stats = get_cached_images_batch(
        unique_mapped_parts, 
        cache_images_dir, 
        user_uploaded_dir=user_uploaded_dir,
        cache_rb_dir=cache_rb_dir,
        api_key=api_key,
        user_data_dir=user_data_dir,
        ba_to_rb_map=ba_to_rb_map
    )

    # Build final mapping from original part numbers to image paths
    result = {}
    for original_part, mapped_part in part_mapping.items():
        if mapped_part in image_cache:
            result[original_part] = image_cache[mapped_part]

    return result, stats


def fetch_wanted_part_images(merged_df_serialized: bytes, ba_mapping, cache_images_dir, user_uploaded_dir=None, cache_rb_dir=None, api_key=None, user_data_dir=None):
    """
    Fetch images for all wanted parts (including those not in collection).
    This complements precompute_location_images by handling "Not Found" parts.
    
    Part mapping is resolved here (uncached) to preserve EnhancedMapping logic,
    then delegates to a cached function for the expensive image fetching.

    Args:
        merged_df_serialized: Serialized merged dataframe with wanted parts
        ba_mapping: EnhancedMapping or dict mapping RB part numbers to BA part numbers
        cache_images_dir: Path to image cache directory
        user_uploaded_dir: Optional path to user-uploaded images directory
        cache_rb_dir: Optional path to Rebrickable image cache directory
        api_key: Optional Rebrickable API key for fallback
        user_data_dir: Optional user-specific data directory for unavailable images tracking

    Returns:
        Tuple of (image_dict, stats_dict)
        - image_dict: Dict mapping part_num -> image_path for all wanted parts
        - stats_dict: Statistics about downloads
    """
    df = pd.read_csv(BytesIO(merged_df_serialized))

    if df.empty or "Part" not in df.columns:
        return {}, {"ba_downloaded": 0, "rb_downloaded": 0, "rb_rate_limit_errors": 0, "rb_other_errors": 0}

    # Get all unique wanted parts
    wanted_parts = df["Part"].dropna().unique()

    # Clean and map part numbers (generalized rules applied via ba_mapping)
    # This runs uncached to preserve EnhancedMapping priority logic
    part_mapping = {}
    for part in wanted_parts:
        part_str = str(part).strip()
        part_mapped = ba_mapping.get(part_str, part_str)
        part_mapping[part_str] = part_mapped

    # Delegate to cached function with pre-resolved mappings
    args = (tuple(sorted(part_mapping.items())), cache_images_dir)
    kwargs = dict(
        user_uploaded_dir=user_uploaded_dir,
        cache_rb_dir=cache_rb_dir,
        api_key=api_key,
        user_data_dir=user_data_dir
    )
    result, stats = _fetch_images_for_parts(*args, **kwargs)
    if stats.get("rb_rate_limit_errors") or stats.get("rb_other_errors"):
        # Don't keep a result with temporary failures cached forever: the
        # next run retries (images already downloaded come from disk).
        try:
            _fetch_images_for_parts.clear(*args, **kwargs)
        except Exception:
            pass
    return result, stats



def save_user_uploaded_image(uploaded_file, part_num: str, user_uploaded_dir: Path) -> bool:
    """
    Save a user-uploaded image for a specific part number with security validation.
    
    Args:
        uploaded_file: Streamlit UploadedFile object
        part_num: Part number identifier
        user_uploaded_dir: Directory to save user-uploaded images
        
    Returns:
        True if saved successfully, False otherwise
    """
    try:
        from core.auth.security import validate_image_file
        
        # Validate image file (size and content)
        is_valid, error_msg = validate_image_file(uploaded_file, max_size_mb=1.0)
        if not is_valid:
            st.error(f"❌ {error_msg}")
            return False
        
        # Create directory if it doesn't exist
        user_uploaded_dir.mkdir(parents=True, exist_ok=True)
        
        # Determine file extension from uploaded file
        file_ext = uploaded_file.name.split('.')[-1].lower()
        
        # Normalize extension (jpeg -> jpg)
        if file_ext == 'jpeg':
            file_ext = 'jpg'
        
        if file_ext not in ("png", "jpg"):
            file_ext = "png"

        # Save file with part number as filename (no path separators)
        from core.infrastructure.paths import safe_filename
        save_path = user_uploaded_dir / safe_filename(f"{part_num}.{file_ext}")
        atomic_write_bytes(save_path, bytes(uploaded_file.getbuffer()))
        
        return True
    except Exception as e:
        st.error(f"❌ Error saving image: {e}")
        return False


def create_custom_images_zip(user_uploaded_dir: Path) -> BytesIO:
    """
    Create a ZIP file containing all user-uploaded custom images.
    
    Args:
        user_uploaded_dir: Directory containing user-uploaded images
        
    Returns:
        BytesIO object containing the ZIP file
    """
    import zipfile
    
    zip_buffer = BytesIO()
    
    if not user_uploaded_dir.exists():
        return zip_buffer
    
    # Get all image files
    image_files = list(user_uploaded_dir.glob("*.png")) + list(user_uploaded_dir.glob("*.jpg"))
    
    if not image_files:
        return zip_buffer
    
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for img_path in sorted(image_files):
            # Add file to zip with just the filename (no path)
            zip_file.write(img_path, arcname=img_path.name)
    
    zip_buffer.seek(0)
    return zip_buffer


def count_custom_images(user_uploaded_dir: Path) -> int:
    """
    Count the number of custom images uploaded by the user.
    
    Args:
        user_uploaded_dir: Directory containing user-uploaded images
        
    Returns:
        Number of custom images
    """
    if not user_uploaded_dir.exists():
        return 0
    
    png_files = list(user_uploaded_dir.glob("*.png"))
    jpg_files = list(user_uploaded_dir.glob("*.jpg"))
    
    return len(png_files) + len(jpg_files)


def upload_custom_images(uploaded_files, user_uploaded_dir: Path) -> dict:
    """
    Upload multiple custom images to user-specific directory with security validation.
    Overwrites existing images with the same name.

    Args:
        uploaded_files: List of uploaded file objects from Streamlit
        user_uploaded_dir: Directory to save uploaded images

    Returns:
        Dictionary with upload statistics:
        - total: Total number of images uploaded
        - new: Number of new images
        - overwritten: Number of overwritten images
        - failed: Number of failed uploads
    """
    if not uploaded_files:
        return {"total": 0, "new": 0, "overwritten": 0, "failed": 0}

    from core.auth.security import validate_image_file
    from core.infrastructure.paths import safe_filename
    
    # Ensure directory exists
    user_uploaded_dir.mkdir(parents=True, exist_ok=True)

    stats = {"total": 0, "new": 0, "overwritten": 0, "failed": 0}

    for uploaded_file in uploaded_files:
        # Validate image file
        is_valid, error_msg = validate_image_file(uploaded_file, max_size_mb=1.0)
        if not is_valid:
            st.warning(f"⚠️ Skipped {uploaded_file.name}: {error_msg}")
            stats["failed"] += 1
            continue
        
        # Normalised, safe file name (lookup expects lowercase .png / .jpg)
        name = safe_filename(uploaded_file.name, default="image.png")
        stem, _, ext = name.rpartition(".")
        ext = ext.lower()
        if ext == "jpeg":
            ext = "jpg"
        if not stem or ext not in ("png", "jpg"):
            st.warning(f"⚠️ Skipped {uploaded_file.name}: unsupported file name")
            stats["failed"] += 1
            continue
        target_path = user_uploaded_dir / f"{stem}.{ext}"
        is_overwrite = target_path.exists()

        try:
            # Save the file
            atomic_write_bytes(target_path, bytes(uploaded_file.getbuffer()))

            stats["total"] += 1
            if is_overwrite:
                stats["overwritten"] += 1
            else:
                stats["new"] += 1
        except Exception as e:
            st.warning(f"⚠️ Failed to save {uploaded_file.name}: {e}")
            stats["failed"] += 1

    return stats


def delete_all_custom_images(user_uploaded_dir: Path) -> int:
    """
    Delete all custom images from user-specific directory.

    Args:
        user_uploaded_dir: Directory containing user-uploaded images

    Returns:
        Number of images deleted
    """
    if not user_uploaded_dir.exists():
        return 0

    deleted_count = 0

    # Delete all PNG and JPG files
    for img_path in list(user_uploaded_dir.glob("*.png")) + list(user_uploaded_dir.glob("*.jpg")):
        try:
            img_path.unlink()
            deleted_count += 1
        except Exception:
            pass

    return deleted_count


def clear_unavailable_images_cache(user_data_dir: Path) -> int:
    """
    Clear the cache of parts marked as having unavailable images.
    This allows the system to retry fetching images for these parts.
    
    Args:
        user_data_dir: User-specific data directory
    
    Returns:
        Number of parts cleared from the unavailable cache
    """
    unavailable_images = _load_unavailable_images(user_data_dir)
    count = len(unavailable_images)
    
    # Delete the file
    file_path = _get_unavailable_images_file(user_data_dir)
    if file_path.exists():
        try:
            file_path.unlink()
        except Exception as e:
            logger.error(f"Failed to delete unavailable images file {file_path}: {e}")
    
    return count


def get_unavailable_images_count(user_data_dir: Path) -> int:
    """
    Get the count of parts currently marked as having unavailable images.
    
    Args:
        user_data_dir: User-specific data directory
    
    Returns:
        Number of parts in the unavailable cache
    """
    unavailable_images = _load_unavailable_images(user_data_dir)
    return len(unavailable_images)

def fetch_rb_image_on_demand(rb_part_num: str, cache_rb_dir: Path, api_key: Optional[str] = None) -> Optional[str]:
    """
    Fetch a Rebrickable image on demand for a specific part.

    Priority:
    1. Check cache/images_rb/ for cached image
    2. Fetch from Rebrickable API

    Args:
        rb_part_num: The RB part number (e.g., "3001pr0001")
        cache_rb_dir: Path to Rebrickable image cache directory
        api_key: Rebrickable API key

    Returns:
        Path string to the cached image, or None if not available
    """
    import time
    from core.infrastructure.paths import safe_filename

    # 1. Check cache first
    cached_png = cache_rb_dir / safe_filename(f"{rb_part_num}.png")
    if _usable_cache_file(cached_png):
        return str(cached_png)

    # 2. Fetch from Rebrickable API (unless recently found missing)
    if not api_key:
        return None
    missed_at = _RB_ON_DEMAND_MISSES.get(rb_part_num)
    if missed_at and time.time() - missed_at < _RB_MISS_TTL:
        return None

    try:
        from core.external.rebrickable_api import RebrickableAPI

        api_client = RebrickableAPI(api_key)
        part_info = api_client.get_part_info(rb_part_num)

        if part_info is None or not part_info.get("part_img_url"):
            # Definitive: no such part / no image - remember for the TTL.
            _RB_ON_DEMAND_MISSES[rb_part_num] = time.time()
            return None

        img_data = fetch_image_bytes(part_info["part_img_url"])
        if img_data:
            atomic_write_bytes(cached_png, img_data)
            _RB_ON_DEMAND_MISSES.pop(rb_part_num, None)
            return str(cached_png)
    except Exception as e:
        logger.warning(f"Failed to fetch RB image for {rb_part_num}: {e}")

    return None



