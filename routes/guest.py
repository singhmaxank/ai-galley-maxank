import os
import tempfile
import threading
import zipfile

from flask import (
    Blueprint, render_template, redirect, url_for, request, flash,
    send_file, current_app, session, abort, make_response, jsonify
)
from flask_login import login_required, current_user
from sqlalchemy.orm import selectinload

from models import Event, Photo, FaceEmbedding
import face_utils
import google_drive

# In-process cache of (event_id -> (processed_photos_count, [(photo_id, [vectors])])).
# Keyed on processed_photos so a re-sync (which changes that count) automatically
# invalidates it - no manual cache-busting needed. Saves a DB round trip on every
# scan after the first, which matters a lot when many guests scan back-to-back
# at the same event.
_embeddings_cache = {}
_cache_lock = threading.Lock()


def _get_photo_embeddings(event):
    with _cache_lock:
        cached = _embeddings_cache.get(event.id)
        if cached and cached[0] == event.processed_photos:
            return cached[1]

    photos = (
        Photo.query.options(selectinload(Photo.embeddings))
        .filter_by(event_id=event.id)
        .all()
    )
    photo_embeddings = [(p.id, [fe.vector for fe in p.embeddings]) for p in photos]

    with _cache_lock:
        _embeddings_cache[event.id] = (event.processed_photos, photo_embeddings)

    return photo_embeddings


def _ensure_local_file(photo):
    """
    Free-tier hosting has no persistent disk, so cached files can vanish on
    restart/spin-down. If a photo's local file is missing, re-download it
    from Drive on demand using the ID we already have stored. Embeddings are
    kept in the database, so this doesn't require re-running face detection.
    """
    if os.path.exists(photo.local_path):
        return True
    try:
        service = google_drive.get_drive_service(current_app.config["GOOGLE_SERVICE_ACCOUNT_JSON"])
        os.makedirs(os.path.dirname(photo.local_path), exist_ok=True)
        google_drive.download_file(service, photo.drive_file_id, photo.local_path)
        return True
    except Exception:
        return False


def _guest_can_access(event_id):
    """
    A guest's login only unlocks the single event whose code they entered
    (session['active_event_id']). Admins can view any event. This stops a
    guest from just guessing another event's URL to see its photos.
    """
    if current_user.is_admin:
        return True
    return session.get("active_event_id") == event_id


bp = Blueprint("guest", __name__)


@bp.route("/")
@login_required
def dashboard():
    """Redirect to whichever event the current login session is scoped to."""
    if current_user.is_admin:
        return redirect(url_for("admin.dashboard"))
    event_id = session.get("active_event_id")
    if event_id:
        return redirect(url_for("guest.event_page", event_id=event_id))
    return redirect(url_for("auth.join"))


@bp.route("/events/<int:event_id>")
@login_required
def event_page(event_id):
    if not _guest_can_access(event_id):
        abort(403)
    event = Event.query.get_or_404(event_id)
    photos = Photo.query.filter_by(event_id=event.id).all()
    return render_template("event_page.html", event=event, photos=photos, matched_ids=None)


# ---------- Full album download ----------

@bp.route("/events/<int:event_id>/download-all")
@login_required
def download_all(event_id):
    if not _guest_can_access(event_id):
        abort(403)
    event = Event.query.get_or_404(event_id)
    photos = Photo.query.filter_by(event_id=event.id).all()
    return _stream_zip_of_photos(photos, f"{event.name}_full_album")


# ---------- Single photo download ----------

@bp.route("/photos/<int:photo_id>/download")
@login_required
def download_photo(photo_id):
    photo = Photo.query.get_or_404(photo_id)
    if not _guest_can_access(photo.event_id):
        abort(403)
    if not _ensure_local_file(photo):
        abort(404)
    return send_file(photo.local_path, as_attachment=True, download_name=photo.filename)


