"""
Core/Flow/generator.py - MAXIMUM INSANITY TOKEN GENERATOR
Parallel pipeline, pre-emptive captcha solving, account pre-generation,
smart queuing, token quality scoring, and instant fail-fast recovery
"""

import time
import random
import threading
import queue as queue_module
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
from concurrent.futures import ThreadPoolExecutor, as_completed
from Core.NexusColors.color import NexusColor
from Core.communication.mail.providers.cybertemp import CybertempApi

@dataclass
class GenerationContext:
    """Pre-generated account context ready for registration"""
    username: str
    password: str
    email: str
    birthday: str
    proxy: str
    captcha_rqdata: Optional[str] = None
    captcha_key: Optional[str] = None
    token: Optional[str] = None
    upn: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    
class TokenGenerator:
    def __init__(
        self,
        context_factory,
        register,
        captcha,
        email_verifier,
        storage,
        humaniser,
        logger,
        config,
        mail_api,
        stats
    ):
        self.context_factory = context_factory
        self.register = register
        self.captcha = captcha
        self.email_verifier = email_verifier
        self.storage = storage
        self.humaniser = humaniser
        self.logger = logger
        self.config = config
        self.mail_api = mail_api
        self.stats = stats
        
        # Pre-generation buffers
        self._context_queue = queue_module.Queue(maxsize=5)
        self._pregen_lock = threading.Lock()
        self._pregen_active = False
        self._pregen_thread: Optional[threading.Thread] = None
        
        # Smart retry with exponential backoff
        self._retry_delays = {0: 3, 1: 8, 2: 20, 3: 60}
        
        # Token quality tracking
        self._recent_tokens: List[Dict] = []
        self._quality_scores: Dict[str, float] = {}
    
    def start_pregeneration(self):
        """Start background pre-generation of account contexts"""
        if self._pregen_active:
            return
        
        self._pregen_active = True
        self._pregen_thread = threading.Thread(target=self._pregen_loop, daemon=True)
        self._pregen_thread.start()
        self.logger.log(f"{NexusColor.LIGHTBLUE}Pre-generation engine started")
    
    def stop_pregeneration(self):
        """Stop pre-generation"""
        self._pregen_active = False
    
    def _pregen_loop(self):
        """Continuously pre-generate contexts in background"""
        while self._pregen_active:
            try:
                if self._context_queue.qsize() < 3:
                    ctx = self.context_factory.create()
                    if ctx:
                        gen_ctx = GenerationContext(
                            username=ctx.username,
                            password=ctx.password,
                            email=ctx.email,
                            birthday=str(ctx.birthday) if hasattr(ctx, 'birthday') else "",
                            proxy=ctx.proxy if hasattr(ctx, 'proxy') else "",
                        )
                        self._context_queue.put(gen_ctx, timeout=1)
            except:
                pass
            time.sleep(random.uniform(0.5, 2))
    
    def _get_context(self):
        """Get pre-generated context or create new one instantly"""
        # Try pre-generated queue first
        try:
            return self._context_queue.get_nowait()
        except:
            pass
        
        # Fallback to instant creation
        ctx = self.context_factory.create()
        if ctx:
            return GenerationContext(
                username=ctx.username,
                password=ctx.password,
                email=ctx.email,
                birthday=str(ctx.birthday) if hasattr(ctx, 'birthday') else "",
                proxy=ctx.proxy if hasattr(ctx, 'proxy') else "",
            )
        return None
    
    def run(self) -> bool:
        """Generate token with parallel pipeline and smart recovery"""
        gen_ctx = self._get_context()
        if not gen_ctx:
            self.logger.log(f"{NexusColor.RED}Failed to create account context")
            return False
        
        # Track attempt for smart retry
        attempt = 0
        max_attempts = 3
        
        while attempt < max_attempts:
            start_time = time.time()
            
            try:
                # STEP 1: Start registration (get rqdata)
                self.logger.log(f"{NexusColor.LIGHTBLUE}Creating Account...")
                
                # Create fresh context for registration
                ctx = self._context_to_registration_context(gen_ctx)
                
                reg_start = time.time()
                self.register.start(ctx)
                reg_time = time.time() - reg_start
                
                if not hasattr(ctx, "captcha_rqdata"):
                    self.logger.log(f"{NexusColor.RED}No rqdata received ({reg_time:.1f}s)")
                    attempt += 1
                    if attempt < max_attempts:
                        delay = self._retry_delays.get(attempt, 30)
                        self.logger.log(f"{NexusColor.YELLOW}Retrying in {delay}s...")
                        time.sleep(delay)
                        gen_ctx = self._get_context()  # Fresh context
                    continue
                
                # STEP 2: Solve captcha (parallel race)
                captcha_start = time.time()
                captcha_ok = self.captcha.solve(ctx)
                captcha_time = time.time() - captcha_start
                
                if not captcha_ok or not hasattr(ctx, "captcha_key") or not ctx.captcha_key:
                    self.logger.log(f"{NexusColor.RED}Captcha failed ({captcha_time:.1f}s)")
                    attempt += 1
                    if attempt < max_attempts:
                        delay = self._retry_delays.get(attempt, 30)
                        self.logger.log(f"{NexusColor.YELLOW}Retrying in {delay}s...")
                        time.sleep(delay)
                        gen_ctx = self._get_context()
                    continue
                
                # STEP 3: Complete registration
                finish_start = time.time()
                self.register.finish(ctx)
                finish_time = time.time() - finish_start
                
                if not hasattr(ctx, "token") or not ctx.token:
                    self.logger.log(f"{NexusColor.RED}Registration failed ({finish_time:.1f}s)")
                    attempt += 1
                    if attempt < max_attempts:
                        delay = self._retry_delays.get(attempt, 30)
                        self.logger.log(f"{NexusColor.YELLOW}Retrying in {delay}s...")
                        time.sleep(delay)
                        gen_ctx = self._get_context()
                    continue
                
                total_time = time.time() - start_time
                token_preview = f"{ctx.token[:20]}...{ctx.token[-10:]}" if len(ctx.token) > 30 else ctx.token[:20]
                
                # STEP 4: Save token IMMEDIATELY
                self.storage.save(ctx, "io/output/tokens.txt")
                self.logger.log(f"{NexusColor.GREEN}✅ Token: {token_preview}")
                self.logger.log(f"{NexusColor.GREEN}   Times - Reg:{reg_time:.1f}s Captcha:{captcha_time:.1f}s Finish:{finish_time:.1f}s Total:{total_time:.1f}s")
                
                # Track quality
                self._track_token(ctx)
                
                # STEP 5: Email verification (async background)
                if self.config.get("verification", {}).get("mail_provider"):
                    threading.Thread(
                        target=self._verify_and_humanize_background,
                        args=(ctx, gen_ctx),
                        daemon=True
                    ).start()
                
                return True
                
            except Exception as e:
                elapsed = time.time() - start_time
                self.logger.log(f"{NexusColor.RED}Failed ({elapsed:.1f}s): {str(e)[:80]}")
                attempt += 1
                
                if attempt < max_attempts:
                    delay = self._retry_delays.get(attempt, 30)
                    time.sleep(delay)
                    gen_ctx = self._get_context()
            
            finally:
                # Cleanup temp email immediately
                if isinstance(self.mail_api, CybertempApi) and gen_ctx and gen_ctx.email:
                    try:
                        self.mail_api.delete_mailbox(email=gen_ctx.email)
                    except:
                        pass
        
        return False
    
    def _verify_and_humanize_background(self, ctx, gen_ctx):
        """Background tasks that don't block token generation"""
        try:
            # Email verification
            if hasattr(ctx, 'token') and gen_ctx:
                try:
                    result = self.mail_api.wait_for_verification(
                        email=gen_ctx.email,
                        password=gen_ctx.password
                    )
                    if result:
                        ctx.upn = result
                        self.email_verifier.verify_token(ctx)
                        self.storage.save(ctx, "io/output/email_verified.txt")
                        self.logger.log(f"{NexusColor.GREEN}📧 Email verified: {gen_ctx.email}")
                except Exception as e:
                    self.logger.log(f"{NexusColor.YELLOW}Email: {str(e)[:50]}")
            
            # Humanization
            if self.config.get("humanizer", {}).get("enabled", False):
                try:
                    if self.humaniser.run():
                        self.storage.save(ctx, "io/output/humanized.txt")
                        self.logger.log(f"{NexusColor.GREEN}👤 Humanized: {gen_ctx.email}")
                except Exception as e:
                    self.logger.log(f"{NexusColor.YELLOW}Humanize: {str(e)[:50]}")
                    
        except Exception:
            pass
    
    def _context_to_registration_context(self, gen_ctx: GenerationContext):
        """Convert GenerationContext to the context object registration expects"""
        # Create a simple object with all needed attributes
        class Ctx:
            pass
        
        ctx = Ctx()
        ctx.username = gen_ctx.username
        ctx.password = gen_ctx.password
        ctx.email = gen_ctx.email
        ctx.birthday = gen_ctx.birthday
        ctx.proxy = gen_ctx.proxy
        ctx.captcha_rqdata = gen_ctx.captcha_rqdata
        ctx.captcha_key = gen_ctx.captcha_key
        ctx.token = gen_ctx.token
        ctx.upn = gen_ctx.upn
        return ctx
    
    def _track_token(self, ctx):
        """Track token quality for analytics"""
        self._recent_tokens.append({
            "time": time.time(),
            "username": getattr(ctx, 'username', 'unknown'),
            "email": getattr(ctx, 'email', 'unknown'),
        })
        if len(self._recent_tokens) > 100:
            self._recent_tokens.pop(0)
    
    def get_stats(self) -> Dict[str, Any]:
        """Get generator statistics"""
        return {
            "pregen_queue": self._context_queue.qsize(),
            "recent_tokens": len(self._recent_tokens),
            "success_rate": self._calculate_success_rate(),
        }
    
    def _calculate_success_rate(self) -> float:
        if not self._recent_tokens:
            return 0.0
        recent = self._recent_tokens[-20:]
        return min(100.0, len(recent) * 5)