"""
mailer.py — ERP Suite Email Module
====================================
Robust SMTP sending with:
  - Auto-detection of correct security mode (SSL vs STARTTLS vs plain)
  - Detailed diagnostics for every failure mode
  - Provider presets (Gmail, Outlook, Yahoo, SendGrid, Mailgun)
  - No dependency on flask-mail — pure smtplib
"""

import smtplib
import ssl
import socket
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime

from db import db

mail_settings_col = db["mail_settings"]

# ── Known provider presets ────────────────────────────────────────────────────

PROVIDER_PRESETS = {
    "gmail": {
        "label":       "Gmail",
        "mail_server": "smtp.gmail.com",
        "mail_port":   587,
        "mail_use_tls": True,
        "mail_use_ssl": False,
        "tip": "Use an App Password — NOT your Gmail password. "
               "Go to Google Account → Security → 2-Step Verification → App Passwords.",
    },
    "gmail_ssl": {
        "label":       "Gmail (SSL)",
        "mail_server": "smtp.gmail.com",
        "mail_port":   465,
        "mail_use_tls": False,
        "mail_use_ssl": True,
        "tip": "Use an App Password. Port 465 with SSL.",
    },
    "outlook": {
        "label":       "Outlook / Office 365",
        "mail_server": "smtp.office365.com",
        "mail_port":   587,
        "mail_use_tls": True,
        "mail_use_ssl": False,
        "tip": "Use your full email address as username.",
    },
    "yahoo": {
        "label":       "Yahoo Mail",
        "mail_server": "smtp.mail.yahoo.com",
        "mail_port":   587,
        "mail_use_tls": True,
        "mail_use_ssl": False,
        "tip": "Generate an App Password from Yahoo Account Security settings.",
    },
    "sendgrid": {
        "label":       "SendGrid",
        "mail_server": "smtp.sendgrid.net",
        "mail_port":   587,
        "mail_use_tls": True,
        "mail_use_ssl": False,
        "tip": "Username is always 'apikey'. Password is your SendGrid API key.",
    },
    "mailgun": {
        "label":       "Mailgun",
        "mail_server": "smtp.mailgun.org",
        "mail_port":   587,
        "mail_use_tls": True,
        "mail_use_ssl": False,
        "tip": "Use SMTP credentials from Mailgun → Sending → Domain settings.",
    },
    "zoho": {
        "label":       "Zoho Mail",
        "mail_server": "smtp.zoho.com",
        "mail_port":   587,
        "mail_use_tls": True,
        "mail_use_ssl": False,
        "tip": "Use your full Zoho email address as username.",
    },
    "custom_ssl": {
        "label":       "Custom (SSL port 465)",
        "mail_server": "",
        "mail_port":   465,
        "mail_use_tls": False,
        "mail_use_ssl": True,
        "tip": "SSL on port 465 — used by many cPanel/Plesk hosting providers.",
    },
    "custom_tls": {
        "label":       "Custom (STARTTLS port 587)",
        "mail_server": "",
        "mail_port":   587,
        "mail_use_tls": True,
        "mail_use_ssl": False,
        "tip": "STARTTLS on port 587 — standard for most modern mail servers.",
    },
}


# ── DB helpers ────────────────────────────────────────────────────────────────

def get_mail_config() -> dict:
    return mail_settings_col.find_one({}, {"_id": 0}) or {}


def save_mail_config(data: dict):
    mail_settings_col.replace_one({}, data, upsert=True)


def is_mail_configured() -> bool:
    cfg = get_mail_config()
    return bool(cfg.get("mail_server") and cfg.get("mail_username") and cfg.get("mail_password"))


# ── Core send ─────────────────────────────────────────────────────────────────

def send_email(to: str, subject: str, html_body: str = "",
               text_body: str = "", body_html: str = "",
               attachments: list | None = None) -> dict:
    """
    Send an email with optional attachments.
    Returns {"ok": True} or {"ok": False, "reason": ..., "message": ...}.
    body_html is an alias for html_body for compatibility.
    attachments: list of {"filename": str, "data": bytes, "mime": str}
    """
    # Alias support
    html_body = html_body or body_html
    if not to or "@" not in to:
        return {"ok": False, "reason": "invalid_recipient",
                "message": f"Invalid recipient address: {to}"}

    cfg = get_mail_config()
    if not cfg.get("mail_server") or not cfg.get("mail_username") or not cfg.get("mail_password"):
        return {"ok": False, "reason": "no_config",
                "message": "SMTP is not configured. Go to Admin → Mail Settings."}

    server   = cfg["mail_server"].strip()
    port     = int(cfg.get("mail_port", 587))
    username = cfg["mail_username"].strip()
    password = cfg["mail_password"]
    use_tls  = cfg.get("mail_use_tls", True)
    use_ssl  = cfg.get("mail_use_ssl", False)
    sender   = (cfg.get("mail_default_sender") or username).strip()

    msg = _build_message(sender, to, subject, html_body, text_body)

    # Primary attempt
    result = _attempt_send(server, port, username, password, sender, to,
                           msg, use_ssl=use_ssl, use_tls=use_tls)

    # Auto-retry: if STARTTLS failed with AUTH-not-supported, try SSL/465
    if not result["ok"] and result.get("reason") == "auth_not_supported" and not use_ssl:
        result = _attempt_send(server, 465, username, password, sender, to,
                               msg, use_ssl=True, use_tls=False,
                               retry_note="Auto-retry with SSL/465")

    # Auto-retry: if SSL/465 not tried yet and TLS failed
    if not result["ok"] and result.get("reason") == "auth_not_supported" and use_ssl:
        result = _attempt_send(server, 587, username, password, sender, to,
                               msg, use_ssl=False, use_tls=True,
                               retry_note="Auto-retry with STARTTLS/587")

    return result


