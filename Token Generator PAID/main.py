"""
main.py - TOKEN GENERATOR - ALL IN ONE - FIXED
Everything inline. No external Core dependencies. Just works.
"""

import json, os, sys, time, signal, random, string, secrets, hashlib, base64
import threading, re, uuid
import requests
import curl_cffi
from queue import Queue
from datetime import datetime
from typing import Optional, Dict, Any, List, Tuple
from dataclasses import dataclass, field
from collections import deque

# ==============================================================================
# COLORS
# ==============================================================================
class NC:
    P = '\033[95m'; C = '\033[96m'; G = '\033[92m'
    Y = '\033[93m'; R = '\033[91m'; B = '\033[94m'
    K = '\033[90m'; X = '\033[0m'

# ==============================================================================
# CONFIG
# ==============================================================================
CONFIG_PATH = "config.json"
PROXY_FILE = "io/input/proxies.txt"
OUTPUT_DIR = "io/output"

DEFAULT_CONFIG = {
    "threads": 1, "total_tokens": 10,
    "captcha_timeout": 180, "captcha_service": "capsolver",
    "captcha_api_key": "",
    "verification": {"mail_provider": "cybertemp", "mail_api_key": ""},
    "humanizer": {"enabled": False}
}

# ==============================================================================
# GLOBAL STATS
# ==============================================================================
@dataclass
class Stats:
    ok: int = 0; fail: int = 0
    start: float = field(default_factory=time.time)
    lock: threading.Lock = field(default_factory=threading.Lock)
    def add_ok(self):
        with self.lock: self.ok += 1
    def add_fail(self):
        with self.lock: self.fail += 1
    def rate(self) -> str:
        e = max(1, time.time() - self.start)
        r = (self.ok / e) * 60
        return f"{r:.1f}/m" if r >= 0.1 else "..."
    def eta(self, t: int) -> str:
        if self.ok == 0: return "..."
        e = time.time() - self.start
        s = ((t - self.ok) / self.ok) * e
        return f"{s:.0f}s" if s < 60 else f"{s/60:.0f}m"
    def sr(self) -> str:
        total = self.ok + self.fail
        return f"{(self.ok/total)*100:.0f}%" if total else "0%"

S = Stats()
STOP = threading.Event()

# ==============================================================================
# PROXY PROVIDER
# ==============================================================================
class ProxyProvider:
    def __init__(self, fp: str):
        self.fp = fp; self._idx = 0; self._lock = threading.Lock(); self._proxies = []
        try:
            with open(fp) as f:
                self._proxies = [l.strip() for l in f if l.strip() and not l.startswith('#')]
        except: pass
    def get(self) -> Optional[str]:
        with self._lock:
            if not self._proxies: return None
            if self._idx >= len(self._proxies): self._idx = 0
            p = self._proxies[self._idx]; self._idx += 1
            return p
    def count(self) -> int: return len(self._proxies)
    def total_count(self) -> int: return len(self._proxies)
    def mark_success(self, p: str): pass
    def mark_failure(self, p: str): pass
    def save_state(self): pass
    def get_stats(self) -> dict:
        return {"available": len(self._proxies), "total": len(self._proxies), 
                "health": f"{len(self._proxies)}/{len(self._proxies)}"}

# ==============================================================================
# CAPTCHA SOLVER (CapSolver / 2Captcha / CapMonster)
# ==============================================================================
class CaptchaSolver:
    def __init__(self, cfg: dict):
        self.svc = cfg.get("captcha_service", "capsolver")
        self.key = cfg.get("captcha_api_key", "")
        self.to = cfg.get("captcha_timeout", 120)
        eps = {
            "capsolver": ("https://api.capsolver.com/createTask", "https://api.capsolver.com/getTaskResult"),
            "2captcha": ("https://api.2captcha.com/createTask", "https://api.2captcha.com/getTaskResult"),
            "capmonster": ("https://api.capmonster.cloud/createTask", "https://api.capmonster.cloud/getTaskResult"),
        }
        self.cu, self.gu = eps.get(self.svc, eps["capsolver"])

    def solve(self, rqdata: str, proxy: str = None) -> Optional[str]:
        task = {
            "type": "HCaptchaTaskProxyless",
            "websiteURL": "https://discord.com/register",
            "websiteKey": "a9b5fb07-92ff-493f-86fe-352a2803b3df",
            "data": rqdata
        }
        
        # Add proxy if available
        if proxy:
            try:
                # Strip protocol prefix
                proxy = proxy.replace("http://", "").replace("https://", "").replace("socks5://", "")
                
                if "@" in proxy:
                    auth, host = proxy.rsplit("@", 1)
                    user, pwd = auth.split(":", 1)
                    ip, port = host.split(":", 1)
                    task["type"] = "HCaptchaTask"
                    task["proxyType"] = "http"
                    task["proxyAddress"] = ip
                    task["proxyPort"] = int(port)
                    task["proxyLogin"] = user
                    task["proxyPassword"] = pwd
                else:
                    ip, port = proxy.rsplit(":", 1)
                    task["type"] = "HCaptchaTask"
                    task["proxyType"] = "http"
                    task["proxyAddress"] = ip
                    task["proxyPort"] = int(port)
            except:
                pass  # Fall back to proxyless

        r = requests.post(self.cu, json={"clientKey": self.key, "task": task}, timeout=10)
        d = r.json()
        if d.get("errorId") != 0:
            raise RuntimeError(f"Captcha: {d.get('errorDescription')}")
        tid = d["taskId"]

        st = time.time()
        while time.time() - st < self.to:
            r2 = requests.post(self.gu, json={"clientKey": self.key, "taskId": tid}, timeout=10)
            res = r2.json()
            if res.get("status") == "ready":
                sol = res.get("solution", {})
                return sol.get("gRecaptchaResponse") or sol.get("token") or ""
            if res.get("errorId") != 0:
                raise RuntimeError(f"Captcha: {res.get('errorDescription')}")
            time.sleep(2)
        raise TimeoutError("Captcha timeout")

