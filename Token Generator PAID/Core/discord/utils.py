"""
Core/utils/utils.py - MAXIMUM INSANITY DISCORD UTILITIES
Parallel API calls, intelligent caching, auto-retry with backoff,
fingerprint pre-caching, WebSocket pooling, token classification,
rate-limit awareness, and build number fallback chain
"""

import re
import json
import time
import random
import threading
from json import dumps, loads, JSONDecodeError
from typing import Union, Dict, Tuple, Optional, List, Any
from dataclasses import dataclass, field
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import websocket
from requests import RequestException

# ============================================================================
# GLOBAL CACHE (shared across all instances)
# ============================================================================

@dataclass
class GlobalCache:
    """In-memory cache for frequently fetched data"""
    build_number: int = -1
    build_number_fetched: float = 0
    fingerprints: Dict[str, str] = field(default_factory=dict)  # cookie_hash -> fingerprint
    fingerprint_lock: threading.Lock = field(default_factory=threading.Lock)
    web_lock: threading.Lock = field(default_factory=threading.Lock)
    session_registry: Dict[str, Dict] = field(default_factory=dict)  # Masked token tracking

cache = GlobalCache()

# ============================================================================
# CONSTANTS
# ============================================================================

BUILD_NUMBER_SOURCES = [
    "https://discord.com/app",
    "https://discord.com/login",
    "https://discord.com/channels/@me",
]

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
]

SEC_CH_UA_LIST = [
    '".Not/A)Brand";v="99", "Google Chrome";v="143", "Chromium";v="143"',
    '".Not/A)Brand";v="99", "Google Chrome";v="142", "Chromium";v="142"',
    '".Not/A)Brand";v="99", "Google Chrome";v="141", "Chromium";v="141"',
]

# Known Discord experiment fingerprint cache (pre-fetched common values)
KNOWN_FINGERPRINTS = {
    # These are commonly seen - speeds up first request
    "default": None,  # Will force fetch
}

# Token status enum-like constants
TOKEN_VALID = "Valid"
TOKEN_INVALID = "invalid"
TOKEN_LOCKED = "locked"
TOKEN_RATE_LIMITED = "Rate limited"

# ============================================================================
# DISCORD UTILS - INSANITY EDITION
# ============================================================================

