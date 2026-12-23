"""
oauth.py
========
Phase 3 — Auth Upgrade
  - Google OAuth2 login
  - Microsoft / Azure AD OAuth2 login
  - Two-Factor Authentication (TOTP via pyotp)
  - Session timeout enforcement
"""

import pyotp
import qrcode
import io
import base64
import logging
from datetime import datetime, timedelta
from functools import wraps
from flask import (Blueprint, session, request, redirect, url_for,
                   flash, render_template, abort, g)
from db import db, users_col
from auth import hash_password
from config import Config

logger = logging.getLogger(__name__)

oauth_bp = Blueprint("oauth", __name__, url_prefix="/auth/sso")

totp_pending_col = db["totp_pending"]
oauth_states_col = db["oauth_states"]


# ── Session Timeout ───────────────────────────────────────────────

SESSION_TIMEOUT_MINUTES = 120  # 2 hours

def enforce_session_timeout(app):
    """Register before_request hook to expire idle sessions."""
    @app.before_request
    def _check_timeout():
        if not session.get("logged_in"):
            return
        last = session.get("last_active")
        if last:
            if isinstance(last, str):
                try:
                    last = datetime.fromisoformat(last)
                except Exception:
                    last = None
            if last and datetime.utcnow() - last > timedelta(minutes=SESSION_TIMEOUT_MINUTES):
                session.clear()
                flash("Your session has expired. Please log in again.", "warning")
                return redirect(url_for("auth.login"))
        session["last_active"] = datetime.utcnow().isoformat()


# ── TOTP Two-Factor Authentication ────────────────────────────────

def generate_totp_secret() -> str:
    return pyotp.random_base32()


def get_totp_uri(secret: str, username: str) -> str:
    return pyotp.totp.TOTP(secret).provisioning_uri(
        name=username, issuer_name="ERP Suite"
    )


