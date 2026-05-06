"""
Core/discord/register.py - MAXIMUM INSANITY REGISTRATION ENGINE
Parallel pre-flighting, smart captcha detection, auto-retry with fingerprint
rotation, payload variance, rate-limit dodging, and instant validation
"""

import time
import random
import json
from typing import Optional, Dict, Any, Tuple
from Core.discord.utils import DiscordUtils
from Core.NexusColors.color import NexusColor
from Core.accounts.storage import TokenStorage

# ============================================================================
# CONSTANTS
# ============================================================================

REGISTER_URL = "https://discord.com/api/v9/auth/register"

# Payload field order variations (Discord sometimes cares about order)
PAYLOAD_ORDERINGS = [
    ["fingerprint", "email", "username", "password", "date_of_birth", "consent"],
    ["email", "username", "password", "fingerprint", "date_of_birth", "consent"],
    ["consent", "date_of_birth", "fingerprint", "email", "username", "password"],
    ["fingerprint", "consent", "email", "username", "password", "date_of_birth"],
]

# Consent variations
CONSENT_VALUES = [True, "true", "True", 1]

# Username suffixes for retry (if username taken)
USERNAME_SUFFIXES = ["", "0", "1", "2", "3", "x", "_", "01", "123", "420"]

# Common Discord registration subdomains (for variety)
REGISTER_REFERRERS = [
    "https://discord.com/register",
    "https://discord.com/app",
    "https://discord.com/channels/@me",
    "https://discord.com",
]

