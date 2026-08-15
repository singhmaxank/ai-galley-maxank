from functools import wraps

from flask import Blueprint, render_template, redirect, url_for, request, flash, current_app
from flask_login import login_required, current_user

from extensions import db
from models import User, Event
import google_drive
import tasks

bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash("Admin access required.", "error")
            return redirect(url_for("auth.login"))
        return f(*args, **kwargs)
    return wrapper


@bp.route("/debug/drive-check")
@login_required
@admin_required
def debug_drive_check():
    """
    Temporary diagnostic page - safe to leave in, shows no secrets.
    Visit /admin/debug/drive-check while logged in as admin.
    """
    import base64
    import json
    import time
    from datetime import datetime, timezone

    raw = (current_app.config.get("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    result = {"server_time_utc": datetime.now(timezone.utc).isoformat()}

    if not raw:
        result["error"] = "GOOGLE_SERVICE_ACCOUNT_JSON is empty or not set."
        return result

    # Try to parse as plain JSON, then as base64
    info = None
    parse_method = None
    try:
        info = json.loads(raw)
        parse_method = "plain JSON"
    except json.JSONDecodeError:
        try:
            decoded = base64.b64decode(raw).decode("utf-8")
            info = json.loads(decoded)
            parse_method = "base64-decoded JSON"
        except Exception as e:
            result["parse_error"] = str(e)
            return result

    result["parse_method"] = parse_method
    result["client_email"] = info.get("client_email")
    result["project_id"] = info.get("project_id")
    result["private_key_id"] = info.get("private_key_id")  # not secret, just an ID
    result["private_key_starts_with"] = info.get("private_key", "")[:31]
    result["private_key_ends_with"] = info.get("private_key", "")[-30:]

    # Now actually try to authenticate
    try:
        from google.oauth2 import service_account
        import google.auth.transport.requests

        creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/drive.readonly"]
        )
        request = google.auth.transport.requests.Request()
        t0 = time.time()
        creds.refresh(request)
        result["auth_success"] = True
        result["token_preview"] = creds.token[:15] + "..."
        result["auth_took_seconds"] = round(time.time() - t0, 2)
    except Exception as e:
        result["auth_success"] = False
        result["auth_error_type"] = type(e).__name__
        result["auth_error"] = str(e)

    return result


@bp.route("/")
@login_required
@admin_required
def dashboard():
    users = User.query.filter_by(role="guest").order_by(User.created_at.desc()).all()
    events = Event.query.order_by(Event.created_at.desc()).all()
    return render_template("admin_dashboard.html", users=users, events=events)


# ---------- User management ----------

@bp.route("/users/create", methods=["GET", "POST"])
@login_required
@admin_required
def create_user():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip()
        phone = request.form.get("phone", "").strip() or None
        password = request.form.get("password", "")

        if not name or not username or not password:
            flash("Name, username, and password are required.", "error")
        elif User.query.filter_by(username=username).first():
            flash("That username is already taken.", "error")
        elif phone and User.query.filter_by(phone=phone).first():
            flash("That phone number is already in use.", "error")
        else:
            user = User(name=name, username=username, phone=phone, role="guest")
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash(f"Guest account created for {name}.", "success")
            return redirect(url_for("admin.dashboard"))

    return render_template("admin_create_user.html")


@bp.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def edit_user(user_id):
    user = User.query.get_or_404(user_id)

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip()
        phone = request.form.get("phone", "").strip() or None
        new_password = request.form.get("password", "").strip()

        duplicate_username = User.query.filter(User.username == username, User.id != user.id).first()
        duplicate_phone = phone and User.query.filter(User.phone == phone, User.id != user.id).first()

        if not name or not username:
            flash("Name and username are required.", "error")
        elif duplicate_username:
            flash("That username is already taken by another user.", "error")
        elif duplicate_phone:
            flash("That phone number is already in use by another user.", "error")
        elif new_password and len(new_password) < 4:
            flash("Password must be at least 4 characters.", "error")
        else:
            user.name = name
            user.username = username
            user.phone = phone
            if new_password:
                user.set_password(new_password)
            db.session.commit()
            flash(f"Updated {user.name}.", "success")
            return redirect(url_for("admin.dashboard"))

    return render_template("admin_edit_user.html", user=user)


@bp.route("/users/<int:user_id>/delete", methods=["POST"])
@login_required
@admin_required
def delete_user(user_id):
    user = User.query.get_or_404(user_id)
    if user.role != "admin":
        db.session.delete(user)
        db.session.commit()
        flash("User deleted.", "success")
    return redirect(url_for("admin.dashboard"))


# ---------- Event management ----------

@bp.route("/events/create", methods=["GET", "POST"])
@login_required
@admin_required
def create_event():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        drive_link = request.form.get("drive_link", "").strip()

        if not name or not drive_link:
            flash("Event name and Google Drive folder link are required.", "error")
            return render_template("admin_create_event.html")

        folder_id = google_drive.extract_folder_id(drive_link)
        event = Event(
            name=name,
            drive_folder_link=drive_link,
            drive_folder_id=folder_id,
            created_by=current_user.id,
        )
        db.session.add(event)
        db.session.commit()

        # kick off background download + face-processing immediately
        tasks.sync_event_async(current_app._get_current_object(), event.id)

        flash(f"Event '{name}' created. Photo sync started in the background.", "success")
        return redirect(url_for("admin.dashboard"))

    return render_template("admin_create_event.html")


@bp.route("/events/<int:event_id>/resync", methods=["POST"])
@login_required
@admin_required
def resync_event(event_id):
    event = Event.query.get_or_404(event_id)
    tasks.sync_event_async(current_app._get_current_object(), event.id)
    flash(f"Re-sync started for '{event.name}'.", "success")
    return redirect(url_for("admin.dashboard"))


@bp.route("/events/<int:event_id>/delete", methods=["POST"])
@login_required
@admin_required
def delete_event(event_id):
    event = Event.query.get_or_404(event_id)
    db.session.delete(event)
    db.session.commit()
    flash("Event deleted.", "success")
    return redirect(url_for("admin.dashboard"))
