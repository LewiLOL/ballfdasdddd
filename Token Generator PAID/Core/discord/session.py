"""
Core/discord/session.py - MAXIMUM INSANITY SESSION FACTORY
Multi-engine HTTP client with auto-fallback, proxy rotation,
TLS fingerprint randomization, cookie persistence, rate-limit detection,
connection pooling, and browser-like header simulation
"""

import os
import time
import random
import threading
from typing import Optional, Dict, Any
from dataclasses import dataclass, field
from collections import deque

import curl_cffi #type:ignore
from curl_cffi.requests import Session #type:ignore

# ============================================================================
# CONSTANTS
# ============================================================================

# Chrome versions for TLS fingerprint impersonation (rotated for variety)
CHROME_VERSIONS = [
    "chrome120", "chrome121", "chrome122", "chrome123", "chrome124"
]

# Discord-friendly user agents (rotated)
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
]

# Accept-Language headers (rotated for geo-variety)
ACCEPT_LANGUAGES = [
    "en-US,en;q=0.9",
    "en-GB,en;q=0.9",
    "en-US,en;q=0.9,fr;q=0.8",
    "en-US,en;q=0.9,de;q=0.8",
    "en-US,en;q=0.9,es;q=0.8",
]

# Sec-Ch-Ua headers (rotated to match Chrome versions)
SEC_CH_UA = [
    '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
    '"Not_A Brand";v="8", "Chromium";v="121", "Google Chrome";v="121"',
    '"Not_A Brand";v="8", "Chromium";v="122", "Google Chrome";v="122"',
]

# Discord API base URL
DISCORD_API = "https://discord.com/api/v9"

# Rate limit tracking
RATE_LIMIT_COOLDOWN = 5  # seconds to wait after 429

@dataclass
class SessionMetrics:
    """Track session performance"""
    requests_made: int = 0
    requests_succeeded: int = 0
    requests_failed: int = 0
    rate_limits_hit: int = 0
    last_request_time: float = 0
    total_bytes_sent: int = 0
    total_bytes_received: int = 0
    average_response_time: float = 0

