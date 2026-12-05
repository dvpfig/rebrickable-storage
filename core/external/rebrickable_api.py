"""
Rebrickable API client for fetching LEGO set inventories and metadata.

This module provides a client for interacting with the Rebrickable API v3,
including rate limiting, error handling, and retry logic.
"""

import threading
import time
import requests
from typing import Dict, List, Optional


# ---------------------------------------------------------------------------
# Process-wide rate limiting
# ---------------------------------------------------------------------------
# Rebrickable allows roughly 1 request per second per API key (bursts are
# tolerated, sustained higher rates lead to HTTP 429 and eventually to the key
# being blocked).  Several RebrickableAPI instances can be alive at the same
# time (one per image lookup, one per page, one per user session, worker
# threads...), so the pacing state must be shared per API key rather than per
# instance.
MIN_REQUEST_INTERVAL = 1.0          # seconds between two requests for one key
MAX_RETRY_AFTER = 600               # cap for a server supplied Retry-After

_limiter_lock = threading.Lock()
_last_request_at: Dict[str, float] = {}     # api_key -> monotonic timestamp
_blocked_until: Dict[str, float] = {}       # api_key -> monotonic timestamp


def rate_limit_remaining(api_key: str) -> int:
    """Seconds left before requests for ``api_key`` are allowed again after a 429."""
    with _limiter_lock:
        remaining = _blocked_until.get(api_key, 0) - time.monotonic()
    return max(0, int(remaining + 0.999))


class APIError(Exception):
    """Base exception for API errors."""
    pass


class RateLimitError(APIError):
    """Exception for rate limit errors."""
    pass