# ==============================================================================
# UA LIST
# ==============================================================================
UA = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]

# ==============================================================================
# ACCOUNT GENERATOR
# ==============================================================================
class AccountGen:
    """Generates Discord accounts - simple, fast, works"""
    
    def __init__(self, proxy: str, cfg: dict):
        self.proxy = proxy
        self.cfg = cfg
        
        # Create session
        if "://" not in proxy: proxy = f"http://{proxy}"
        self.ses = curl_cffi.Session(impersonate="chrome")
        self.ses.proxies = {"http": proxy, "https": proxy}
        self.ses.timeout = 30
        self.ses.headers = dict(self.ses.headers)
        
        self.captcha = CaptchaSolver(cfg)
        
        # Generate account info
        self.username = ''.join(random.choices(string.ascii_lowercase + string.digits, k=random.randint(8, 14)))
        self.password = secrets.token_urlsafe(12)
        self.email = self._gen_email()
        y, m, d = random.randint(1985, 2005), random.randint(1, 12), random.randint(1, 28)
        self.birthday = (y, m, d)
        self.fingerprint = hashlib.md5(str(time.time()).encode()).hexdigest()[:16]
        self.token: Optional[str] = None
    
    def _gen_email(self) -> str:
        u = ''.join(random.choices(string.ascii_lowercase + string.digits, k=12))
        d = random.choice(["resolutux.com", "emziegz.com", "loganister.com", "rexabot.com"])
        return f"{u}@{d}"
    
    def _headers(self) -> dict:
        return {
            "accept": "*/*",
            "accept-encoding": "gzip, deflate, br",
            "accept-language": "en-US,en;q=0.9",
            "content-type": "application/json",
            "origin": "https://discord.com",
            "referer": "https://discord.com/register",
            "sec-ch-ua": '"Google Chrome";v="120", "Chromium";v="120", "Not/A)Brand";v="99"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "user-agent": random.choice(UA),
            "x-debug-options": "bugReporterEnabled",
            "x-discord-locale": "en-US",
            "x-discord-timezone": "America/New_York",
            "x-fingerprint": self.fingerprint,
            "x-super-properties": self._sp()
        }
    
    def _sp(self) -> str:
        p = {"os":"Windows","browser":"Chrome","device":"","system_locale":"en-US",
             "browser_user_agent":random.choice(UA),"browser_version":"120.0.0.0",
             "os_version":"10","referrer":"https://discord.com/","referring_domain":"discord.com",
             "release_channel":"stable","client_build_number":250000,
             "client_event_source":None,"has_client_mods":False}
        return base64.b64encode(json.dumps(p, separators=(',',':')).encode()).decode()
    
    def generate(self) -> Optional[str]:
        try:
            y, m, d = self.birthday
            payload = {
                "fingerprint": self.fingerprint,
                "email": self.email,
                "username": self.username,
                "password": self.password,
                "date_of_birth": f"{y}-{m:02d}-{d:02d}",
                "consent": True
            }
            
            self.ses.headers = self._headers()
            
            print(f"{NC.C}  Creating {self.email}...{NC.X}")
            
            # Step 1: Pre-register
            r = self.ses.post("https://discord.com/api/v9/auth/register", json=payload)
            data = r.json()
            
            rqdata = data.get("captcha_rqdata")
            if not rqdata:
                token = data.get("token")
                if token:
                    self.token = token
                    self._save()
                    return token
                raise RuntimeError(f"No captcha: {str(data)[:100]}")
            
            # Step 2: Solve captcha
            print(f"{NC.Y}  Solving captcha...{NC.X}")
            captcha_key = self.captcha.solve(rqdata, self.proxy)
            if not captcha_key:
                raise RuntimeError("Captcha failed")
            
            # Step 3: Finalize
            h = self._headers()
            h["x-captcha-key"] = captcha_key
            self.ses.headers = h
            
            r2 = self.ses.post("https://discord.com/api/v9/auth/register", json=payload)
            if r2.status_code not in (200, 201, 204):
                raise RuntimeError(f"Register failed ({r2.status_code})")
            
            data2 = r2.json()
            token = data2.get("token")
            if token:
                self.token = token
                self._save()
                return token
            
            raise RuntimeError("No token")
            
        except Exception as e:
            raise
    
    def _save(self):
        if self.token:
            os.makedirs(OUTPUT_DIR, exist_ok=True)
            with open(os.path.join(OUTPUT_DIR, "tokens.txt"), "a") as f:
                f.write(f"{self.token}\n")
            masked = f"{self.token[:25]}...{self.token[-10:]}"
            with open(os.path.join(OUTPUT_DIR, "tokens_masked.txt"), "a") as f:
                f.write(f"{masked}\n")

