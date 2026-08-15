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
        password = request.form.get("password", "")

        if not name or not username or not password:
            flash("All fields are required.", "error")
        elif User.query.filter_by(username=username).first():
            flash("That username is already taken.", "error")
        else:
            user = User(name=name, username=username, role="guest")
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash(f"Guest account created for {name}.", "success")
            return redirect(url_for("admin.dashboard"))

    return render_template("admin_create_user.html")


@bp.route("/users/<int:user_id>/change-password", methods=["POST"])
@login_required
@admin_required
def change_password(user_id):
    user = User.query.get_or_404(user_id)
    new_password = request.form.get("password", "")
    if len(new_password) < 4:
        flash("Password must be at least 4 characters.", "error")
    else:
        user.set_password(new_password)
        db.session.commit()
        flash(f"Password updated for {user.name}.", "success")
    return redirect(url_for("admin.dashboard"))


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
