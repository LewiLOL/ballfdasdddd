"""
Core/discord/headers.py - MAXIMUM INSANITY HEADER BUILDER
Rotating fingerprints, multi-OS simulation, geo-variance,
request-specific header mutation, anti-bot detection evasion,
intelligent caching with TTL, and locale/timezone diversity
"""

import json
import time
import base64
import uuid
import random
import threading
from platform import system, release
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, field

from Core.discord.utils import DiscordUtils

# ============================================================================
# CONSTANTS (rotated for variety)
# ============================================================================

# Chrome version variations (realistic spread)
CHROME_VERSIONS = [118, 119, 120, 121, 122, 123, 124, 125, 141, 142, 143]

# Operating system signatures
OS_SIGNATURES = [
    {"os": "Windows", "os_version": "10", "platform": '"Windows"'},
    {"os": "Windows", "os_version": "10", "platform": '"Windows"'},
    {"os": "Windows", "os_version": "11", "platform": '"Windows"'},
    {"os": "Mac OS X", "os_version": "10.15.7", "platform": '"macOS"'},
    {"os": "Mac OS X", "os_version": "14.0", "platform": '"macOS"'},
    {"os": "Linux", "os_version": "6.5", "platform": '"Linux"'},
]

# Locale diversity (geo-consistent)
LOCALE_MAP = {
    "en-US": {"locale": "en-US", "timezone": "America/New_York"},
    "en-GB": {"locale": "en-GB", "timezone": "Europe/London"},
    "en-US-west": {"locale": "en-US", "timezone": "America/Los_Angeles"},
    "en-US-central": {"locale": "en-US", "timezone": "America/Chicago"},
    "en-CA": {"locale": "en-US", "timezone": "America/Toronto"},
    "en-AU": {"locale": "en-US", "timezone": "Australia/Sydney"},
    "de-DE": {"locale": "de-DE", "timezone": "Europe/Berlin"},
    "fr-FR": {"locale": "fr-FR", "timezone": "Europe/Paris"},
}

# Referrer variations
REFERRERS = [
    "https://discord.com/",
    "https://discord.com/app",
    "https://discord.com/channels/@me",
    "https://discord.com/register",
]

# Release channels (mostly stable, sometimes ptb/canary)
RELEASE_CHANNELS = ["stable", "stable", "stable", "stable", "ptb", "canary"]

# Accept-Encoding variations
ACCEPT_ENCODINGS = [
    "gzip, deflate, br, zstd",
    "gzip, deflate, br",
    "gzip, deflate, br, zstd",
    "gzip, deflate, br, zstd",
]

# Accept-Language variations
ACCEPT_LANGUAGES = [
    "en-US,en;q=0.9",
    "en-US,en;q=0.9,en;q=0.8",
    "en-GB,en;q=0.9",
    "en-US,en;q=0.9,fr;q=0.8",
    "en-US,en;q=0.9,de;q=0.8",
]

# Sec-Fetch variations
SEC_FETCH_DEST = ["empty", "empty", "empty", "document", "none"]
SEC_FETCH_MODE = ["cors", "cors", "cors", "navigate", "same-origin"]
SEC_FETCH_SITE = ["same-origin", "same-origin", "same-origin", "none", "cross-site"]

# Client event sources
CLIENT_EVENT_SOURCES = [None, None, None, "web", "web", "desktop"]

# ============================================================================
# HEADER CACHE
# ============================================================================

@dataclass
class HeaderCache:
    """Thread-safe header cache with TTL"""
    data: Dict[str, Dict] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    ttl: int = 3600  # 1 hour cache TTL
    
    def get(self, key: str) -> Optional[Dict]:
        with self.lock:
            entry = self.data.get(key)
            if entry and time.time() - entry["ts"] < self.ttl:
                return entry["headers"].copy()
        return None
    
    def set(self, key: str, headers: Dict):
        with self.lock:
            self.data[key] = {"headers": headers.copy(), "ts": time.time()}
            # Limit cache size
            if len(self.data) > 50:
                oldest = min(self.data, key=lambda k: self.data[k]["ts"])
                del self.data[oldest]

# ============================================================================
# HEADER BUILDER - INSANITY EDITION
# ============================================================================

