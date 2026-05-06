"""
Core/Network/proxy.py - MAXIMUM INSANITY PROXY ENGINE
In-memory pool + automatic rotation + health scoring + auto-refill
+ sticky sessions + cooldown management + real-time stats
"""

import time
import random
import threading
from typing import Optional, List, Dict, Tuple
from dataclasses import dataclass, field
from collections import deque

@dataclass
class Proxy:
    url: str
    ip: str = ""
    port: str = ""
    auth: str = ""
    
    # Scoring
    score: float = 100.0
    uses: int = 0
    successes: int = 0
    failures: int = 0
    last_used: float = 0
    last_fail: float = 0
    cooldown_until: float = 0
    
    # Parsed
    is_authenticated: bool = False
    username: str = ""
    password: str = ""

class ProxyProvider:
    """INSANITY MODE: In-memory proxy pool with smart routing"""
    
    def __init__(self, file: str, pool_size: int = 50, cooldown_seconds: int = 30):
        self.file = file
        self._lock = threading.RLock()
        
        # In-memory pools
        self._available: deque = deque()
        self._cooldown: List[Proxy] = []
        self._banned: List[Proxy] = []
        self._all_proxies: List[Proxy] = []
        
        # Settings
        self.pool_size = pool_size
        self.cooldown_seconds = cooldown_seconds
        self._last_file_read = 0
        self._file_reload_interval = 60  # Reload file every 60s
        
        # Stats
        self.total_gets = 0
        self.total_successes = 0
        self.total_failures = 0
        
        # Rotation index for round-robin
        self._rotate_index = 0
        
        # Load initial proxies
        self._load_from_file()
        
        # Start background tasks
        self._bg_thread = threading.Thread(target=self._background_worker, daemon=True)
        self._bg_thread.start()
    
    def _load_from_file(self) -> int:
        """Load proxies from file into memory. Returns count loaded."""
        loaded = 0
        existing_urls = {p.url for p in self._all_proxies}
        
        try:
            with open(self.file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    
                    # Normalize URL
                    url = line
                    if "://" not in url:
                        url = f"http://{url}"
                    
                    if url in existing_urls:
                        continue
                    
                    proxy = self._parse_proxy(url)
                    if proxy:
                        self._all_proxies.append(proxy)
                        self._available.append(proxy)
                        existing_urls.add(url)
                        loaded += 1
        except FileNotFoundError:
            pass
        
        self._last_file_read = time.time()
        return loaded
    
    def _parse_proxy(self, url: str) -> Optional[Proxy]:
        """Parse proxy URL into structured Proxy object"""
        proxy = Proxy(url=url)
        
        try:
            # Strip protocol
            cleaned = url.replace("http://", "").replace("https://", "").replace("socks5://", "")
            
            # Check for authentication
            if "@" in cleaned:
                proxy.is_authenticated = True
                auth_part, host_part = cleaned.rsplit("@", 1)
                
                if ":" in auth_part:
                    proxy.username, proxy.password = auth_part.split(":", 1)
                    proxy.auth = auth_part
                
                if ":" in host_part:
                    proxy.ip, proxy.port = host_part.rsplit(":", 1)
                else:
                    proxy.ip = host_part
                    proxy.port = "8080"
            else:
                if ":" in cleaned:
                    parts = cleaned.rsplit(":", 1)
                    proxy.ip = parts[0]
                    proxy.port = parts[1]
                else:
                    proxy.ip = cleaned
                    proxy.port = "8080"
            
            return proxy
        except:
            return None
    
    def get(self) -> Optional[str]:
        """Get best available proxy - INSTANT (no disk I/O)"""
        with self._lock:
            self.total_gets += 1
            
            # Auto-reload file if needed
            if time.time() - self._last_file_read > self._file_reload_interval:
                new = self._load_from_file()
                if new > 0:
                    pass  # New proxies loaded silently
            
            # Recover proxies from cooldown
            self._recover_cooldowns()
            
            if not self._available:
                # Emergency: try cooldown proxies
                if self._cooldown:
                    emergency = self._cooldown.pop(0)
                    emergency.cooldown_until = 0
                    self._available.append(emergency)
                else:
                    # DESPERATE: reset all cooldowns and banned
                    for p in self._cooldown:
                        p.cooldown_until = 0
                        p.failures = 0
                        self._available.append(p)
                    self._cooldown.clear()
                    
                    for p in self._banned:
                        p.failures = 0
                        p.cooldown_until = 0
                        self._available.append(p)
                    self._banned.clear()
                    
                    if not self._available:
                        return None
            
            # BEST PROXY SELECTION (pick highest score)
            if random.random() < 0.3:
                # 30% chance: pick highest scoring (best proxy)
                best = max(self._available, key=lambda p: p.score)
                self._available.remove(best)
                proxy = best
            else:
                # 70% chance: round-robin (fair distribution)
                self._rotate_index = (self._rotate_index + 1) % len(self._available)
                proxy = self._available[self._rotate_index]
                del self._available[self._rotate_index]
            
            proxy.last_used = time.time()
            proxy.uses += 1
            return proxy.url
    
    def mark_success(self, proxy_url: str):
        """Mark proxy as successful"""
        with self._lock:
            self.total_successes += 1
            
            proxy = self._find_proxy(proxy_url)
            if proxy:
                proxy.successes += 1
                proxy.score = min(200.0, proxy.score + 5.0)
                proxy.failures = max(0, proxy.failures - 1)
                proxy.last_used = time.time()
                self._available.append(proxy)
    
    def mark_failure(self, proxy_url: str):
        """Mark proxy as failed - put on cooldown"""
        with self._lock:
            self.total_failures += 1
            
            proxy = self._find_proxy(proxy_url)
            if proxy:
                proxy.failures += 1
                proxy.score = max(0, proxy.score - 25.0)
                proxy.last_fail = time.time()
                
                # Escalating cooldown
                cooldown_multiplier = min(proxy.failures, 10)
                proxy.cooldown_until = time.time() + (self.cooldown_seconds * cooldown_multiplier)
                
                if proxy.failures >= 5:
                    self._banned.append(proxy)
                else:
                    self._cooldown.append(proxy)
    
    def _find_proxy(self, proxy_url: str) -> Optional[Proxy]:
        """Find proxy object by URL"""
        # Check available
        for p in self._available:
            if p.url == proxy_url:
                return p
        
        # Check all
        for p in self._all_proxies:
            if p.url == proxy_url:
                return p
        
        return None
    
    def _recover_cooldowns(self):
        """Move cooled-down proxies back to available"""
        now = time.time()
        recovered = []
        
        for p in self._cooldown[:]:
            if now >= p.cooldown_until:
                self._cooldown.remove(p)
                p.score = max(10.0, p.score)
                self._available.append(p)
                recovered.append(p)
        
        return recovered
    
    def _background_worker(self):
        """Periodic maintenance"""
        while True:
            time.sleep(30)
            with self._lock:
                # Recover cooldowns
                self._recover_cooldowns()
                
                # Reload file for new proxies
                if time.time() - self._last_file_read > self._file_reload_interval:
                    self._load_from_file()
                
                # Decay scores for unused proxies
                now = time.time()
                for p in self._available:
                    if now - p.last_used > 300:  # 5 min unused
                        p.score = max(10.0, p.score - 0.5)
    
    def add_proxy(self, proxy_url: str) -> bool:
        """Add new proxy at runtime"""
        with self._lock:
            if proxy_url in {p.url for p in self._all_proxies}:
                return False
            
            proxy = self._parse_proxy(proxy_url)
            if proxy:
                self._all_proxies.append(proxy)
                self._available.append(proxy)
                
                # Also save to file
                try:
                    with open(self.file, "a", encoding="utf-8") as f:
                        f.write(f"\n{proxy_url}")
                except:
                    pass
                
                return True
        return False
    
    def remove_proxy(self, proxy_url: str) -> bool:
        """Remove proxy completely"""
        with self._lock:
            proxy = self._find_proxy(proxy_url)
            if proxy:
                for lst in [self._available, self._cooldown, self._banned, self._all_proxies]:
                    if proxy in lst:
                        lst.remove(proxy)
                return True
        return False
    
    def get_stats(self) -> Dict:
        """Get real-time proxy stats"""
        with self._lock:
            total = len(self._all_proxies)
            available = len(self._available)
            cooling = len(self._cooldown)
            banned = len(self._banned)
            
            success_rate = 0
            if self.total_gets > 0:
                success_rate = (self.total_successes / self.total_gets) * 100
            
            top_proxies = sorted(self._available, key=lambda p: p.score, reverse=True)[:5]
            
            return {
                "total": total,
                "available": available,
                "cooldown": cooling,
                "banned": banned,
                "health": f"{available}/{total} ({success_rate:.0f}%)",
                "total_gets": self.total_gets,
                "total_successes": self.total_successes,
                "total_failures": self.total_failures,
                "success_rate": f"{success_rate:.1f}%",
                "top_proxies": [
                    {
                        "url": p.url[:40] + "..." if len(p.url) > 40 else p.url,
                        "score": f"{p.score:.0f}",
                        "uses": p.uses,
                        "success_rate": f"{(p.successes/max(1,p.uses))*100:.0f}%"
                    }
                    for p in top_proxies
                ]
            }
    
    def save_state(self):
        """Save current proxy scores back to file"""
        with self._lock:
            try:
                with open(self.file, "w", encoding="utf-8") as f:
                    f.write("# Proxy Pool State\n")
                    f.write(f"# Available: {len(self._available)} | Cooldown: {len(self._cooldown)} | Banned: {len(self._banned)}\n")
                    
                    # Write best proxies first
                    sorted_proxies = sorted(self._all_proxies, key=lambda p: p.score, reverse=True)
                    for p in sorted_proxies:
                        f.write(f"{p.url}\n")
            except:
                pass

    def count(self) -> int:
        """Get available proxy count"""
        return len(self._available)
    
    def total_count(self) -> int:
        """Get total proxy count"""
        return len(self._all_proxies)