@bp.route("/photos/<int:photo_id>/thumb")
@login_required
def photo_thumb(photo_id):
    photo = Photo.query.get_or_404(photo_id)
    if not _guest_can_access(photo.event_id):
        abort(403)

    # Thumbnails are stored directly in Postgres precisely so this route
    # never has to touch disk or Google Drive - instant regardless of
    # free-tier restarts. This is the fast path almost every request takes.
    if photo.thumbnail_data:
        response = make_response(photo.thumbnail_data)
        response.headers["Content-Type"] = "image/jpeg"
        # Content is immutable per photo id - let the browser cache it hard
        # so repeat views (scrolling back, revisiting the event) cost nothing.
        response.headers["Cache-Control"] = "public, max-age=604800, immutable"
        return response

    # Fallback for any photo synced before thumbnails moved into the DB.
    path = photo.thumbnail_path or photo.local_path
    if not os.path.exists(path):
        if not _ensure_local_file(photo):
            abort(404)
        path = photo.local_path
    return send_file(path)


# ---------- Face scan matching ----------

@bp.route("/events/<int:event_id>/scan-face", methods=["POST"])
@login_required
def scan_face(event_id):
    wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    if not _guest_can_access(event_id):
        abort(403)
    event = Event.query.get_or_404(event_id)

    selfie = request.files.get("selfie")
    if not selfie or selfie.filename == "":
        if wants_json:
            return jsonify(ok=False, error="Please capture a selfie photo first."), 400
        flash("Please capture a selfie photo first.", "error")
        return redirect(url_for("guest.event_page", event_id=event_id))

    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        selfie.save(tmp.name)
        tmp_path = tmp.name

    try:
        try:
            selfie_encoding = face_utils.encode_selfie(tmp_path)
        finally:
            os.remove(tmp_path)

        if selfie_encoding is None:
            msg = "No face detected in that photo. Try a clearer, front-facing selfie with good lighting."
            if wants_json:
                return jsonify(ok=False, error=msg), 400
            flash(msg, "error")
            return redirect(url_for("guest.event_page", event_id=event_id))

        photo_embeddings = _get_photo_embeddings(event)

        tolerance = current_app.config["FACE_MATCH_TOLERANCE"]
        matched_ids = face_utils.find_matching_photo_ids(selfie_encoding, photo_embeddings, tolerance)

    except TimeoutError as e:
        msg = str(e)
        if wants_json:
            return jsonify(ok=False, error=msg), 503
        flash(msg, "error")
        return redirect(url_for("guest.event_page", event_id=event_id))
    except Exception as e:
        # Any unexpected failure (timeout-adjacent errors, decode issues, a
        # sync running concurrently, etc.) now returns a real error the
        # front end can show, instead of the request just hanging until the
        # browser gives up and shows a blank page.
        msg = "Something went wrong during the scan. Please try again."
        if wants_json:
            return jsonify(ok=False, error=msg), 500
        flash(msg, "error")
        return redirect(url_for("guest.event_page", event_id=event_id))

    # remember the match for this session so "download all matches" works too
    session[f"matches_event_{event_id}"] = list(matched_ids)

    if wants_json:
        return jsonify(ok=True, matched_ids=list(matched_ids))

    photos = Photo.query.filter_by(event_id=event.id).all()
    return render_template("event_page.html", event=event, photos=photos, matched_ids=matched_ids)


@bp.route("/events/<int:event_id>/download-matches")
@login_required
def download_matches(event_id):
    if not _guest_can_access(event_id):
        abort(403)
    event = Event.query.get_or_404(event_id)
    matched_ids = session.get(f"matches_event_{event_id}")
    if not matched_ids:
        flash("Scan your face first to find your photos.", "error")
        return redirect(url_for("guest.event_page", event_id=event_id))

    photos = Photo.query.filter(Photo.id.in_(matched_ids)).all()
    return _stream_zip_of_photos(photos, f"{event.name}_my_photos")


# ---------- helper ----------

def _stream_zip_of_photos(photos, zip_basename):
    if not photos:
        flash("No photos to download.", "error")
        return redirect(request.referrer or url_for("guest.dashboard"))

    fd, zip_path = tempfile.mkstemp(suffix=".zip")
    os.close(fd)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
        for photo in photos:
            if _ensure_local_file(photo):
                zf.write(photo.local_path, arcname=photo.filename)

    return send_file(
        zip_path,
        as_attachment=True,
        download_name=f"{zip_basename}.zip",
        mimetype="application/zip",
    )
