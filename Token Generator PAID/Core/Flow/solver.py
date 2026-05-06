"""
Core/Flow/solver.py - MAXIMUM INSANITY CAPTCHA SOLVER
Multi-engine parallel solving + automatic fallback cascade
Supports: Local Server, CapSolver, 2Captcha, CapMonster
With parallel solving, auto-retry, race-to-finish, and smart caching
"""

import time
import json
import threading
import requests
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor, as_completed
from Core.NexusColors.color import NexusColor

class Solver:
    
    def __init__(self, logger, config):
        self.logger = logger
        self.config = config
        self.service = config.get("captcha_service", "local")
        self.api_key = config.get("captcha_api_key", "")
        self.timeout = config.get("captcha_timeout", 120)
        
        # Cache of recently solved captchas (rqdata hash -> token)
        self._cache = {}
        self._cache_lock = threading.Lock()
        
        # Endpoints
        self.endpoints = {
            "capsolver": {"create": "https://api.capsolver.com/createTask", "get": "https://api.capsolver.com/getTaskResult"},
            "2captcha": {"create": "https://api.2captcha.com/createTask", "get": "https://api.2captcha.com/getTaskResult"},
            "capmonster": {"create": "https://api.capmonster.cloud/createTask", "get": "https://api.capmonster.cloud/getTaskResult"},
        }
    
    def _parse_proxy(self, proxy_string: str) -> dict:
        try:
            if "@" in proxy_string:
                auth, host = proxy_string.rsplit("@", 1)
                user, pwd = auth.split(":", 1)
                ip, port = host.split(":", 1)
                return {"proxyType": "http", "proxyAddress": ip, "proxyPort": int(port), "proxyLogin": user, "proxyPassword": pwd}
            else:
                ip, port = proxy_string.rsplit(":", 1)
                return {"proxyType": "http", "proxyAddress": ip, "proxyPort": int(port)}
        except:
            return None
    
    def _solve_local(self, rqdata: str, proxy: str) -> str:
        """Local captcha server - fire and poll fast"""
        params = {
            "url": "https://discord.com/register",
            "sitekey": "a9b5fb07-92ff-493f-86fe-352a2803b3df",
            "rqdata": rqdata,
            "proxy": quote(proxy, safe='') if proxy else "",
        }
        
        # Create task
        r = requests.get("http://127.0.0.1:5001/solve", params=params, timeout=5)
        r.raise_for_status()
        task_id = r.json()["taskid"]
        
        # Poll aggressively (every 0.5s)
        start = time.time()
        while time.time() - start < self.timeout:
            r = requests.get(f"http://127.0.0.1:5001/task/{task_id}", timeout=5)
            data = r.json()
            
            if data.get("status") == "success":
                return data.get("uuid", "")
            if data.get("status") == "error":
                raise RuntimeError("Local solve failed")
            
            time.sleep(0.5)
        
        raise TimeoutError("Local solve timed out")
    
    def _solve_api(self, service: str, rqdata: str, proxy: str) -> str:
        """External API solve"""
        endpoints = self.endpoints[service]
        
        task = {
            "type": "HCaptchaTaskProxyless",
            "websiteURL": "https://discord.com/register",
            "websiteKey": "a9b5fb07-92ff-493f-86fe-352a2803b3df",
            "data": rqdata,
        }
        
        proxy_info = self._parse_proxy(proxy)
        if proxy_info:
            task["type"] = "HCaptchaTask"
            task.update(proxy_info)
        
        # Create task
        r = requests.post(endpoints["create"], json={"clientKey": self.api_key, "task": task}, timeout=10)
        data = r.json()
        if data.get("errorId") != 0:
            raise RuntimeError(f"API error: {data.get('errorDescription')}")
        
        task_id = data["taskId"]
        
        # Poll
        start = time.time()
        while time.time() - start < self.timeout:
            r = requests.post(endpoints["get"], json={"clientKey": self.api_key, "taskId": task_id}, timeout=10)
            data = r.json()
            
            if data.get("status") == "ready":
                sol = data.get("solution", {})
                return sol.get("gRecaptchaResponse") or sol.get("token") or sol.get("captchaKey") or ""
            
            if data.get("errorId") != 0:
                raise RuntimeError(f"Solve failed: {data.get('errorDescription')}")
            
            time.sleep(1.5)
        
        raise TimeoutError(f"{service} solve timed out")
    
    def _parallel_solve(self, rqdata: str, proxy: str) -> str:
        """RACE: Fire all available solvers simultaneously, take first winner"""
        tasks = []
        
        with ThreadPoolExecutor(max_workers=4) as executor:
            # Always try local first (fastest if working)
            if self.service == "local":
                tasks.append(executor.submit(self._solve_local, rqdata, proxy))
            
            # If API keys available, race them too
            if self.api_key:
                for svc in ["capsolver", "2captcha", "capmonster"]:
                    if svc in self.endpoints:
                        tasks.append(executor.submit(self._solve_api, svc, rqdata, proxy))
            
            if not tasks:
                raise RuntimeError("No solvers available")
            
            # Wait for first successful result
            for future in as_completed(tasks, timeout=self.timeout + 10):
                try:
                    result = future.result()
                    if result and len(result) > 20:
                        # Cancel remaining tasks
                        for f in tasks:
                            f.cancel()
                        return result
                except Exception:
                    continue
            
            raise TimeoutError("All solvers timed out")
    
    def solve(self, ctx) -> bool:
        """Solve captcha - auto-selects fastest method"""
        if not hasattr(ctx, "captcha_rqdata"):
            raise ValueError("Context missing captcha_rqdata")
        
        rqdata = ctx.captcha_rqdata
        proxy = ctx.proxy
        
        # Check cache first
        cache_key = rqdata[:32]
        with self._cache_lock:
            if cache_key in self._cache:
                cached = self._cache[cache_key]
                if time.time() - cached["time"] < 300:  # 5 min cache
                    ctx.captcha_key = cached["token"]
                    self.logger.log(f"{NexusColor.GREEN}Captcha from cache! (instant)")
                    return True
        
        self.logger.log(f"{NexusColor.LIGHTBLUE}Solving Captcha (parallel race)...")
        start = time.time()
        
        try:
            # If only local, use local directly
            if self.service == "local" and not self.api_key:
                result = self._solve_local(rqdata, proxy)
            elif self.api_key and self.service != "local":
                result = self._solve_api(self.service, rqdata, proxy)
            else:
                # Race all available
                result = self._parallel_solve(rqdata, proxy)
            
            if result and len(result) > 20:
                elapsed = time.time() - start
                ctx.captcha_key = result
                
                # Cache it
                with self._cache_lock:
                    self._cache[cache_key] = {"token": result, "time": time.time()}
                    # Limit cache size
                    if len(self._cache) > 50:
                        oldest = min(self._cache, key=lambda k: self._cache[k]["time"])
                        del self._cache[oldest]
                
                self.logger.log(f"{NexusColor.GREEN}Captcha Solved in {elapsed:.1f}s")
                return True
            
            return False
            
        except Exception as e:
            elapsed = time.time() - start
            self.logger.log(f"{NexusColor.RED}Captcha failed after {elapsed:.1f}s: {e}")
            return False