# ==============================================================================
# WORKER
# ==============================================================================
class Worker:
    def __init__(self, wid: int, pp: ProxyProvider, cfg: dict):
        self.id = wid; self.pp = pp; self.cfg = cfg
        self.gen = 0; self.fail = 0; self.last = time.time()
    
    def run(self, q: Queue):
        while not STOP.is_set():
            try:
                q.get(timeout=2)
            except:
                continue
            
            proxy = self.pp.get()
            if not proxy:
                print(f"{NC.R}[W{self.id}] No proxy{NC.X}")
                time.sleep(5); q.task_done(); continue
            
            for attempt in range(3):
                if STOP.is_set(): break
                self.last = time.time()
                try:
                    gen = AccountGen(proxy, self.cfg)
                    token = gen.generate()
                    if token:
                        self.gen += 1; S.add_ok()
                        print(f"{NC.G}[W{self.id}] ✅ TOKEN! ({S.ok}/{self.cfg.get('total_tokens',10)}) | {S.sr()}{NC.X}")
                        break
                    else:
                        self.fail += 1; S.add_fail()
                except Exception as e:
                    self.fail += 1; S.add_fail()
                    print(f"{NC.R}[W{self.id}] {str(e)[:100]}{NC.X}")
                    if attempt < 2: time.sleep([3, 8][attempt])
            
            self.last = time.time(); q.task_done()

# ==============================================================================
# MAIN
# ==============================================================================
def main():
    cfg = DEFAULT_CONFIG.copy()
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH) as f: cfg.update(json.load(f))
    else:
        with open(CONFIG_PATH, 'w') as f: json.dump(cfg, f, indent=2)

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    signal.signal(signal.SIGINT, lambda *_: STOP.set())

    if not os.path.exists(PROXY_FILE):
        os.makedirs("io/input", exist_ok=True)
        with open(PROXY_FILE, 'w') as f: f.write("# user:pass@ip:port\n")

    pp = ProxyProvider(PROXY_FILE)
    if pp.total_count() == 0:
        print(f"{NC.R}No proxies!{NC.X}"); return

    threads = min(int(cfg.get("threads", 1)), pp.count())
    target = int(cfg.get("total_tokens", 10))
    
    os.system("cls" if os.name == "nt" else "clear")
    print(f"""{NC.P}
    ██████╗ ██████╗ ██████╗ 
    ╚════██╗╚════██╗╚════██╗
    ▄███╔╝  ▄███╔╝  ▄███╔╝
    ▀▀══╝   ▀▀══╝   ▀▀══╝ 
    {NC.G}Token Generator v5{NC.X}
    {NC.B}Proxies: {pp.count()} | Workers: {threads} | Target: {target}
    Captcha: {cfg.get('captcha_service')} | Press Ctrl+C to stop{NC.X}\n""")

    workers = [Worker(i+1, pp, cfg) for i in range(threads)]
    q = Queue()
    for w in workers:
        threading.Thread(target=w.run, args=(q,), daemon=True).start()

    try:
        for _ in range(target):
            if STOP.is_set(): break
            q.put("gen"); time.sleep(2)
        while not STOP.is_set():
            if S.ok >= target: break
            if all(time.time() - w.last > 300 for w in workers):
                print(f"{NC.R}Workers stalled{NC.X}"); break
            time.sleep(2)
        q.join()
    except KeyboardInterrupt:
        print(f"{NC.Y}Stopping...{NC.X}")

    STOP.set(); time.sleep(0.5)
    print(f"\n{NC.P}{'='*40}")
    print(f"  {NC.G}Generated: {S.ok}  {NC.R}Failed: {S.fail}")
    print(f"  {NC.B}Rate: {S.rate()} | Success: {S.sr()}")
    print(f"  Tokens: io/output/tokens.txt{NC.X}")

if __name__ == "__main__":
    main()