class RebrickableAPI:
    """Client for Rebrickable API v3."""
    
    BASE_URL = "https://rebrickable.com/api/v3"
    
    def __init__(self, api_key: str, timeout: int = 10):
        """
        Initialize API client.
        
        Args:
            api_key: Rebrickable API key
            timeout: Request timeout in seconds
        """
        self.api_key = api_key
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"key {api_key}"})
        
        # Pacing is shared by all instances using the same key (see module docs)
        self.min_request_interval = MIN_REQUEST_INTERVAL
        
    def validate_key(self) -> bool:
        """
        Validate API key by making a test request.
        
        Returns:
            True if key is valid, False otherwise
        """
        try:
            # Use a simple endpoint to test the key
            url = f"{self.BASE_URL}/lego/colors/"
            self._rate_limit()
            response = self.session.get(url, timeout=self.timeout, params={"page_size": 1})
            
            if response.status_code == 200:
                return True
            elif response.status_code == 401:
                return False
            else:
                # Other errors - treat as invalid for safety
                return False
                
        except requests.RequestException:
            # Network errors - can't validate, treat as invalid
            return False
    
    def get_set_parts(self, set_number: str, include_spares: bool = True) -> List[Dict]:
        """
        Get parts list for a LEGO set.
        
        Args:
            set_number: Set number (e.g., "31147-1")
            include_spares: Whether to include spare parts
            
        Returns:
            List of part dictionaries with keys:
                - part_num: Part number
                - color_id: Color ID
                - color_name: Color name
                - quantity: Quantity in set
                - is_spare: Whether this is a spare part
                
        Raises:
            APIError: If request fails
            RateLimitError: If rate limit exceeded
        """
        url = f"{self.BASE_URL}/lego/sets/{set_number}/parts/"
        
        all_parts = []
        page = 1
        
        while True:
            self._rate_limit()
            
            params = {
                "page": page,
                "page_size": 1000,  # Max page size
                "inc_part_details": 1,
            }
            
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
                data = self._handle_response(response)
                
                # Extract parts from response
                results = data.get("results", [])
                
                for item in results:
                    part_data = {
                        "part_num": item["part"]["part_num"],
                        "color_id": item["color"]["id"],
                        "color_name": item["color"]["name"],
                        "quantity": item["quantity"],
                        "is_spare": item.get("is_spare", False)
                    }
                    
                    # Filter spares if requested
                    if include_spares or not part_data["is_spare"]:
                        all_parts.append(part_data)
                
                # Check if there are more pages
                if data.get("next") is None:
                    break
                    
                page += 1
                
            except requests.RequestException as e:
                raise APIError(f"Network error fetching parts for set {set_number}: {str(e)}")
        
        return all_parts
    
    def get_set_info(self, set_number: str) -> Dict:
        """
        Get basic information about a set.
        
        Args:
            set_number: Set number (e.g., "31147-1")
        
        Returns:
            Dictionary with set_num, name, year, num_parts
            
        Raises:
            APIError: If request fails
            RateLimitError: If rate limit exceeded
        """
        url = f"{self.BASE_URL}/lego/sets/{set_number}/"
        
        self._rate_limit()
        
        try:
            response = self.session.get(url, timeout=self.timeout)
            data = self._handle_response(response)
            
            return {
                "set_num": data["set_num"],
                "name": data["name"],
                "year": data.get("year"),
                "num_parts": data.get("num_parts", 0)
            }
            
        except requests.RequestException as e:
            raise APIError(f"Network error fetching info for set {set_number}: {str(e)}")
    
    def get_part_info(self, part_num: str) -> Optional[Dict]:
        """
        Get information about a specific part including image URL.
        
        Args:
            part_num: Part number (e.g., "3001")
        
        Returns:
            Dictionary with part_num, name, part_img_url, or None if not found
            
        Raises:
            APIError: If request fails (except 404)
            RateLimitError: If rate limit exceeded (429)
        """
        url = f"{self.BASE_URL}/lego/parts/{part_num}/"
        
        self._rate_limit()
        
        try:
            response = self.session.get(url, timeout=self.timeout)
            
            # Handle 404 gracefully - part doesn't exist
            if response.status_code == 404:
                return None
            
            data = self._handle_response(response)
            
            return {
                "part_num": data["part_num"],
                "name": data.get("name", ""),
                "part_img_url": data.get("part_img_url", "")
            }
            
        except requests.RequestException as e:
            raise APIError(f"Network error fetching info for part {part_num}: {str(e)}")
    
    def _rate_limit(self) -> None:
        """
        Block until a request for this API key is allowed.

        Requests are serialised per key with at least ``min_request_interval``
        seconds between them, across threads and sessions.  After an HTTP 429
        every further request fails fast with RateLimitError until the
        Retry-After period has passed, so loops stop hammering the API.
        """
        key = self.api_key
        while True:
            with _limiter_lock:
                now = time.monotonic()
                blocked = _blocked_until.get(key, 0) - now
                if blocked > 0:
                    raise RateLimitError(
                        f"Rate limit active. Retry after {int(blocked + 0.999)} seconds."
                    )
                wait = _last_request_at.get(key, 0) + self.min_request_interval - now
                if wait <= 0:
                    _last_request_at[key] = now
                    return
            time.sleep(wait)

    def _register_rate_limit(self, retry_after: str) -> int:
        """Remember a 429 for this key and return the back-off in seconds."""
        try:
            seconds = int(float(retry_after))
        except (TypeError, ValueError):
            seconds = 60
        seconds = max(1, min(seconds, MAX_RETRY_AFTER))
        with _limiter_lock:
            _blocked_until[self.api_key] = time.monotonic() + seconds
        return seconds

    def _handle_response(self, response: requests.Response) -> Dict:
        """
        Handle API response and errors.
        
        Args:
            response: Response object from requests
            
        Returns:
            Parsed JSON data
        
        Raises:
            APIError: For 4xx/5xx errors
            RateLimitError: For 429 errors
        """
        if response.status_code == 200:
            return response.json()
        
        elif response.status_code == 429:
            # Rate limit exceeded
            seconds = self._register_rate_limit(response.headers.get("Retry-After", "60"))
            raise RateLimitError(f"Rate limit exceeded. Retry after {seconds} seconds.")
        
        elif response.status_code == 404:
            raise APIError(f"Resource not found (404): {response.url}")
        
        elif response.status_code == 401:
            raise APIError("Unauthorized (401): Invalid API key")
        
        elif response.status_code == 403:
            raise APIError("Forbidden (403): Access denied")
        
        elif 400 <= response.status_code < 500:
            raise APIError(f"Client error ({response.status_code}): {response.text[:200]}")
        
        elif 500 <= response.status_code < 600:
            raise APIError(f"Server error ({response.status_code})")
        
        else:
            raise APIError(f"Unexpected status code ({response.status_code})")