class HeaderBuilder:
    """Generates unique, realistic Discord headers for every request"""
    
    def __init__(self, session):
        self.session = session
        self._header_cache = HeaderCache()
        self._cookie_cache = HeaderCache()
        self._super_props_cache = HeaderCache()
        
        # Session-specific identity (consistent across requests)
        self._identity = self._generate_identity()
        self.chrome_version = self._identity["chrome_version"]
        self.user_agent = self._build_user_agent()
    
    def _generate_identity(self) -> Dict:
        """Generate consistent identity for this session"""
        os_sig = random.choice(OS_SIGNATURES)
        locale_key = random.choice(list(LOCALE_MAP.keys()))
        locale_info = LOCALE_MAP[locale_key]
        
        return {
            "chrome_version": random.choice(CHROME_VERSIONS),
            "os_name": os_sig["os"],
            "os_version": os_sig["os_version"],
            "platform": os_sig["platform"],
            "locale": locale_info["locale"],
            "timezone": locale_info["timezone"],
            "release_channel": random.choice(RELEASE_CHANNELS),
            "device": random.choice(["", "", "", "Xiaomi Redmi Note 10"]),
            "launch_id": str(uuid.uuid4()),
            "heartbeat_id": str(uuid.uuid4()),
        }
    
    def _build_user_agent(self) -> str:
        """Build realistic user agent string"""
        cv = self._identity["chrome_version"]
        
        if self._identity["os_name"] == "Windows":
            return (
                f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{cv}.0.0.0 Safari/537.36"
            )
        elif self._identity["os_name"] == "Mac OS X":
            return (
                f"Mozilla/5.0 (Macintosh; Intel Mac OS X {self._identity['os_version']}) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{cv}.0.0.0 Safari/537.36"
            )
        else:  # Linux
            return (
                f"Mozilla/5.0 (X11; Linux x86_64) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{cv}.0.0.0 Safari/537.36"
            )
    
    # ========================================================================
    # SUPER PROPERTIES (with rotating fields)
    # ========================================================================
    
    def _super_properties(self) -> str:
        """Generate X-Super-Properties with session-consistent identity"""
        cache_key = "super_props"
        cached = self._super_props_cache.get(cache_key)
        if cached:
            return cached
        
        identity = self._identity
        
        payload = {
            "os": identity["os_name"],
            "browser": "Chrome",
            "device": identity["device"],
            "system_locale": identity["locale"],
            "browser_user_agent": self.user_agent,
            "browser_version": f"{identity['chrome_version']}.0.0.0",
            "os_version": identity["os_version"],
            "referrer": random.choice(REFERRERS),
            "referring_domain": "discord.com",
            "referrer_current": random.choice(REFERRERS),
            "referring_domain_current": "discord.com",
            "release_channel": identity["release_channel"],
            "client_build_number": DiscordUtils.get_build_number(),
            "client_event_source": random.choice(CLIENT_EVENT_SOURCES),
            "has_client_mods": False,
            "client_launch_id": identity["launch_id"],
            "launch_signature": str(uuid.uuid4()),
            "client_heartbeat_session_id": identity["heartbeat_id"],
            "client_app_state": random.choice(["focused", "focused", "focused", "background"]),
        }
        
        raw = json.dumps(payload, separators=(",", ":")).encode()
        encoded = base64.b64encode(raw).decode()
        
        self._super_props_cache.set(cache_key, encoded)
        return encoded
    
    # ========================================================================
    # COOKIES (with caching)
    # ========================================================================
    
    def _fetch_cookies(self, token: str) -> str:
        """Fetch and cache cookies for a token"""
        cached = self._cookie_cache.get(token)
        if cached:
            return cached
        
        try:
            resp = self.session.get(
                "https://discord.com/api/v9/users/@me",
                headers={"Authorization": token},
                timeout=10,
            )
            
            cookies = []
            set_cookie = resp.headers.get("set-cookie", "")
            
            # Parse Set-Cookie header(s)
            if set_cookie:
                for part in set_cookie.split("\n"):
                    cookie = part.split(";", 1)[0].strip()
                    if "=" in cookie:
                        cookies.append(cookie)
            
            cookie_str = "; ".join(cookies)
            self._cookie_cache.set(token, cookie_str)
            return cookie_str
            
        except Exception:
            return ""
    
    # ========================================================================
    # CONTEXT PROPERTIES
    # ========================================================================
    
    def _context_properties(self, location: str) -> str:
        """Generate X-Context-Properties for specific locations"""
        payload = {
            "location": location,
            "location_guild_id": None,
            "location_channel_id": None,
            "location_channel_type": None,
        }
        return base64.b64encode(json.dumps(payload).encode()).decode()
    
    # ========================================================================
    # MAIN BUILD METHOD (INSANITY)
    # ========================================================================
    
    def build(
        self,
        fp: str,
        *,
        context: Optional[str] = None,
        token: Optional[str] = None,
    ) -> Dict[str, str]:
        """
        Build complete header set with per-request variance.
        Headers are cached per context for speed.
        """
        cache_key = f"{context or 'no_context'}:{token or 'no_token'}"
        
        # Check cache
        cached = self._header_cache.get(cache_key)
        if cached:
            # Add dynamic fields
            cached["x-super-properties"] = self._super_properties()
            if token:
                cached["cookie"] = self._fetch_cookies(token)
                cached["authorization"] = token
            return cached
        
        identity = self._identity
        cv = identity["chrome_version"]
        
        headers = {
            # Accept headers (rotated)
            "accept": random.choice([
                "*/*", 
                "application/json, text/plain, */*",
                "application/json, */*",
            ]),
            "accept-encoding": random.choice(ACCEPT_ENCODINGS),
            "accept-language": random.choice(ACCEPT_LANGUAGES),
            
            # Content
            "content-type": "application/json",
            
            # Origin & Referrer
            "origin": "https://discord.com",
            "referer": random.choice(REFERRERS),
            
            # Priority
            "priority": random.choice([
                "u=1, i", 
                "u=1", 
                "u=1, i", 
                "i",
            ]),
            
            # Sec-CH-UA (rotated per Chrome version)
            "sec-ch-ua": (
                f'"Google Chrome";v="{cv}", '
                f'"Chromium";v="{cv}", '
                '"Not/A)Brand";v="99"'
            ),
            "sec-ch-ua-mobile": random.choice(["?0", "?0", "?0", "?1"]),
            "sec-ch-ua-platform": identity["platform"],
            
            # Sec-Fetch (rotated)
            "sec-fetch-dest": random.choice(SEC_FETCH_DEST),
            "sec-fetch-mode": random.choice(SEC_FETCH_MODE),
            "sec-fetch-site": random.choice(SEC_FETCH_SITE),
            
            # User agent (consistent per session)
            "user-agent": self.user_agent,
            
            # Discord-specific
            "x-debug-options": "bugReporterEnabled",
            "x-discord-locale": identity["locale"],
            "x-discord-timezone": identity["timezone"],
            "x-fingerprint": fp,
            "x-super-properties": self._super_properties(),
            
            # Additional realism
            "dnt": random.choice(["1", "1", "0"]),
            "cache-control": random.choice(["no-cache", "no-cache", "max-age=0"]),
            "pragma": random.choice(["no-cache", "no-cache", ""]),
        }
        
        # Add context properties if needed
        if context:
            headers["x-context-properties"] = self._context_properties(context)
        
        # Add auth if token provided
        if token:
            headers["authorization"] = token
            headers["cookie"] = self._fetch_cookies(token)
        
        # Clean empty values
        headers = {k: v for k, v in headers.items() if v}
        
        # Cache it
        self._header_cache.set(cache_key, headers)
        
        return headers
    
    # ========================================================================
    # SPECIALIZED BUILDERS
    # ========================================================================
    
    def build_register_headers(self, fp: str) -> Dict[str, str]:
        """Specialized headers for registration endpoint"""
        headers = self.build(fp, context=None)
        headers.update({
            "origin": "https://discord.com",
            "referer": "https://discord.com/register",
            "sec-fetch-site": "same-origin",
            "sec-fetch-mode": "cors",
        })
        return headers
    
    def build_api_headers(self, fp: str, token: str) -> Dict[str, str]:
        """Specialized headers for API calls"""
        headers = self.build(fp, token=token)
        headers["authorization"] = token
        return headers
    
    def build_ws_headers(self, token: str) -> Dict[str, str]:
        """Specialized headers for WebSocket connection"""
        return {
            "Origin": "https://discord.com",
            "User-Agent": self.user_agent,
            "Authorization": token,
        }
    
    # ========================================================================
    # CACHE MANAGEMENT
    # ========================================================================
    
    def clear_cache(self):
        """Clear all caches"""
        self._header_cache = HeaderCache()
        self._cookie_cache = HeaderCache()
        self._super_props_cache = HeaderCache()
    
    def get_stats(self) -> Dict[str, Any]:
        """Get cache statistics"""
        return {
            "identity": self._identity,
            "chrome_version": self.chrome_version,
            "header_cache_size": len(self._header_cache.data),
            "cookie_cache_size": len(self._cookie_cache.data),
        }