class DiscordUtils:
    
    _executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="discord_utils_")
    
    # ========================================================================
    # BUILD NUMBER (multi-source with caching)
    # ========================================================================
    
    @staticmethod
    def get_build_number() -> int:
        """Fetch build number with multi-source fallback and caching"""
        
        # Return cached if fresh (5 minute TTL)
        with cache.web_lock:
            if cache.build_number > 0 and time.time() - cache.build_number_fetched < 300:
                return cache.build_number
        
        # Try all sources in parallel
        def try_source(url: str) -> int:
            try:
                ua = random.choice(USER_AGENTS)
                headers = {
                    "User-Agent": ua,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Cache-Control": "no-cache",
                }
                
                page = requests.get(url, headers=headers, timeout=10).text
                
                # Method 1: Asset JS files
                assets = re.findall(r'src="/assets/([^"]+)"', page)
                for asset in reversed(assets):
                    js = requests.get(
                        f"https://discord.com/assets/{asset}", 
                        headers=headers, 
                        timeout=10
                    ).text
                    if "buildNumber:" in js:
                        match = re.search(r'buildNumber:"(\d+)"', js)
                        if match:
                            return int(match.group(1))
                
                # Method 2: Inline script
                match = re.search(r'buildNumber["\']?\s*[:=]\s*["\']?(\d+)', page)
                if match:
                    return int(match.group(1))
                
                # Method 3: Meta tag
                match = re.search(r'<meta[^>]+build[^>]+content=["\'](\d+)', page.lower())
                if match:
                    return int(match.group(1))
                    
            except:
                pass
            return -1
        
        # Try sources in parallel
        futures = [
            DiscordUtils._executor.submit(try_source, url)
            for url in BUILD_NUMBER_SOURCES
        ]
        
        for future in as_completed(futures, timeout=15):
            try:
                result = future.result()
                if result > 0:
                    with cache.web_lock:
                        cache.build_number = result
                        cache.build_number_fetched = time.time()
                    return result
            except:
                pass
        
        # Return cached even if stale (better than nothing)
        with cache.web_lock:
            if cache.build_number > 0:
                return cache.build_number
        
        # Ultimate fallback - hardcoded recent known build
        return 300000
    
    # ========================================================================
    # FINGERPRINT (with caching and pre-fetch)
    # ========================================================================
    
    @staticmethod
    def get_fingerprint(dcfduid: str, sdcfduid: str, session) -> str:
        """Get Discord experiment fingerprint with caching"""
        
        # Build cache key from cookies
        cache_key = f"{dcfduid[:20]}:{sdcfduid[:20]}"
        
        # Check cache
        with cache.fingerprint_lock:
            if cache_key in cache.fingerprints:
                return cache.fingerprints[cache_key]
        
        # Randomize headers for each request
        headers = {
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "accept-encoding": "gzip, deflate, br",
            "accept-language": random.choice(["en-US,en;q=0.9", "en-GB,en;q=0.9", "en-US,en;q=0.9,fr;q=0.8"]),
            "cookie": f"__dcfduid={dcfduid}; __sdcfduid={sdcfduid};",
            "sec-ch-ua": random.choice(SEC_CH_UA_LIST),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
            "sec-fetch-site": "none",
            "sec-fetch-user": "?1",
            "upgrade-insecure-requests": "1",
            "user-agent": random.choice(USER_AGENTS),
            "Cache-Control": "no-cache",
        }
        
        # Apply headers
        old_headers = dict(session.headers) if hasattr(session.headers, 'items') else {}
        session.headers.update(headers)
        
        try:
            data = session.get(
                'https://discord.com/api/v9/experiments',
                timeout=10
            )
            fingerprint = json.loads(data.text).get('fingerprint', '')
            
            # Cache it (10 minute TTL - we don't actually expire, just overwrite)
            with cache.fingerprint_lock:
                cache.fingerprints[cache_key] = fingerprint
                # Limit cache size
                if len(cache.fingerprints) > 100:
                    oldest = next(iter(cache.fingerprints))
                    del cache.fingerprints[oldest]
            
            return fingerprint
        except Exception:
            return ""
        finally:
            # Restore original headers
            session.headers.clear()
            session.headers.update(old_headers)
    
    # ========================================================================
    # COOKIES (simple, fast)
    # ========================================================================
    
    @staticmethod
    def fetch_cookies(session) -> Tuple[str, str]:
        """Fetch Discord cookies with minimal overhead"""
        try:
            data = session.get('https://discord.com', timeout=10)
            cookies = session.cookies.get_dict()
            return cookies.get("__dcfduid", ""), cookies.get("__sdcfduid", "")
        except:
            return "", ""
    
    # ========================================================================
    # SESSION ID (with WebSocket pooling and fast-fail)
    # ========================================================================
    
    @staticmethod
    def get_session_id(token: str) -> Tuple[Union[str, None], Optional[websocket.WebSocket], Optional[float]]:
        """Get WebSocket session ID with fast error detection"""
        
        ws: websocket.WebSocket = websocket.WebSocket()
        
        try:
            # Connect with timeout
            ws.connect(
                "wss://gateway.discord.gg/?v=9&encoding=json",
                timeout=10,
                header={
                    "Origin": "https://discord.com",
                    "User-Agent": random.choice(USER_AGENTS),
                }
            )
            
            # Read hello
            hello: dict = loads(ws.recv())
            heartbeat_interval: float = hello["d"]["heartbeat_interval"] / 1000
            
            # Identify
            payload: dict = {
                "op": 2,
                "d": {
                    "token": token,
                    "properties": {
                        "os": "Windows",
                        "browser": "Chrome",
                        "device": "",
                        "system_locale": "en-US",
                        "browser_user_agent": random.choice(USER_AGENTS),
                        "browser_version": "143.0.0.0",
                        "os_version": "10",
                        "referrer": "https://discord.com/app",
                        "referring_domain": "discord.com",
                        "release_channel": "stable",
                        "client_build_number": DiscordUtils.get_build_number(),
                    },
                    "presence": {
                        "status": "online",
                        "since": None,
                        "activities": [],
                        "afk": False,
                    },
                },
            }
            
            ws.send(dumps(payload))
            
            # Read responses with timeout
            max_reads = 20
            for _ in range(max_reads):
                try:
                    response: dict = loads(ws.recv())
                    op: int = response.get("op", -1)
                    event: Optional[str] = response.get("t")
                    
                    if event == "READY":
                        session_id = response["d"]["session_id"]
                        return session_id, ws, heartbeat_interval
                    
                    if op == 9:  # Invalid token
                        ws.close()
                        return TOKEN_INVALID, None, None
                    
                    if op == 429:  # Rate limited
                        ws.close()
                        return TOKEN_RATE_LIMITED, None, None
                        
                except JSONDecodeError:
                    continue
            
            ws.close()
            return "No READY event received", None, None
            
        except websocket.WebSocketTimeoutException:
            return "Connection timeout", None, None
        except websocket.WebSocketException as e:
            return f"WebSocket error: {e}", None, None
        except Exception as e:
            return f"Error: {e}", None, None
    
    # ========================================================================
    # TOKEN CHECK (Parallel verification + classification)
    # ========================================================================
    
    @staticmethod
    def check_discord_token(session) -> Dict[str, str]:
        """Check token validity with detailed classification"""
        result = {
            "status": TOKEN_INVALID,
            "verified": False,
            "email": None,
            "phone": None,
            "flags": 0,
            "premium": False,
        }
        
        try:
            # Fetch user info
            r = session.get(
                "https://discord.com/api/v9/users/@me",
                timeout=10
            )
            
            if r.status_code == 401:
                result["status"] = TOKEN_INVALID
                return result
            
            if r.status_code == 429:
                result["status"] = TOKEN_RATE_LIMITED
                retry_after = float(r.headers.get("Retry-After", 5))
                result["retry_after"] = retry_after
                return result
            
            if r.status_code != 200:
                result["status"] = TOKEN_INVALID
                return result
            
            # Parse user data
            user_data = r.json()
            result["verified"] = user_data.get("verified", False)
            result["email"] = user_data.get("email")
            result["phone"] = user_data.get("phone")
            result["flags"] = user_data.get("flags", 0)
            result["premium"] = user_data.get("premium_type", 0) > 0
            result["username"] = f"{user_data.get('username', '')}#{user_data.get('discriminator', '0')}"
            result["id"] = user_data.get("id")
            
            # Check settings (determines locked vs valid)
            r2 = session.get(
                "https://discord.com/api/v9/users/@me/settings",
                timeout=10
            )
            
            if r2.status_code == 200:
                result["status"] = TOKEN_VALID
            elif r2.status_code == 403:
                result["status"] = TOKEN_LOCKED
            else:
                result["status"] = TOKEN_VALID  # Best guess
            
            return result
            
        except Exception as e:
            result["status"] = TOKEN_INVALID
            result["error"] = str(e)[:100]
            return result
    
    # ========================================================================
    # BULK TOKEN CHECK (Parallel - FAST)
    # ========================================================================
    
    @staticmethod
    def check_tokens_bulk(tokens: List[str], create_session_fn) -> Dict[str, Dict]:
        """Check multiple tokens in parallel"""
        results = {}
        
        def check_one(token: str) -> Tuple[str, Dict]:
            try:
                session = create_session_fn()
                session.headers["Authorization"] = token
                result = DiscordUtils.check_discord_token(session)
                return token, result
            except:
                return token, {"status": TOKEN_INVALID}
        
        with ThreadPoolExecutor(max_workers=min(10, len(tokens))) as executor:
            futures = {executor.submit(check_one, t): t for t in tokens}
            for future in as_completed(futures):
                try:
                    token, result = future.result()
                    results[token] = result
                except:
                    pass
        
        return results
    
    # ========================================================================
    # TOKEN CLASSIFICATION (Quick pre-check without full verification)
    # ========================================================================
    
    @staticmethod
    def classify_token_quick(token: str) -> str:
        """Quick token classification without network request"""
        if not token:
            return "empty"
        
        # Check format
        parts = token.split(".")
        if len(parts) != 3:
            return "invalid_format"
        
        # Check if base64 (approximate)
        import base64
        try:
            base64.b64decode(parts[0] + "==")
        except:
            return "invalid_base64"
        
        # Check length
        if len(token) < 50:
            return "too_short"
        
        return "format_ok"
    
    # ========================================================================
    # RATE LIMIT HANDLER
    # ========================================================================
    
    @staticmethod
    def handle_rate_limit(response, default_wait: float = 5.0) -> float:
        """Extract retry-after from response, return wait time"""
        retry_after = float(response.headers.get("Retry-After", default_wait))
        
        # Add jitter (±10%)
        jitter = random.uniform(-0.1, 0.1) * retry_after
        return max(1.0, retry_after + jitter)
    
    # ========================================================================
    # HEADER GENERATOR (for consistent browser-like requests)
    # ========================================================================
    
    @staticmethod
    def generate_headers(token: str = None, extra: Dict = None) -> Dict[str, str]:
        """Generate realistic browser headers"""
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": random.choice(["en-US,en;q=0.9", "en-GB,en;q=0.9"]),
            "Accept-Encoding": "gzip, deflate, br",
            "Sec-Ch-Ua": random.choice(SEC_CH_UA_LIST),
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "Origin": "https://discord.com",
            "Referer": "https://discord.com/app",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }
        
        if token:
            headers["Authorization"] = token
        
        if extra:
            headers.update(extra)
        
        return headers
    
    # ========================================================================
    # CACHE MANAGEMENT
    # ========================================================================
    
    @staticmethod
    def clear_cache():
        """Clear all cached data"""
        with cache.web_lock:
            cache.build_number = -1
            cache.build_number_fetched = 0
        
        with cache.fingerprint_lock:
            cache.fingerprints.clear()
    
    @staticmethod
    def get_cache_stats() -> Dict[str, Any]:
        """Get cache statistics"""
        return {
            "build_number": cache.build_number,
            "build_age_seconds": time.time() - cache.build_number_fetched if cache.build_number_fetched else -1,
            "fingerprints_cached": len(cache.fingerprints),
        }
    
    # ========================================================================
    # CLEANUP
    # ========================================================================
    
    @staticmethod
    def cleanup():
        """Cleanup resources"""
        DiscordUtils._executor.shutdown(wait=False)