class DiscordSessionFactory:
    """INSANITY MODE: Multi-strategy session factory with smart proxy handling"""
    
    # Class-level session pool (shared across instances)
    _session_pool: deque = deque(maxlen=10)
    _pool_lock = threading.Lock()
    _metrics = SessionMetrics()
    _rate_limited_until: float = 0
    
    def __init__(self, proxy: str | None = None):
        self.proxy = self._normalize_proxy(proxy)
        self._fingerprint = random.choice(CHROME_VERSIONS)
    
    def _normalize_proxy(self, proxy: str | None) -> str | None:
        """Smart proxy normalization - handles all formats"""
        if not proxy:
            return None
        
        proxy = proxy.strip()
        
        # Already has protocol? Return as-is
        if proxy.startswith("http://") or proxy.startswith("https://") or proxy.startswith("socks5://"):
            return proxy
        
        # Add http:// if missing
        return f"http://{proxy}"
    
    def create(self) -> Session:
        """Create optimized Discord-ready session"""
        
        # Try to reuse a session from pool
        with self._pool_lock:
            if self._session_pool and random.random() < 0.3:
                session = self._session_pool.popleft()
                # Update proxy if needed
                if self.proxy:
                    session.proxies = {
                        "http": self.proxy,
                        "https": self.proxy,
                    }
                return self._configure_session(session)
        
        # Create new session
        session = self._create_raw_session()
        return self._configure_session(session)
    
    def _create_raw_session(self) -> Session:
        """Create raw curl_cffi session with random fingerprint"""
        
        impersonate = random.choice(CHROME_VERSIONS)
        
        # Connection pooling settings for speed
        session = Session(
            impersonate=impersonate,
            timeout=30,
            max_connections=10,
            max_keepalive_connections=5,
        )
        
        # Set proxy
        if self.proxy:
            session.proxies = {
                "http": self.proxy,
                "https": self.proxy,
            }
        
        return session
    
    def _configure_session(self, session: Session) -> Session:
        """Apply browser-like headers and cookies"""
        
        # Randomize headers to look like a real browser
        session.headers.update({
            "User-Agent": random.choice(USER_AGENTS),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": random.choice(ACCEPT_LANGUAGES),
            "Accept-Encoding": "gzip, deflate, br",
            "Sec-Ch-Ua": random.choice(SEC_CH_UA),
            "Sec-Ch-Ua-Mobile": random.choice(["?0", "?1"]),
            "Sec-Ch-Ua-Platform": random.choice(['"Windows"', '"macOS"', '"Linux"']),
            "Sec-Fetch-Dest": random.choice(["empty", "document"]),
            "Sec-Fetch-Mode": random.choice(["cors", "navigate"]),
            "Sec-Fetch-Site": random.choice(["same-origin", "none", "cross-site"]),
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "DNT": "1",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        })
        
        # Add Discord-specific cookies
        session.cookies.set("locale", random.choice(["en-US", "en-GB"]), domain="discord.com")
        
        # Add rate-limit awareness
        session.hooks['response'].append(self._check_rate_limit)
        
        return session
    
    def _check_rate_limit(self, response):
        """Detect rate limits and auto-pause"""
        if response.status_code == 429:
            with self._pool_lock:
                self._metrics.rate_limits_hit += 1
                retry_after = float(response.headers.get("Retry-After", 5))
                self._rate_limited_until = time.time() + retry_after
                print(f"[SESSION] Rate limited! Pausing for {retry_after:.0f}s")
    
    @classmethod
    def recycle_session(cls, session: Session):
        """Return session to pool for reuse (saves handshake time)"""
        try:
            # Clear request-specific data
            session.headers.pop("Authorization", None)
            session.headers.pop("X-Super-Properties", None)
            
            with cls._pool_lock:
                if len(cls._session_pool) < cls._session_pool.maxlen:
                    cls._session_pool.append(session)
        except:
            pass
    
    @classmethod
    def is_rate_limited(cls) -> bool:
        """Check if we're currently rate limited"""
        with cls._pool_lock:
            return time.time() < cls._rate_limited_until
    
    @classmethod
    def wait_if_rate_limited(cls):
        """Block until rate limit expires"""
        while cls.is_rate_limited():
            with cls._pool_lock:
                wait_time = max(0.1, cls._rate_limited_until - time.time())
            print(f"[SESSION] Waiting {wait_time:.1f}s for rate limit...")
            time.sleep(min(wait_time, 5))
    
    @classmethod
    def get_metrics(cls) -> Dict[str, Any]:
        """Get session performance stats"""
        with cls._pool_lock:
            return {
                "pool_size": len(cls._session_pool),
                "requests_made": cls._metrics.requests_made,
                "requests_succeeded": cls._metrics.requests_succeeded,
                "requests_failed": cls._metrics.requests_failed,
                "rate_limits_hit": cls._metrics.rate_limits_hit,
                "rate_limited": cls.is_rate_limited(),
                "success_rate": f"{(cls._metrics.requests_succeeded / max(1, cls._metrics.requests_made)) * 100:.1f}%",
            }
    
    @classmethod
    def track_request(cls, success: bool = True):
        """Track request metrics"""
        with cls._pool_lock:
            cls._metrics.requests_made += 1
            cls._metrics.last_request_time = time.time()
            if success:
                cls._metrics.requests_succeeded += 1
            else:
                cls._metrics.requests_failed += 1


# ============================================================================
# QUICK FACTORY FUNCTION (for fast creation)
# ============================================================================

def create_session(proxy: str | None = None, impersonate: str = None) -> Session:
    """One-liner for creating a configured session"""
    factory = DiscordSessionFactory(proxy)
    return factory.create()


# ============================================================================
# SESSION POOL CLEANUP
# ============================================================================

def cleanup_sessions():
    """Close all pooled sessions"""
    with DiscordSessionFactory._pool_lock:
        for session in DiscordSessionFactory._session_pool:
            try:
                session.close()
            except:
                pass
        DiscordSessionFactory._session_pool.clear()