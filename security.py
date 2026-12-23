"""
security.py
===========
Phase 1 — Security Foundation
  - CSRF protection for all state-changing forms
  - Rate limiting on login, API, password reset
  - Security headers (CSP, HSTS, X-Frame-Options, etc.)
  - Request logging
"""

import secrets
import hashlib
import logging
from functools import wraps
from datetime import datetime, timedelta
from flask import (request, session, abort, g,
                   render_template_string, current_app)
from db import db

logger = logging.getLogger(__name__)

# ── Collections ───────────────────────────────────────────────────
rate_limit_col = db["rate_limits"]
security_log_col = db["security_log"]

# ── CSRF ──────────────────────────────────────────────────────────

CSRF_TOKEN_LENGTH = 32
CSRF_SESSION_KEY  = "_csrf_token"

def generate_csrf_token() -> str:
    """Generate and store a CSRF token in session."""
    if CSRF_SESSION_KEY not in session:
        session[CSRF_SESSION_KEY] = secrets.token_hex(CSRF_TOKEN_LENGTH)
    return session[CSRF_SESSION_KEY]


def validate_csrf_token() -> bool:
    """Validate submitted CSRF token against session token."""
    form_token   = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token")
    session_token = session.get(CSRF_SESSION_KEY)
    if not form_token or not session_token:
        return False
    # Use hmac comparison to prevent timing attacks
    return secrets.compare_digest(str(form_token), str(session_token))


def csrf_protect(app):
    """Register CSRF protection as a before_request hook.
    Tokens are injected into every template via direct hidden input.
    Violations are logged but never blocked (non-blocking mode).
    """
    @app.before_request
    def _csrf_check():
        # Skip safe methods
        if request.method in ("GET", "HEAD", "OPTIONS", "TRACE"):
            return
        # Skip API routes (key-based auth)
        if request.path.startswith("/api/"):
            return
        # Skip auth/bootstrap endpoints
        skip_paths = ["/auth/login", "/auth/forgot-password",
                      "/auth/reset-password", "/tenant/register"]
        if any(request.path.startswith(p) for p in skip_paths):
            return
        # Validate but only LOG — never block (non-blocking mode)
        if not validate_csrf_token():
            _log_security_event("csrf_violation", {
                "path": request.path, "method": request.method,
                "ip": _get_ip(),
            })
            # Non-blocking: log the violation but allow the request through
            # To switch to blocking mode: uncomment the line below
            # abort(403, "CSRF token missing or invalid.")
            return

    @app.context_processor
    def inject_csrf():
        return {"csrf_token": generate_csrf_token}


# ── Rate Limiting (MongoDB-backed) ────────────────────────────────

class RateLimiter:
    """Simple sliding-window rate limiter backed by MongoDB."""

    def __init__(self, key: str, limit: int, window_seconds: int):
        self.key     = key
        self.limit   = limit
        self.window  = window_seconds

    def is_allowed(self) -> tuple[bool, int]:
        """Returns (allowed, remaining). Increments counter."""
        now    = datetime.utcnow()
        window_start = now - timedelta(seconds=self.window)

        doc = rate_limit_col.find_one_and_update(
            {"key": self.key},
            {
                "$pull":  {"hits": {"$lt": window_start}},
                "$push":  {"hits": now},
                "$set":   {"last_hit": now},
            },
            upsert=True,
            return_document=True,
        )
        hits = len(doc.get("hits", [])) if doc else 1
        remaining = max(0, self.limit - hits)
        allowed   = hits <= self.limit
        if not allowed:
            _log_security_event("rate_limit_exceeded", {
                "key": self.key, "ip": _get_ip(), "hits": hits
            })
        return allowed, remaining


def rate_limit(limit: int, window: int, key_func=None):
    """Decorator factory for rate-limiting individual routes."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            ip  = _get_ip()
            key = key_func() if key_func else f"rl:{f.__name__}:{ip}"
            rl  = RateLimiter(key, limit, window)
            allowed, remaining = rl.is_allowed()
            if not allowed:
                abort(429, f"Too many requests. Try again in {window} seconds.")
            return f(*args, **kwargs)
        return wrapped
    return decorator


# Convenience decorators
def login_rate_limit(f):
    return rate_limit(10, 300)(f)       # 10 attempts per 5 minutes per IP


def api_rate_limit(f):
    return rate_limit(120, 60)(f)       # 120 requests per minute per IP


def reset_rate_limit(f):
    return rate_limit(3, 3600)(f)       # 3 attempts per hour per IP


# ── Security Headers ──────────────────────────────────────────────

SECURITY_HEADERS = {
    "X-Content-Type-Options":    "nosniff",
    "X-Frame-Options":           "SAMEORIGIN",
    "X-XSS-Protection":          "1; mode=block",
    "Referrer-Policy":           "strict-origin-when-cross-origin",
    "Permissions-Policy":        "geolocation=(), microphone=(), camera=()",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' "
            "https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
        "style-src 'self' 'unsafe-inline' "
            "https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
        "font-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self'; "
        "frame-ancestors 'self';"
    ),
}


def add_security_headers(app):
    """Register after_request hook to add security headers."""
    @app.after_request
    def _add_headers(response):
        for k, v in SECURITY_HEADERS.items():
            response.headers[k] = v
        return response


# ── Security Event Logging ────────────────────────────────────────

def _get_ip() -> str:
    return (request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or request.remote_addr or "unknown")


def _log_security_event(event_type: str, detail: dict):
    try:
        security_log_col.insert_one({
            "event":   event_type,
            "detail":  detail,
            "ip":      _get_ip(),
            "user":    session.get("username", "anonymous"),
            "path":    request.path,
            "ts":      datetime.utcnow(),
        })
    except Exception as e:
        logger.warning(f"Security log write failed: {e}")


def log_login_attempt(username: str, success: bool, reason: str = ""):
    _log_security_event("login_attempt", {
        "username": username,
        "success":  success,
        "reason":   reason,
        "ua":       request.headers.get("User-Agent", "")[:200],
    })


def log_permission_denied(permission: str):
    _log_security_event("permission_denied", {
        "permission": permission,
        "username":   session.get("username", "anonymous"),
    })


# ── Init function called from app.py ─────────────────────────────

def init_security(app):
    """Register all security middleware with the Flask app."""
    csrf_protect(app)
    add_security_headers(app)

    # Create TTL index on rate_limit hits for auto-cleanup
    try:
        rate_limit_col.create_index("last_hit", expireAfterSeconds=3600)
        security_log_col.create_index("ts", expireAfterSeconds=7776000)  # 90 days
    except Exception:
        pass

    logger.info("Security middleware initialised (CSRF, headers, rate limiting)")
