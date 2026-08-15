import re

from flask import Blueprint, render_template, redirect, url_for, request, flash, session
from flask_login import login_user, logout_user, login_required, current_user

from extensions import db
from models import User, Event

bp = Blueprint("auth", __name__)

PHONE_RE = re.compile(r"^\d{10}$")


def _redirect_for(user):
    if user.is_admin:
        return redirect(url_for("admin.dashboard"))
    event_id = session.get("active_event_id")
    if event_id:
        return redirect(url_for("guest.event_page", event_id=event_id))
    return redirect(url_for("auth.join"))


@bp.route("/join", methods=["GET", "POST"])
def join():
    """Guest entry point: 10-digit phone number + event code, no password."""
    if current_user.is_authenticated:
        return _redirect_for(current_user)

    if request.method == "POST":
        phone = re.sub(r"\D", "", request.form.get("phone", ""))
        code = request.form.get("event_code", "").strip().upper()

        if not PHONE_RE.match(phone):
            flash("Enter a valid 10-digit mobile number.", "error")
            return render_template("join.html")

        if not code:
            flash("Enter the event code your host shared with you.", "error")
            return render_template("join.html")

        event = Event.query.filter_by(event_code=code).first()
        if not event:
            flash("That event code doesn't match any event. Double-check it and try again.", "error")
            return render_template("join.html")

        user = User.query.filter_by(phone=phone).first()
        if not user:
            user = User(name=phone, phone=phone, role="guest")
            db.session.add(user)
            db.session.commit()

        login_user(user)
        session["active_event_id"] = event.id
        return redirect(url_for("guest.event_page", event_id=event.id))

    return render_template("join.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    """Admin login only - guests use /join with phone + event code instead."""
    if current_user.is_authenticated:
        return _redirect_for(current_user)

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username, role="admin").first()

        if user and user.check_password(password):
            login_user(user)
            return redirect(url_for("admin.dashboard"))

        flash("Invalid username or password.", "error")

    return render_template("login.html")


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    session.clear()  # full clean slate, not just the one key - avoids any stale leftover session state
    return redirect(url_for("auth.join"))