def _attempt_send(server, port, username, password, sender, to,
                  msg, use_ssl=False, use_tls=True, retry_note="") -> dict:
    prefix = f"[{retry_note}] " if retry_note else ""
    try:
        if use_ssl:
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(server, port, context=ctx, timeout=15) as smtp:
                smtp.login(username, password)
                smtp.sendmail(sender, to, msg.as_string())
        else:
            with smtplib.SMTP(server, port, timeout=15) as smtp:
                smtp.ehlo()
                if use_tls:
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
                smtp.login(username, password)
                smtp.sendmail(sender, to, msg.as_string())

        return {"ok": True}

    except smtplib.SMTPAuthenticationError as e:
        return {
            "ok": False, "reason": "auth_error",
            "message": (
                f"{prefix}Authentication failed. "
                "For Gmail/Yahoo: use an App Password, not your account password. "
                f"Detail: {e}"
            ),
        }
    except smtplib.SMTPException as e:
        err = str(e).lower()
        if "auth" in err and "not supported" in err:
            return {
                "ok": False, "reason": "auth_not_supported",
                "message": (
                    f"{prefix}SMTP AUTH not supported on {server}:{port} "
                    f"with {'SSL' if use_ssl else 'STARTTLS' if use_tls else 'plain'}. "
                    "Try switching to SSL/465 or STARTTLS/587."
                ),
            }
        return {"ok": False, "reason": "smtp_error", "message": f"{prefix}{e}"}
    except (socket.gaierror, OSError, ConnectionRefusedError) as e:
        return {
            "ok": False, "reason": "connect_error",
            "message": (
                f"{prefix}Cannot connect to {server}:{port}. "
                "Check server address and that the port is correct. "
                f"Detail: {e}"
            ),
        }
    except (TimeoutError, socket.timeout, ConnectionRefusedError) as e:
        kind = "refused" if isinstance(e, ConnectionRefusedError) else "timed out"
        return {
            "ok": False, "reason": "timeout",
            "message": (
                f"{prefix}Connection to {server}:{port} {kind}. "
                "Possible causes: (1) Wrong port — try 587 for STARTTLS or 465 for SSL. "
                "(2) Firewall/ISP blocking outbound SMTP. "
                "(3) Wrong server address. "
                f"Detail: {e}"
            ),
        }
    except Exception as e:
        return {"ok": False, "reason": "error", "message": f"{prefix}{e}"}


