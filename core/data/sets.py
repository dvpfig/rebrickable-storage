"""
Sets database manager for LEGO set collection management.

This module manages LEGO set collection data, inventory retrieval,
and part searching within owned sets.
"""

import json
import os
import re
import tempfile
import threading
import pandas as pd
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from datetime import datetime
from core.external.rebrickable_api import RebrickableAPI, APIError, RateLimitError

# Rebrickable set numbers look like "31147-1", "10294-1", "fig-012345-1",
# "6000-1", "llca8-1" ... Only letters, digits and dashes are allowed: the set
# number is used as a file name in the shared inventory cache.
SET_NUMBER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-]{0,39}$")


def normalize_set_number(set_number) -> str:
    """
    Normalise and validate a set number.

    A missing version suffix is added ("31147" -> "31147-1"), which is what
    Rebrickable expects.

    Raises:
        ValueError: if the set number contains characters other than letters,
                    digits and dashes.
    """
    value = str(set_number).strip()
    if not value or value.lower() == "nan":
        raise ValueError("Set number cannot be empty")
    if not SET_NUMBER_RE.match(value):
        raise ValueError(f"Invalid set number '{value[:40]}' (use letters, digits and '-', e.g. 31147-1)")
    if not re.search(r"-\d+$", value):
        value = f"{value}-1"
    return value


