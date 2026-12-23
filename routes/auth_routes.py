from flask import (
    Blueprint, render_template, request, redirect,
    url_for, flash, session
)
from datetime import datetime
from bson import ObjectId

from db import users_col
from auth import (
    hash_password, verify_password, login_user, logout_user,
    ensure_admin_exists, login_required, admin_required,
    ALL_PERMISSIONS, ROLE_DEFAULTS, ROLE_LABELS
)

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


# ── Login ─────────────────────────────────────────────────────────────────────
@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    ensure_admin_exists()
    if session.get("logged_in"):
        return redirect(url_for("index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        user = users_col.find_one({"username": username})
        if not user:
            flash("Invalid username or password.", "danger")
            return render_template("auth/login.html")
        if not user.get("is_active", True):
            flash("Your account has been deactivated. Contact your administrator.", "warning")
            return render_template("auth/login.html")
        if not verify_password(password, user.get("password", "")):
            flash("Invalid username or password.", "danger")
            return render_template("auth/login.html")

        # 2FA check
        if user.get("totp_enabled") and user.get("totp_secret"):
            session["awaiting_2fa"]     = True
            session["pre_2fa_username"] = user["username"]
            return redirect(url_for("oauth.verify_2fa"))

        login_user(user)
        users_col.update_one({"_id": user["_id"]}, {"$set": {"last_login": datetime.utcnow()}})
        flash(f"Welcome back, {user.get('full_name', username)}!", "success")
        next_page = request.form.get("next") or url_for("index")
        return redirect(next_page)
    return render_template("auth/login.html", next=request.args.get("next", ""))


# ── Logout ────────────────────────────────────────────────────────────────────
@auth_bp.route("/logout")
def logout():
    name = session.get("full_name", "User")
    logout_user()
    flash(f"Goodbye, {name}! You have been logged out.", "info")
    return redirect(url_for("auth.login"))


# ── Forgot Password ───────────────────────────────────────────────────────────
@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if session.get("logged_in"):
        return redirect(url_for("index"))
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        user = users_col.find_one(
            {"$or": [{"username": identifier.lower()}, {"email": identifier}]}
        )
        if not user:
            flash("If an account with that username or email exists, a reset link has been sent.", "info")
            return render_template("auth/forgot_password.html")
        import secrets
        from datetime import timedelta
        token  = secrets.token_urlsafe(32)
        expiry = datetime.utcnow() + timedelta(hours=1)
        users_col.update_one(
            {"_id": user["_id"]},
            {"$set": {"reset_token": token, "reset_token_expiry": expiry}}
        )
        reset_url  = url_for("auth.reset_password", token=token, _external=True)
        user_email = user.get("email", "")
        mail_sent  = False
        mail_error = None
        if user_email:
            from mailer import send_password_reset_email, is_mail_configured
            if is_mail_configured():
                result = send_password_reset_email(user_email, user.get("username", ""), reset_url)
                if result["ok"]:
                    mail_sent = True
                else:
                    mail_error = result.get("message", "Unknown mail error.")
            else:
                mail_error = "no_config"
        else:
            mail_error = "no_email"
        return render_template("auth/forgot_password.html",
                               reset_url=reset_url, mail_sent=mail_sent,
                               mail_error=mail_error, user_email=user_email,
                               username=user.get("username", ""))
    return render_template("auth/forgot_password.html")


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    if session.get("logged_in"):
        return redirect(url_for("index"))
    from datetime import datetime as dt
    user = users_col.find_one({"reset_token": token})
    if not user:
        flash("Invalid or expired reset link.", "danger")
        return redirect(url_for("auth.forgot_password"))
    expiry = user.get("reset_token_expiry")
    if expiry and dt.utcnow() > expiry:
        users_col.update_one({"_id": user["_id"]}, {"$unset": {"reset_token": "", "reset_token_expiry": ""}})
        flash("Reset link has expired. Please request a new one.", "warning")
        return redirect(url_for("auth.forgot_password"))
    if request.method == "POST":
        new_pw     = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")
        if len(new_pw) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return render_template("auth/reset_password.html", token=token)
        if new_pw != confirm_pw:
            flash("Passwords do not match.", "danger")
            return render_template("auth/reset_password.html", token=token)
        users_col.update_one(
            {"_id": user["_id"]},
            {"$set":   {"password": hash_password(new_pw)},
             "$unset": {"reset_token": "", "reset_token_expiry": ""}}
        )
        flash("Password reset successfully! Please log in.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/reset_password.html", token=token, username=user.get("username", ""))


# ── User List ─────────────────────────────────────────────────────────────────
@auth_bp.route("/users")
@login_required
@admin_required
def user_list():
    users = list(users_col.find({}, {"password": 0}))
    for u in users:
        u["_id"] = str(u["_id"])
        label, color = ROLE_LABELS.get(u.get("role", "viewer"), ("Viewer", "secondary"))
        u["role_label"] = label
        u["role_color"] = color
    return render_template("auth/user_list.html", users=users, role_labels=ROLE_LABELS)


@auth_bp.route("/users/create", methods=["GET", "POST"])
@login_required
@admin_required
def create_user():
    if request.method == "POST":
        username  = request.form.get("username", "").strip().lower()
        full_name = request.form.get("full_name", "").strip()
        email     = request.form.get("email", "").strip()
        password  = request.form.get("password", "")
        role      = request.form.get("role", "viewer")
        perms     = request.form.getlist("permissions")
        if not username or not password:
            flash("Username and password are required.", "danger")
            return render_template("auth/user_form.html", user={}, all_permissions=ALL_PERMISSIONS,
                                   role_defaults=ROLE_DEFAULTS, role_labels=ROLE_LABELS, roles=ROLE_LABELS, edit=False)
        if users_col.find_one({"username": username}):
            flash(f"Username '{username}' is already taken.", "danger")
            return render_template("auth/user_form.html", user={}, all_permissions=ALL_PERMISSIONS,
                                   role_defaults=ROLE_DEFAULTS, role_labels=ROLE_LABELS, roles=ROLE_LABELS, edit=False)
        users_col.insert_one({
            "username": username, "full_name": full_name, "email": email,
            "password": hash_password(password), "role": role,
            "permissions": perms, "is_active": True,
            "created_at": datetime.utcnow(), "created_by": session.get("username"),
        })
        flash(f"User '{username}' created successfully!", "success")
        return redirect(url_for("auth.user_list"))
    return render_template("auth/user_form.html", user={}, all_permissions=ALL_PERMISSIONS,
                           role_defaults=ROLE_DEFAULTS, role_labels=ROLE_LABELS, roles=ROLE_LABELS, edit=False)


@auth_bp.route("/users/<user_id>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def edit_user(user_id):
    try:
        obj_id = ObjectId(user_id)
    except Exception:
        flash("Invalid user ID.", "danger")
        return redirect(url_for("auth.user_list"))
    user = users_col.find_one({"_id": obj_id}, {"password": 0})
    if not user:
        flash("User not found.", "danger")
        return redirect(url_for("auth.user_list"))
    user["_id"] = str(user["_id"])
    if request.method == "POST":
        update = {
            "full_name":   request.form.get("full_name", "").strip(),
            "email":       request.form.get("email", "").strip(),
            "role":        request.form.get("role", "viewer"),
            "permissions": request.form.getlist("permissions"),
            "is_active":   request.form.get("is_active") == "on",
        }
        new_pw = request.form.get("new_password", "")
        if new_pw:
            if len(new_pw) < 6:
                flash("Password must be at least 6 characters.", "danger")
                return render_template("auth/user_form.html", user=user, all_permissions=ALL_PERMISSIONS,
                                       role_defaults=ROLE_DEFAULTS, role_labels=ROLE_LABELS, roles=ROLE_LABELS, edit=True)
            update["password"] = hash_password(new_pw)
        users_col.update_one({"_id": obj_id}, {"$set": update})
        flash(f"User '{user['username']}' updated.", "success")
        return redirect(url_for("auth.user_list"))
    return render_template("auth/user_form.html", user=user, all_permissions=ALL_PERMISSIONS,
                           role_defaults=ROLE_DEFAULTS, role_labels=ROLE_LABELS, roles=ROLE_LABELS, edit=True)


@auth_bp.route("/users/<user_id>/toggle", methods=["POST"])
@login_required
@admin_required
def toggle_user(user_id):
    try:
        obj_id = ObjectId(user_id)
    except Exception:
        flash("Invalid user ID.", "danger")
        return redirect(url_for("auth.user_list"))
    user = users_col.find_one({"_id": obj_id})
    if user and user.get("username") == "admin":
        flash("Cannot deactivate the admin account.", "warning")
        return redirect(url_for("auth.user_list"))
    if user:
        users_col.update_one({"_id": obj_id}, {"$set": {"is_active": not user.get("is_active", True)}})
        flash("User status updated.", "success")
    return redirect(url_for("auth.user_list"))


@auth_bp.route("/users/<user_id>/delete", methods=["POST"])
@login_required
@admin_required
def delete_user(user_id):
    try:
        obj_id = ObjectId(user_id)
    except Exception:
        flash("Invalid user ID.", "danger")
        return redirect(url_for("auth.user_list"))
    user = users_col.find_one({"_id": obj_id})
    if user and user.get("username") == "admin":
        flash("Cannot delete the admin account.", "warning")
        return redirect(url_for("auth.user_list"))
    users_col.delete_one({"_id": obj_id})
    flash("User deleted.", "success")
    return redirect(url_for("auth.user_list"))


# ── Profile ───────────────────────────────────────────────────────────────────
@auth_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user = users_col.find_one({"username": session.get("username")}, {"password": 0})
    if not user:
        return redirect(url_for("auth.logout"))
    user["_id"] = str(user["_id"])
    if request.method == "POST":
        action = request.form.get("action")
        if action == "update_profile":
            users_col.update_one(
                {"username": session.get("username")},
                {"$set": {"full_name": request.form.get("full_name", "").strip(),
                          "email":     request.form.get("email", "").strip()}}
            )
            session["full_name"] = request.form.get("full_name", "").strip()
            flash("Profile updated successfully!", "success")
        elif action == "change_password":
            current = request.form.get("current_password", "")
            new_pw  = request.form.get("new_password", "")
            confirm = request.form.get("confirm_password", "")
            full_user = users_col.find_one({"username": session.get("username")})
            if not verify_password(current, full_user.get("password", "")):
                flash("Current password is incorrect.", "danger")
            elif len(new_pw) < 6:
                flash("New password must be at least 6 characters.", "danger")
            elif new_pw != confirm:
                flash("New passwords do not match.", "danger")
            else:
                users_col.update_one({"username": session.get("username")},
                                     {"$set": {"password": hash_password(new_pw)}})
                flash("Password changed successfully!", "success")
        return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html", user=user)


# ── SMTP Mail Settings ────────────────────────────────────────────────────────
@auth_bp.route("/mail-settings", methods=["GET", "POST"])
@login_required
@admin_required
def mail_settings():
    from mailer import get_mail_config, save_mail_config, send_email, is_mail_configured, diagnose_smtp, PROVIDER_PRESETS

    config      = get_mail_config()
    test_result = None
    diag_result = None

    if request.method == "POST":
        action = request.form.get("action")

        if action == "save":
            data = {
                "mail_server":         request.form.get("mail_server", "").strip(),
                "mail_port":           int(request.form.get("mail_port", 587) or 587),
                "mail_use_tls":        request.form.get("mail_use_tls") == "on",
                "mail_use_ssl":        request.form.get("mail_use_ssl") == "on",
                "mail_username":       request.form.get("mail_username", "").strip(),
                "mail_password":       request.form.get("mail_password", ""),
                "mail_default_sender": request.form.get("mail_default_sender", "").strip(),
                "updated_at":          datetime.utcnow(),
            }
            # Keep old password if field left blank
            if not data["mail_password"] and config.get("mail_password"):
                data["mail_password"] = config["mail_password"]
            save_mail_config(data)
            flash("Mail settings saved!", "success")
            return redirect(url_for("auth.mail_settings"))

        elif action == "test":
            test_to = request.form.get("test_email", "").strip()
            if not test_to:
                flash("Enter a recipient email to send a test.", "warning")
            else:
                result = send_email(
                    test_to,
                    "ERP Suite — SMTP Test Email",
                    "<h2 style='font-family:Arial'>✅ SMTP is working!</h2>"
                    "<p>Your ERP Suite mail configuration is correct.</p>",
                    "SMTP Test: Your ERP mail configuration is working correctly."
                )
                test_result = result
                if result["ok"]:
                    flash(f"✅ Test email sent to {test_to} successfully!", "success")
                else:
                    flash(f"❌ {result.get('message', 'Unknown error')}", "danger")

        elif action == "diagnose":
            diag_result = diagnose_smtp()

    config = get_mail_config()
    return render_template("auth/mail_settings.html",
                           config=config,
                           mail_configured=is_mail_configured(),
                           test_result=test_result,
                           diag_result=diag_result,
                           presets=PROVIDER_PRESETS)