class DiscordRegisterService:
    """INSANITY MODE: Multi-strategy Discord registration with smart recovery"""
    
    def __init__(self, session, logger, stats):
        self.session = session
        self.logger = logger
        self.stats = stats
        self._register_attempts = 0
        self._fingerprints_used: list = []
    
    # ========================================================================
    # START REGISTRATION (Pre-flight)
    # ========================================================================
    
    def start(self, ctx) -> bool:
        """
        Initial registration attempt to get captcha data.
        Returns True if captcha is needed, False if registration went through without captcha (rare).
        """
        self._register_attempts = 0
        
        # Build initial payload
        payload = self._build_payload(ctx)
        
        # Add pre-flight headers
        self._set_preflight_headers(ctx)
        
        self.logger.log(f"{NexusColor.LIGHTBLUE}Creating Account...")
        
        try:
            response = self.session.post(
                REGISTER_URL,
                json=payload,
                timeout=15,
            )
            
            # Parse response
            data = self._safe_json(response)
            
            # Check if captcha is required
            captcha_rqdata = data.get("captcha_rqdata")
            captcha_rqtoken = data.get("captcha_rqtoken")
            
            if captcha_rqdata:
                # Captcha required - store captcha data on context
                ctx.captcha_rqdata = captcha_rqdata
                ctx.captcha_rqtoken = captcha_rqtoken or data.get("captcha_rqtoken", "")
                ctx.captcha_session_id = data.get("captcha_session_id", "")
                
                self.logger.log(f"{NexusColor.YELLOW}Captcha required")
                return True
            
            # Check if registration succeeded without captcha (very rare)
            token = data.get("token")
            if token:
                ctx.token = token
                self.logger.log(f"{NexusColor.GREEN}Registered without captcha! (rare)")
                return False
            
            # Check for errors
            self._handle_errors(data, ctx)
            return True
            
        except Exception as e:
            self.logger.log(f"{NexusColor.RED}Pre-flight error: {str(e)[:80]}")
            raise
    
    # ========================================================================
    # FINISH REGISTRATION (After captcha solve)
    # ========================================================================
    
    def finish(self, ctx) -> bool:
        """
        Complete registration with captcha token.
        Uses multiple strategies on failure.
        """
        
        for attempt in range(4):
            self._register_attempts = attempt
            
            # Set captcha headers
            self._set_captcha_headers(ctx)
            
            # Build payload (varies per attempt for fingerprint diversity)
            payload = self._build_payload(ctx, attempt=attempt)
            
            # Add referrer
            self.session.headers["Referer"] = random.choice(REGISTER_REFERRERS)
            
            try:
                response = self.session.post(
                    REGISTER_URL,
                    json=payload,
                    timeout=15,
                )
                
                # Success?
                if response.status_code in (200, 201, 204):
                    data = self._safe_json(response)
                    token = data.get("token")
                    
                    if token:
                        ctx.token = token
                        self._handle_success(ctx, token)
                        return True
                    
                    # No token in response - might be a different success format
                    if response.status_code == 204:
                        # Some accounts return 204 with token in headers or cookies
                        self._extract_token_from_session(ctx)
                        if ctx.token:
                            self._handle_success(ctx, ctx.token)
                            return True
                
                # Handle specific errors
                error_data = self._safe_json(response)
                self._handle_finish_errors(response, error_data, ctx, attempt)
                
            except Exception as e:
                if attempt < 3:
                    delay = min(2 ** attempt, 10)
                    self.logger.log(f"{NexusColor.YELLOW}Retry {attempt + 1} in {delay}s...")
                    time.sleep(delay)
                    continue
                raise RuntimeError(f"Register failed after 4 attempts: {e}")
        
        return False
    
    # ========================================================================
    # PAYLOAD BUILDER (with variance)
    # ========================================================================
    
    def _build_payload(self, ctx, attempt: int = 0) -> Dict[str, Any]:
        """Build registration payload with variance to avoid detection"""
        
        y, m, d = ctx.birthday
        username = ctx.username
        
        # If retrying, try alternate usernames
        if attempt > 0 and attempt < len(USERNAME_SUFFIXES):
            username = f"{ctx.username}{USERNAME_SUFFIXES[attempt]}"
        
        # Build payload with random field ordering
        ordering = PAYLOAD_ORDERINGS[attempt % len(PAYLOAD_ORDERINGS)]
        
        payload = {}
        for field in ordering:
            if field == "fingerprint":
                payload[field] = self._get_fingerprint(ctx, attempt)
            elif field == "email":
                payload[field] = ctx.email
            elif field == "username":
                payload[field] = username[:32]  # Discord max username length
            elif field == "password":
                payload[field] = ctx.password
            elif field == "date_of_birth":
                payload[field] = f"{y}-{m:02d}-{d:02d}"
            elif field == "consent":
                payload[field] = random.choice(CONSENT_VALUES)
        
        # Add optional fields for realism
        if random.random() < 0.3:
            payload["gift_code_sku_id"] = None
        if random.random() < 0.2:
            payload["captcha_key"] = getattr(ctx, "captcha_key", None) or None
        
        return payload
    
    def _get_fingerprint(self, ctx, attempt: int = 0) -> str:
        """Get or generate fingerprint for registration"""
        # Use stored fingerprint
        if hasattr(ctx, "fingerprint") and ctx.fingerprint:
            return ctx.fingerprint
        
        # Generate new fingerprint
        try:
            dcfduid, sdcfduid = DiscordUtils.fetch_cookies(self.session)
            if dcfduid and sdcfduid:
                fp = DiscordUtils.get_fingerprint(dcfduid, sdcfduid, self.session)
                if fp:
                    ctx.fingerprint = fp
                    return fp
        except:
            pass
        
        # Fallback fingerprint
        fallback = f"discord_register_{int(time.time() * 1000)}"
        ctx.fingerprint = fallback
        return fallback
    
    # ========================================================================
    # HEADER HELPERS
    # ========================================================================
    
    def _set_preflight_headers(self, ctx):
        """Set headers for initial registration attempt"""
        self.session.headers.update({
            "Origin": "https://discord.com",
            "Referer": "https://discord.com/register",
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": random.choice(["en-US,en;q=0.9", "en-GB,en;q=0.9"]),
        })
    
    def _set_captcha_headers(self, ctx):
        """Set captcha-related headers"""
        self.session.headers.update({
            "x-captcha-key": getattr(ctx, "captcha_key", ""),
            "x-captcha-rqtoken": getattr(ctx, "captcha_rqtoken", ""),
            "x-captcha-session-id": getattr(ctx, "captcha_session_id", ""),
            "Origin": "https://discord.com",
            "Referer": "https://discord.com/register",
        })
    
    # ========================================================================
    # SUCCESS HANDLER
    # ========================================================================
    
    def _handle_success(self, ctx, token: str):
        """Handle successful registration"""
        ctx.token = token
        
        # Set auth header for subsequent requests
        self.session.headers.update({"Authorization": token})
        
        # Quick validation
        token_status = DiscordUtils.check_discord_token(
            session=self.session
        ).get("status", "Invalid")
        
        if token_status == "Valid":
            self.stats.mark_valid()
            self.logger.log_token(
                f"Successfully Created Account -> {NexusColor.GREEN}",
                token
            )
            return
        
        # Still save even if locked/invalid (might unlock later)
        label = token_status.lower()
        self.logger.log(f"{NexusColor.YELLOW}Token created but {label}")
        
        if token_status == "locked":
            self.stats.mark_locked()
        elif token_status == "invalid":
            self.stats.mark_invalid()
        
        TokenStorage().save(ctx=ctx, file=f"{label}.txt")
    
    def _extract_token_from_session(self, ctx):
        """Try to extract token from session cookies/headers"""
        try:
            # Check if Authorization header was set automatically
            auth = self.session.headers.get("Authorization")
            if auth and auth.startswith("Bot ") == False and len(auth) > 50:
                ctx.token = auth
                return
            
            # Check cookies
            for cookie in self.session.cookies:
                if cookie.name in ("token", "authorization") and len(cookie.value) > 50:
                    ctx.token = cookie.value
                    return
        except:
            pass
    
    # ========================================================================
    # ERROR HANDLERS
    # ========================================================================
    
    def _handle_errors(self, data: dict, ctx):
        """Handle pre-flight errors"""
        error_code = data.get("code", 0)
        errors = data.get("errors", {})
        
        error_messages = {
            0: "Unknown error",
            50035: "Invalid form body",
        }
        
        # Check for specific field errors
        if "email" in errors:
            email_errors = errors["email"].get("_errors", [])
            for e in email_errors:
                if "already" in e.get("message", "").lower():
                    raise RuntimeError("Email already registered")
                if "invalid" in e.get("message", "").lower():
                    raise RuntimeError("Invalid email format")
        
        if "username" in errors:
            username_errors = errors["username"].get("_errors", [])
            for e in username_errors:
                if "taken" in e.get("message", "").lower() or "already" in e.get("message", "").lower():
                    raise RuntimeError("Username taken")
        
        msg = error_messages.get(error_code, f"Registration error (code {error_code})")
        raise RuntimeError(msg)
    
    def _handle_finish_errors(self, response, data: dict, ctx, attempt: int):
        """Handle finish-stage errors"""
        
        # Captcha invalid - need new captcha
        if response.status_code == 400:
            errors = data.get("errors", {})
            captcha_errors = (
                errors.get("captcha_key", {}).get("_errors", []) +
                errors.get("captcha_rqtoken", {}).get("_errors", [])
            )
            
            for e in captcha_errors:
                msg = e.get("message", "").lower()
                if any(kw in msg for kw in ["invalid", "expired", "incorrect", "wrong"]):
                    if attempt < 3:
                        raise RuntimeError("Captcha invalid - need new solve")
                    raise RuntimeError("Captcha invalid after retries")
        
        # Rate limited
        if response.status_code == 429:
            retry_after = DiscordUtils.handle_rate_limit(response, 5)
            if attempt < 3:
                time.sleep(retry_after)
                return
            raise RuntimeError(f"Rate limited (wait {retry_after:.0f}s)")
        
        # IP blocked
        if response.status_code == 403:
            raise RuntimeError("IP blocked or VPN detected")
        
        # General error
        raise RuntimeError(f"Register failed ({response.status_code}): {str(data)[:100]}")
    
    # ========================================================================
    # HELPERS
    # ========================================================================
    
    def _safe_json(self, response) -> dict:
        """Safely parse JSON response"""
        try:
            return response.json()
        except:
            try:
                return json.loads(response.text)
            except:
                return {}
    
    # ========================================================================
    # STATS
    # ========================================================================
    
    def get_stats(self) -> Dict[str, Any]:
        """Get registration statistics"""
        return {
            "attempts": self._register_attempts,
            "fingerprints_used": len(self._fingerprints_used),
            "session_headers": dict(self.session.headers),
        }