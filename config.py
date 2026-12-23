import os
import secrets

class Config:
    MONGO_URI  = os.environ.get("MONGO_URI", "mongodb://localhost:27017/erp_inventory")
    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    PDF_DIR    = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pdf")
    DEBUG      = os.environ.get("DEBUG", "false").lower() == "true"

    # Flask-Mail — overridden at runtime from DB settings page
    MAIL_SERVER         = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT           = int(os.environ.get("MAIL_PORT") or 587)
    MAIL_USE_TLS        = os.environ.get("MAIL_USE_TLS", "true").lower() == "true"
    MAIL_USE_SSL        = os.environ.get("MAIL_USE_SSL", "false").lower() == "true"
    MAIL_USERNAME       = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD       = os.environ.get("MAIL_PASSWORD", "")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", "")