def generate_qr_data_url(uri: str) -> str:
    """Generate a base64-encoded QR code PNG for the TOTP URI."""
    qr = qrcode.QRCode(version=1, box_size=6, border=2)
    qr.add_data(uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def verify_totp(secret: str, code: str) -> bool:
    totp = pyotp.TOTP(secret)
    return totp.verify(code, valid_window=1)


# ── TOTP Routes ────────────────────────────────────────────────────

@oauth_bp.route("/2fa/setup", methods=["GET", "POST"])
def setup_2fa():
    if not session.get("logged_in"):
        return redirect(url_for("auth.login"))
    username = session.get("username")
    user     = users_col.find_one({"username": username})
    if not user:
        abort(404)

    if request.method == "POST":
        code   = request.form.get("code", "").strip()
        secret = request.form.get("secret", "").strip()
        if verify_totp(secret, code):
            users_col.update_one(
                {"username": username},
                {"$set": {"totp_secret": secret, "totp_enabled": True,
                          "totp_enabled_at": datetime.utcnow()}}
            )
            session["totp_verified"] = True
            flash("Two-factor authentication enabled successfully.", "success")
            return redirect(url_for("auth.profile"))
        else:
            flash("Invalid verification code. Please try again.", "danger")

    secret  = user.get("totp_secret") or generate_totp_secret()
    uri     = get_totp_uri(secret, username)
    qr_url  = generate_qr_data_url(uri)
    # Store pending secret temporarily
    users_col.update_one({"username": username},
                         {"$set": {"totp_secret_pending": secret}})
    return render_template("auth/setup_2fa.html",
                           secret=secret, qr_url=qr_url, uri=uri)


@oauth_bp.route("/2fa/verify", methods=["GET", "POST"])
def verify_2fa():
    """Called after password login if user has 2FA enabled."""
    if not session.get("awaiting_2fa"):
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        code     = request.form.get("code", "").strip()
        username = session.get("pre_2fa_username")
        user     = users_col.find_one({"username": username})
        if user and verify_totp(user.get("totp_secret", ""), code):
            # Complete login
            from auth import ALL_PERMISSIONS, ROLE_DEFAULTS
            session.pop("awaiting_2fa", None)
            session.pop("pre_2fa_username", None)
            session["logged_in"]    = True
            session["username"]     = username
            session["role"]         = user.get("role", "viewer")
            session["permissions"]  = user.get("permissions", [])
            session["tenant_id"]    = user.get("tenant_id", "default")
            session["tenant_name"]  = user.get("tenant_name", "ERP Suite")
            session["totp_verified"] = True
            session["last_active"]  = datetime.utcnow().isoformat()
            flash(f"Welcome back, {user.get('full_name', username)}!", "success")
            return redirect(url_for("index"))
        else:
            flash("Invalid code. Please try again.", "danger")

    return render_template("auth/verify_2fa.html")


@oauth_bp.route("/2fa/disable", methods=["POST"])
def disable_2fa():
    if not session.get("logged_in"):
        return redirect(url_for("auth.login"))
    username = session.get("username")
    users_col.update_one(
        {"username": username},
        {"$set": {"totp_enabled": False, "totp_secret": None}}
    )
    session.pop("totp_verified", None)
    flash("Two-factor authentication disabled.", "success")
    return redirect(url_for("auth.profile"))


# ── Google OAuth2 ─────────────────────────────────────────────────

import os
import secrets as _secrets

def _get_google_oauth():
    """Build Authlib Google OAuth client."""
    try:
        from authlib.integrations.flask_client import OAuth
        oauth_registry = OAuth()
        google = oauth_registry.register(
            name="google",
            client_id=os.environ.get("GOOGLE_CLIENT_ID", ""),
            client_secret=os.environ.get("GOOGLE_CLIENT_SECRET", ""),
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email profile"},
        )
        return google
    except Exception as e:
        logger.warning(f"Google OAuth not configured: {e}")
        return None


@oauth_bp.route("/google/login")
def google_login():
    if not os.environ.get("GOOGLE_CLIENT_ID"):
        flash("Google login is not configured on this server.", "warning")
        return redirect(url_for("auth.login"))
    google = _get_google_oauth()
    redirect_uri = url_for("oauth.google_callback", _external=True)
    state = _secrets.token_hex(16)
    session["oauth_state"] = state
    return google.authorize_redirect(redirect_uri, state=state)


@oauth_bp.route("/google/callback")
def google_callback():
    if not os.environ.get("GOOGLE_CLIENT_ID"):
        return redirect(url_for("auth.login"))
    try:
        google = _get_google_oauth()
        token  = google.authorize_access_token()
        userinfo = token.get("userinfo") or google.userinfo()
        email    = userinfo.get("email", "")
        name     = userinfo.get("name", "")
        picture  = userinfo.get("picture", "")

        # Find or create user by email
        user = users_col.find_one({"email": email})
        if not user:
            flash("No ERP Suite account linked to this Google account. "
                  "Contact your administrator.", "warning")
            return redirect(url_for("auth.login"))

        if not user.get("is_active"):
            flash("Your account has been deactivated.", "danger")
            return redirect(url_for("auth.login"))

        _complete_oauth_login(user, provider="google")
        flash(f"Signed in with Google as {email}.", "success")
        return redirect(url_for("index"))

    except Exception as e:
        logger.error(f"Google OAuth callback error: {e}")
        flash("Google login failed. Please try again or use password login.", "danger")
        return redirect(url_for("auth.login"))


# ── Microsoft OAuth2 ──────────────────────────────────────────────

def _get_microsoft_oauth():
    try:
        from authlib.integrations.flask_client import OAuth
        tenant_id = os.environ.get("MICROSOFT_TENANT_ID", "common")
        oauth_registry = OAuth()
        ms = oauth_registry.register(
            name="microsoft",
            client_id=os.environ.get("MICROSOFT_CLIENT_ID", ""),
            client_secret=os.environ.get("MICROSOFT_CLIENT_SECRET", ""),
            server_metadata_url=(
                f"https://login.microsoftonline.com/{tenant_id}/v2.0/"
                f".well-known/openid-configuration"
            ),
            client_kwargs={"scope": "openid email profile User.Read"},
        )
        return ms
    except Exception as e:
        logger.warning(f"Microsoft OAuth not configured: {e}")
        return None


@oauth_bp.route("/microsoft/login")
def microsoft_login():
    if not os.environ.get("MICROSOFT_CLIENT_ID"):
        flash("Microsoft login is not configured on this server.", "warning")
        return redirect(url_for("auth.login"))
    ms = _get_microsoft_oauth()
    redirect_uri = url_for("oauth.microsoft_callback", _external=True)
    return ms.authorize_redirect(redirect_uri)


@oauth_bp.route("/microsoft/callback")
def microsoft_callback():
    if not os.environ.get("MICROSOFT_CLIENT_ID"):
        return redirect(url_for("auth.login"))
    try:
        ms    = _get_microsoft_oauth()
        token = ms.authorize_access_token()
        resp  = ms.get("https://graph.microsoft.com/v1.0/me", token=token)
        info  = resp.json()
        email = info.get("mail") or info.get("userPrincipalName", "")
        name  = info.get("displayName", "")

        user = users_col.find_one({"email": email})
        if not user:
            flash("No ERP Suite account linked to this Microsoft account.", "warning")
            return redirect(url_for("auth.login"))
        if not user.get("is_active"):
            flash("Your account has been deactivated.", "danger")
            return redirect(url_for("auth.login"))

        _complete_oauth_login(user, provider="microsoft")
        flash(f"Signed in with Microsoft as {email}.", "success")
        return redirect(url_for("index"))

    except Exception as e:
        logger.error(f"Microsoft OAuth callback error: {e}")
        flash("Microsoft login failed. Please try again.", "danger")
        return redirect(url_for("auth.login"))


def _complete_oauth_login(user: dict, provider: str):
    """Complete the login session setup after OAuth verification."""
    session.clear()
    session["logged_in"]   = True
    session["username"]    = user["username"]
    session["role"]        = user.get("role", "viewer")
    session["permissions"] = user.get("permissions", [])
    session["tenant_id"]   = user.get("tenant_id", "default")
    session["tenant_name"] = user.get("tenant_name", "ERP Suite")
    session["oauth_provider"] = provider
    session["last_active"] = datetime.utcnow().isoformat()
    # Update last login
    users_col.update_one(
        {"username": user["username"]},
        {"$set": {"last_login": datetime.utcnow(),
                  "last_login_provider": provider}}
    )