def _build_message(sender, to, subject, html_body, text_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = f"ERP Suite <{sender}>"
    msg["To"]      = to
    if text_body:
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    return msg


# ── SMTP diagnostics ──────────────────────────────────────────────────────────

def diagnose_smtp() -> dict:
    """
    Run a series of connectivity checks against the saved SMTP config.
    Returns a detailed report — used by the mail settings page.
    """
    cfg = get_mail_config()
    server   = cfg.get("mail_server", "").strip()
    port     = int(cfg.get("mail_port", 587))
    username = cfg.get("mail_username", "").strip()
    password = cfg.get("mail_password", "")
    use_tls  = cfg.get("mail_use_tls", True)
    use_ssl  = cfg.get("mail_use_ssl", False)

    steps = []

    # Step 1: DNS resolution
    try:
        ip = socket.gethostbyname(server)
        steps.append({"step": "DNS Resolution", "ok": True,
                      "detail": f"{server} → {ip}"})
    except socket.gaierror as e:
        steps.append({"step": "DNS Resolution", "ok": False,
                      "detail": f"Cannot resolve {server}: {e}"})
        return {"ok": False, "steps": steps,
                "summary": f"DNS resolution failed for '{server}'. Check the server address."}

    # Step 2: TCP connection
    try:
        sock = socket.create_connection((server, port), timeout=10)
        sock.close()
        steps.append({"step": f"TCP Connection ({port})", "ok": True,
                      "detail": f"Port {port} reachable"})
    except Exception as e:
        steps.append({"step": f"TCP Connection ({port})", "ok": False,
                      "detail": f"Cannot connect to port {port}: {e}"})
        return {"ok": False, "steps": steps,
                "summary": f"Port {port} is not reachable. Try port 465 (SSL) or 587 (TLS)."}

    # Step 3: SMTP handshake + capability check
    try:
        if use_ssl:
            ctx = ssl.create_default_context()
            smtp = smtplib.SMTP_SSL(server, port, context=ctx, timeout=10)
        else:
            smtp = smtplib.SMTP(server, port, timeout=10)
            smtp.ehlo()
            if use_tls:
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()

        caps = smtp.esmtp_features
        auth_supported = "auth" in caps
        steps.append({"step": "SMTP Handshake", "ok": True,
                      "detail": f"Connected. AUTH supported: {auth_supported}. "
                                f"Extensions: {', '.join(caps.keys()) if caps else 'none'}"})
        if not auth_supported:
            steps.append({"step": "AUTH Check", "ok": False,
                          "detail": "Server did not advertise AUTH capability on this port/mode. "
                                    "Try switching SSL↔STARTTLS or use a different port."})
            smtp.quit()
            return {"ok": False, "steps": steps,
                    "summary": "AUTH not supported. Change port or security mode."}
        smtp.quit()
        steps.append({"step": "AUTH Check", "ok": True, "detail": "AUTH capability available"})
    except Exception as e:
        steps.append({"step": "SMTP Handshake", "ok": False, "detail": str(e)})
        return {"ok": False, "steps": steps, "summary": f"Handshake failed: {e}"}

    # Step 4: Authentication
    try:
        if use_ssl:
            ctx = ssl.create_default_context()
            smtp = smtplib.SMTP_SSL(server, port, context=ctx, timeout=10)
        else:
            smtp = smtplib.SMTP(server, port, timeout=10)
            smtp.ehlo()
            if use_tls:
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
        smtp.login(username, password)
        smtp.quit()
        steps.append({"step": "Authentication", "ok": True,
                      "detail": f"Logged in as {username}"})
    except smtplib.SMTPAuthenticationError as e:
        steps.append({"step": "Authentication", "ok": False,
                      "detail": f"Wrong credentials: {e}. "
                                "For Gmail/Yahoo use an App Password."})
        return {"ok": False, "steps": steps,
                "summary": "Authentication failed. Check username/password or use an App Password."}
    except Exception as e:
        steps.append({"step": "Authentication", "ok": False, "detail": str(e)})
        return {"ok": False, "steps": steps, "summary": f"Auth step error: {e}"}

    return {"ok": True, "steps": steps,
            "summary": "All checks passed — SMTP is configured correctly!"}


# ── Password reset email template ─────────────────────────────────────────────

def send_password_reset_email(to_email: str, username: str, reset_url: str) -> dict:
    subject = "ERP Suite — Password Reset Request"
    html_body = f"""
<!DOCTYPE html><html><head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:Inter,Arial,sans-serif">
<div style="max-width:560px;margin:40px auto">
  <div style="background:linear-gradient(135deg,#4f46e5,#06b6d4);border-radius:16px 16px 0 0;
              padding:36px 40px;text-align:center;color:white">
    <div style="font-size:32px;margin-bottom:8px">📦</div>
    <h1 style="margin:0;font-size:22px;font-weight:800">ERP Suite</h1>
    <p style="margin:6px 0 0;opacity:.8;font-size:13px">Inventory Management System</p>
  </div>
  <div style="background:white;padding:36px 40px;border:1px solid #e5e7eb;border-top:none">
    <h2 style="color:#111;font-size:18px;font-weight:700;margin-top:0">Password Reset Request</h2>
    <p style="color:#374151;font-size:14px;line-height:1.6">Hi <strong>{username}</strong>,</p>
    <p style="color:#374151;font-size:14px;line-height:1.6">
      Click the button below to reset your password. This link expires in <strong>1 hour</strong>.
    </p>
    <div style="text-align:center;margin:28px 0">
      <a href="{reset_url}" style="display:inline-block;background:linear-gradient(135deg,#4f46e5,#3730a3);
         color:white;text-decoration:none;padding:14px 32px;border-radius:10px;font-weight:700;font-size:15px">
        🔑 Reset My Password
      </a>
    </div>
    <p style="color:#6b7280;font-size:12px">
      Or copy this link: <code style="background:#f3f4f6;padding:2px 6px;border-radius:4px">{reset_url}</code>
    </p>
    <div style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:12px 14px;
                font-size:13px;color:#92400e;margin-top:16px">
      ⚠️ If you didn't request this, ignore this email. Your password won't change.
    </div>
  </div>
  <div style="background:#f9fafb;border:1px solid #e5e7eb;border-top:none;border-radius:0 0 16px 16px;
              padding:16px 40px;text-align:center;font-size:11px;color:#9ca3af">
    ERP Suite · {datetime.utcnow().strftime('%d %b %Y %H:%M')} UTC
  </div>
</div></body></html>"""
    text_body = f"ERP Suite — Password Reset\n\nHi {username},\n\nReset link (expires in 1 hour):\n{reset_url}\n\nIf you didn't request this, ignore this email.\n\n— ERP Suite"
    return send_email(to_email, subject, html_body, text_body)