def _atomic_write_json(path: Path, data) -> None:
    """Write JSON to ``path`` atomically (temp file + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# One lock per metadata file, shared by every SetsManager instance in the
# process (each browser session builds its own manager). All
# read-modify-write cycles on collection_sets.json go through it, so two
# sessions of the same user cannot overwrite each other's changes.
_METADATA_LOCKS: Dict[str, threading.RLock] = {}
_METADATA_LOCKS_GUARD = threading.Lock()


def _metadata_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _METADATA_LOCKS_GUARD:
        return _METADATA_LOCKS.setdefault(key, threading.RLock())


class SetsManager:
    """Manages LEGO set collection and inventory data."""
    
    def __init__(self, user_data_dir: Path, global_cache_dir: Path, api_key: Optional[str] = None):
        """
        Initialize the sets manager.

        Args:
            user_data_dir: Path to user's data directory
            global_cache_dir: Path to global cache directory for set inventories
            api_key: Optional Rebrickable API key
        """
        self.user_data_dir = user_data_dir
        self.sets_dir = user_data_dir / "collection_sets"  # Changed from "sets" to "collection_sets"
        self.inventories_dir = global_cache_dir  # Use the path directly, it's already cache/set_inventories
        self.api_key = api_key
        self.sets_metadata_file = user_data_dir / "collection_sets.json"

        # Ensure directories exist
        self.sets_dir.mkdir(parents=True, exist_ok=True)
        self.inventories_dir.mkdir(parents=True, exist_ok=True)


    
    def load_sets_from_csv(self, csv_file, source_name: str) -> List[Dict]:
        """
        Parse and validate sets CSV file.
        
        Expected CSV format (case-insensitive):
        Set number,Quantity,Includes spares,Inventory ver
        31147-1,1,true,1
        
        Args:
            csv_file: Uploaded CSV file (Streamlit UploadedFile) or file path
            source_name: Name to identify this CSV source
            
        Returns:
            List of set dictionaries with metadata
            
        Raises:
            ValueError: If CSV format is invalid
        """
        try:
            # Read CSV file
            if hasattr(csv_file, 'read'):
                # Streamlit UploadedFile
                df = pd.read_csv(csv_file)
            else:
                # File path
                df = pd.read_csv(csv_file)
            
            # Normalize column names (strip whitespace and convert to lowercase for matching)
            df.columns = df.columns.str.strip()
            column_map_lower = {col.lower(): col for col in df.columns}
            
            # Define required columns with their variations
            required_fields = {
                "set_number": ["set number", "set_number", "setnumber"],
                "quantity": ["quantity", "qty"],
                "includes_spares": ["includes spares", "includes_spares", "includesspares"],
                "inventory_ver": ["inventory ver", "inventory_ver", "inventoryver", "inventory version"]
            }
            
            # Find actual column names (case-insensitive)
            actual_columns = {}
            missing_fields = []
            
            for field, variations in required_fields.items():
                found = False
                for variation in variations:
                    if variation.lower() in column_map_lower:
                        actual_columns[field] = column_map_lower[variation.lower()]
                        found = True
                        break
                if not found:
                    missing_fields.append(variations[0])  # Use first variation in error message
            
            if missing_fields:
                raise ValueError(
                    f"Invalid CSV format. Missing columns: {', '.join(missing_fields)}"
                )
            
            # Parse sets from dataframe
            sets = []
            invalid = []
            for _, row in df.iterrows():
                try:
                    set_number = normalize_set_number(row[actual_columns["set_number"]])
                except ValueError:
                    invalid.append(str(row[actual_columns["set_number"]])[:40])
                    continue
                set_data = {
                    "set_number": set_number,
                    "quantity": self._parse_int(row[actual_columns["quantity"]], 1),
                    "includes_spares": self._parse_bool(row[actual_columns["includes_spares"]]),
                    "inventory_version": self._parse_int(row[actual_columns["inventory_ver"]], 1),
                    "source_csv": source_name,
                    "date_added": datetime.now().isoformat(),
                    "inventory_fetched": False,
                    "inventory_fetch_date": None,
                    "set_name": None,
                    "part_count": 0
                }
                sets.append(set_data)
            
            if not sets:
                raise ValueError("CSV file contains no valid sets")
            if invalid:
                raise ValueError(
                    f"CSV contains {len(invalid)} invalid set number(s): {', '.join(invalid[:5])}"
                )
            
            return sets
            
        except ValueError:
            raise
        except pd.errors.EmptyDataError:
            raise ValueError("CSV file is empty")
        except pd.errors.ParserError as e:
            raise ValueError(f"CSV parsing error: {str(e)}")
        except KeyError as e:
            raise ValueError(f"Missing required column: {str(e)}")
        except Exception as e:
            raise ValueError(f"Error reading CSV file: {str(e)}")
    
    @staticmethod
    def _parse_int(value, default: int) -> int:
        """Parse an integer cell, falling back to ``default`` for blanks/garbage."""
        try:
            number = int(float(value))
            return number if number > 0 else default
        except (TypeError, ValueError):
            return default

    def _parse_bool(self, value) -> bool:
        """Parse boolean value from CSV (handles 'true', 'True', '1', etc.)."""
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in ('true', 'yes', '1', 't', 'y')
        return bool(value)

    @property
    def _lock(self) -> threading.RLock:
        return _metadata_lock(self.sets_metadata_file)

    def update_sets(self, mutator):
        """Load, mutate and save the sets list as one locked step.

        ``mutator(sets)`` edits the list in place and may return a result.
        Use this instead of load/save pairs: a list loaded earlier may be
        stale by the time it is saved (another session, or a long inventory
        fetch in between), and saving it would silently drop newer changes.
        """
        with self._lock:
            sets = self.load_sets_metadata()
            result = mutator(sets)
            self.save_sets_metadata(sets)
            return result

    def add_sets(self, new_sets: List[Dict]) -> Tuple[int, int]:
        """Add sets that are not already in the collection (locked).

        Returns (added, skipped_duplicates).
        """
        def _add(sets):
            existing = {s["set_number"] for s in sets}
            added = skipped = 0
            for s in new_sets:
                if s["set_number"] in existing:
                    skipped += 1
                    continue
                existing.add(s["set_number"])
                sets.append(s)
                added += 1
            return added, skipped
        return self.update_sets(_add)

    def save_sets_metadata(self, sets: List[Dict]) -> None:
        """
        Save sets metadata to collection_sets.json.
        
        Args:
            sets: List of set dictionaries to save
        """
        metadata = {
            "sets": sets,
            "version": "1.0",
            "last_updated": datetime.now().isoformat()
        }
        
        with self._lock:
            _atomic_write_json(self.sets_metadata_file, metadata)
    
    def load_sets_metadata(self) -> List[Dict]:
        """
        Load sets metadata from collection_sets.json.
        
        Returns:
            List of set dictionaries, or empty list if file doesn't exist
        """
        if not self.sets_metadata_file.exists():
            return []
        
        try:
            with open(self.sets_metadata_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data.get("sets", [])
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Keep the damaged file for manual recovery instead of silently
            # overwriting it with an empty collection on the next save.
            backup = self.sets_metadata_file.with_name(
                f"{self.sets_metadata_file.name}.corrupt-{datetime.now():%Y%m%d-%H%M%S}"
            )
            try:
                self.sets_metadata_file.rename(backup)
            except OSError:
                pass
            return []
        # OSError (permissions, transient IO) propagates: returning [] here
        # made the next save wipe the whole collection.

    def _inventory_file(self, set_number: str) -> Path:
        """Path of the shared cached inventory for ``set_number`` (validated)."""
        if not SET_NUMBER_RE.match(str(set_number)):
            raise ValueError(f"Invalid set number: {str(set_number)[:40]}")
        return self.inventories_dir / f"{set_number}.json"
    
    def add_manual_set(self, set_number: str) -> Dict:
        """
        Add a single set manually.
        
        Args:
            set_number: LEGO set number (e.g., "31147-1")
            
        Returns:
            Set metadata dictionary
            
        Raises:
            ValueError: If set number is invalid or duplicate
        """
        set_number = normalize_set_number(set_number)

        # Create set metadata
        set_data = {
            "set_number": set_number,
            "quantity": 1,
            "includes_spares": True,
            "inventory_version": 1,
            "source_csv": "Manual Entry",
            "date_added": datetime.now().isoformat(),
            "inventory_fetched": False,
            "inventory_fetch_date": None,
            "set_name": None,
            "part_count": 0
        }
        
        def _add(sets):
            if any(s["set_number"] == set_number for s in sets):
                raise ValueError(f"Set {set_number} is already in your collection")
            sets.append(set_data)
        self.update_sets(_add)
        return set_data
    
    def delete_set(self, set_number: str) -> None:
        """
        Remove a set from the user's collection.

        The inventory in the global cache is kept: it is shared with other
        users (and other source groups) and costs API calls to re-download.

        Args:
            set_number: Set number to delete
        """
        self.update_sets(lambda sets: sets.__setitem__(
            slice(None), [s for s in sets if s["set_number"] != set_number]))
    
    def delete_source_group(self, source_name: str) -> None:
        """
        Delete all sets from a specific CSV source.
        
        Args:
            source_name: Name of the source CSV to delete
        """
        # Shared inventory cache is kept
        self.update_sets(lambda sets: sets.__setitem__(
            slice(None), [s for s in sets if s["source_csv"] != source_name]))
    
    def get_sets_by_source(self) -> Dict[str, List[Dict]]:
        """
        Get sets grouped by their source CSV.
        
        Returns:
            Dictionary mapping source names to lists of sets
        """
        sets = self.load_sets_metadata()
        
        # Group by source
        grouped = {}
        for set_data in sets:
            source = set_data["source_csv"]
            if source not in grouped:
                grouped[source] = []
            grouped[source].append(set_data)
        
        return grouped
    
    @staticmethod
    def _apply_inventory_to_metadata(set_data: Dict, inventory: Dict) -> None:
        set_data["inventory_fetched"] = True
        set_data["inventory_fetch_date"] = inventory.get("fetch_date", "unknown")
        set_data["set_name"] = inventory.get("set_name", set_data["set_number"])
        set_data["part_count"] = inventory.get("total_parts", 0)

    def _get_inventory(self, set_number: str, api_client: Optional[RebrickableAPI]) -> Optional[Dict]:
        """
        Return the inventory of a set from the shared cache, downloading it
        from Rebrickable when it is not cached and an API client is given.

        Returns None when the set is not cached and no client is available.
        """
        cached = self.load_inventory(set_number)
        if cached is not None:
            return cached
        if api_client is None:
            return None

        set_info = api_client.get_set_info(set_number)
        parts = api_client.get_set_parts(set_number, include_spares=True)
        inventory = {
            "set_number": set_number,
            "set_name": set_info["name"],
            "fetch_date": datetime.now().isoformat(),
            "parts": parts,
            "total_parts": len(parts)
        }
        _atomic_write_json(self._inventory_file(set_number), inventory)
        return inventory

    def fetch_inventory(self, set_number: str, api_client: Optional[RebrickableAPI]) -> Optional[Dict]:
        """
        Fetch inventory for a single set (global cache first, then the API)
        and update the user's metadata.

        Raises:
            APIError: If API call fails (RateLimitError on HTTP 429)
        """
        inventory = self._get_inventory(set_number, api_client)
        if inventory is None:
            return None
        self._apply_inventory_locked(set_number, inventory)
        return inventory

    def _apply_inventory_locked(self, set_number: str, inventory: Dict) -> None:
        """Record a fetched inventory in the metadata, merging with the
        current file content instead of a possibly stale in-memory list."""
        def _apply(sets):
            for set_data in sets:
                if set_data["set_number"] == set_number:
                    self._apply_inventory_to_metadata(set_data, inventory)
        self.update_sets(_apply)

    def link_cached_inventories(self) -> int:
        """
        Mark sets whose inventory already exists in the shared cache as
        fetched. Needs no API key and makes no network calls.

        Returns:
            Number of sets that were linked.
        """
        def _link(sets):
            linked = 0
            for set_data in sets:
                if set_data.get("inventory_fetched"):
                    continue
                inventory = self.load_inventory(set_data["set_number"])
                if inventory is not None:
                    self._apply_inventory_to_metadata(set_data, inventory)
                    linked += 1
            return linked
        return self.update_sets(_link)

    def fetch_all_inventories(self, api_client: Optional[RebrickableAPI],
                             progress_callback=None, only=None) -> Dict:
        """
        Fetch inventories for all sets in collection (or only the set
        numbers in ``only``).

        Cached inventories are used first. Downloads are paced by the API
        client (about 1 request per second) and the loop stops at the first
        HTTP 429 so the API key does not get blocked.

        Args:
            api_client: Configured API client, or None to only link cached inventories
            progress_callback: Optional callback for progress updates
                             Called with (current_index, total_sets, set_number, status)
            only: Optional collection of set numbers to limit the run to

        Returns:
            Statistics dictionary with success/failure counts and errors.
            ``rate_limited`` is True when the loop was stopped by a 429.
        """
        sets = self.load_sets_metadata()
        only = set(only) if only is not None else None
        todo = [s for s in sets if only is None or s["set_number"] in only]

        stats = {
            "total_sets": len(todo),
            "successful": 0,
            "failed": 0,
            "skipped": 0,
            "from_cache": 0,
            "not_cached": 0,
            "rate_limited": False,
            "errors": []
        }

        for idx, set_data in enumerate(todo):
            set_number = set_data["set_number"]

            # Already linked and the shared file still exists
            if set_data.get("inventory_fetched", False) and self.load_inventory(set_number) is not None:
                stats["skipped"] += 1
                if progress_callback:
                    progress_callback(idx + 1, len(todo), set_number, "skipped (cached)")
                continue

            if progress_callback:
                progress_callback(idx + 1, len(todo), set_number, "fetching")

            try:
                was_cached = self.load_inventory(set_number) is not None
                inventory = self._get_inventory(set_number, api_client)
                if inventory is None:
                    stats["not_cached"] += 1
                    def _unlink(sets, n=set_number):
                        for sd in sets:
                            if sd["set_number"] == n:
                                sd["inventory_fetched"] = False
                    self.update_sets(_unlink)
                    if progress_callback:
                        progress_callback(idx + 1, len(todo), set_number, "not cached (no API key)")
                    continue

                # Merge into the current file: the fetch above can take
                # ~1s per set, and another session may have edited the
                # collection meanwhile - saving the stale list would drop it.
                self._apply_inventory_locked(set_number, inventory)
                stats["successful"] += 1
                if was_cached:
                    stats["from_cache"] += 1

                if progress_callback:
                    progress_callback(idx + 1, len(todo), set_number, "success")

            except RateLimitError as e:
                # Stop immediately - continuing would only produce more 429s
                stats["rate_limited"] = True
                stats["failed"] += 1
                stats["errors"].append(f"Set {set_number}: {str(e)} Stopped fetching remaining sets.")
                if progress_callback:
                    progress_callback(idx + 1, len(todo), set_number, f"rate limited: {str(e)}")
                break

            except APIError as e:
                error_msg = f"Set {set_number}: {str(e)}"
                stats["errors"].append(error_msg)
                stats["failed"] += 1

                if progress_callback:
                    progress_callback(idx + 1, len(todo), set_number, f"failed: {str(e)}")

            except Exception as e:
                error_msg = f"Set {set_number}: Unexpected error - {str(e)}"
                stats["errors"].append(error_msg)
                stats["failed"] += 1

                if progress_callback:
                    progress_callback(idx + 1, len(todo), set_number, f"error: {str(e)}")

        return stats

    def load_inventory(self, set_number: str) -> Optional[Dict]:
        """
        Load cached inventory for a set.
        
        Args:
            set_number: LEGO set number
            
        Returns:
            Inventory data dictionary or None if not cached
        """
        try:
            inventory_file = self._inventory_file(set_number)
        except ValueError:
            return None

        if not inventory_file.exists():
            return None
        
        try:
            with open(inventory_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            # If file is corrupted, return None
            return None
    
    def load_all_inventories(self) -> Dict[str, Dict]:
        """
        Load all cached inventories for sets in the collection.
        
        Returns:
            Dictionary mapping set numbers to inventory data
        """
        inventories = {}
        sets = self.load_sets_metadata()
        
        for set_data in sets:
            if set_data.get("inventory_fetched", False):
                set_number = set_data["set_number"]
                inventory = self.load_inventory(set_number)
                if inventory:
                    inventories[set_number] = inventory
        
        return inventories
    
    def load_into_session_state(self, session_state) -> None:
        """
        Load sets data into Streamlit session state for caching.
        
        This method loads sets metadata and inventories from disk into session state
        to avoid redundant file reads during the session.
        
        Args:
            session_state: Streamlit session state object
        """
        # Link inventories other users already downloaded (no API calls)
        try:
            self.link_cached_inventories()
        except OSError:
            pass

        # Load sets metadata
        session_state["sets_metadata"] = self.load_sets_metadata()
        
        # Load all inventories
        session_state["sets_inventories_cache"] = self.load_all_inventories()
        
        # Mark as loaded
        session_state["sets_data_loaded"] = True
    
    def save_to_session_state(self, session_state) -> None:
        """
        Save current sets data to session state.
        
        This method updates session state with the latest sets metadata and inventories.
        Call this after any modification to sets data (add, delete, fetch inventory).
        
        Args:
            session_state: Streamlit session state object
        """
        # Reload metadata from disk
        session_state["sets_metadata"] = self.load_sets_metadata()
        
        # Reload inventories from disk
        session_state["sets_inventories_cache"] = self.load_all_inventories()

    def search_parts(self, part_color_pairs: List[Tuple[str, str]], 
                    selected_sets: Optional[List[str]] = None,
                    inventories_cache: Optional[Dict[str, Dict]] = None) -> Dict[Tuple[str, str], List[Dict]]:
        """
        Search for specific part/color combinations in set inventories.
        
        This method searches through cached set inventories to find matching parts
        with specific colors. Only exact part number + color matches are returned.
        
        Args:
            part_color_pairs: List of (part_number, color) tuples to search for.
                            Color can be either color name (str) or color ID (int).
            selected_sets: Optional list of set numbers to search in.
                         If None, searches all sets with fetched inventories.
            inventories_cache: Optional pre-loaded inventories cache from session state.
                             If None, will load from disk.
            
        Returns:
            Dictionary mapping (part_number, color_name) tuples to lists of location dictionaries.
            Each location dictionary contains:
                - location: Formatted as "Set {set_number} - {set_name}"
                - quantity: Quantity available in that set
                - set_number: The set number
                - set_name: The set name
                - is_spare: Whether this is a spare part
        
        Example:
            {
                ("3001", "White"): [
                    {
                        "location": "Set 31147-1 - Retro Camera",
                        "quantity": 4,
                        "set_number": "31147-1",
                        "set_name": "Retro Camera",
                        "is_spare": False
                    }
                ]
            }
        """
        # Load sets metadata to determine which sets to search
        all_sets = self.load_sets_metadata()
        
        # Filter to only sets with fetched inventories
        sets_to_search = [
            s for s in all_sets 
            if s.get("inventory_fetched", False)
        ]
        
        # Further filter by selected_sets if provided
        if selected_sets is not None:
            sets_to_search = [
                s for s in sets_to_search 
                if s["set_number"] in selected_sets
            ]
        
        # Build results dictionary
        results = {}
        
        # Convert part_color_pairs to set for O(1) lookup
        # Normalize colors to strings for comparison
        search_set = set()
        for part_num, color in part_color_pairs:
            search_set.add((str(part_num), str(color)))
        
        # Search through each set's inventory
        for set_data in sets_to_search:
            set_number = set_data["set_number"]
            set_name = set_data.get("set_name") or set_number
            copies = max(1, int(set_data.get("quantity", 1) or 1))
            include_spares = set_data.get("includes_spares", True)
            
            # Load inventory from cache or disk
            if inventories_cache and set_number in inventories_cache:
                inventory = inventories_cache[set_number]
            else:
                inventory = self.load_inventory(set_number)
            
            if not inventory:
                continue
            
            # Search for matching parts in this set
            for part in inventory.get("parts", []):
                part_num = str(part.get("part_num", ""))
                color_name = str(part.get("color_name", "Unknown"))
                
                # Check if this part/color combination is in our search list
                if (part_num, color_name) not in search_set:
                    continue
                
                # Extract part details (owned copies of the set multiply the count)
                is_spare = part.get("is_spare", False)
                if is_spare and not include_spares:
                    continue
                quantity = int(part.get("quantity", 0)) * copies
                
                # Create key tuple
                key = (part_num, color_name)
                
                # Create location entry
                location_entry = {
                    "location": f"Set {set_number} - {set_name}",
                    "quantity": quantity,
                    "set_number": set_number,
                    "set_name": set_name,
                    "is_spare": is_spare
                }
                
                # Add to results
                if key not in results:
                    results[key] = []
                results[key].append(location_entry)
        
        return results
