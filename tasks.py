import gc
import os
import threading

from extensions import db
from models import Event, Photo, FaceEmbedding
import google_drive
import face_utils

# Commit to Postgres every N photos instead of every single one - fewer
# network round trips over the connection pooler means a noticeably faster
# sync, at the cost of slightly coarser progress-bar granularity.
COMMIT_BATCH_SIZE = 5
# Force garbage collection periodically - long-running loops that repeatedly
# allocate large numpy arrays can fragment memory even when each array is
# individually freed; an explicit collect keeps peak RSS from creeping up
# over a multi-hundred-photo sync on a memory-constrained free-tier instance.
GC_EVERY = 15

# Only ONE sync (initial or re-sync, any event) runs at a time. Two syncs
# running concurrently - e.g. a double-clicked "Re-sync" button, or syncing
# two events back to back before the first finishes - was a real contributor
# to the memory crash: each one independently downloading and decoding
# full-size photos at the same time. A second sync request now just waits.
_sync_lock = threading.Lock()


def sync_event_async(app, event_id):
    """Kicks off sync in a background thread so the admin's HTTP request returns instantly."""
    thread = threading.Thread(target=_sync_event, args=(app, event_id), daemon=True)
    thread.start()


def _sync_event(app, event_id):
    with app.app_context():
        event = Event.query.get(event_id)
        if not event:
            return

        if _sync_lock.locked():
            event.sync_status = "syncing"
            event.sync_message = "Waiting for another sync in progress to finish..."
            db.session.commit()

        with _sync_lock:
            _do_sync(app, event_id)


def _do_sync(app, event_id):
    with app.app_context():
        event = Event.query.get(event_id)
        if not event:
            return
        try:
            event.sync_status = "syncing"
            event.sync_message = "Connecting to Google Drive..."
            db.session.commit()

            service = google_drive.get_drive_service(app.config["GOOGLE_SERVICE_ACCOUNT_JSON"])
            folder_id = event.drive_folder_id
            files = google_drive.list_images_in_folder(service, folder_id)

            event.total_photos = len(files)
            event.processed_photos = 0
            event.sync_message = f"Found {len(files)} photos. Downloading..."
            db.session.commit()

            event_dir = os.path.join(app.config["CACHE_DIR"], f"event_{event.id}")
            os.makedirs(event_dir, exist_ok=True)

            existing_photos_by_drive_id = {p.drive_file_id: p for p in event.photos}
            since_commit = 0

            for i, f in enumerate(files, start=1):
                existing = existing_photos_by_drive_id.get(f["id"])

                if existing:
                    # Already synced before. Backfill a thumbnail if this
                    # photo predates thumbnail_data being stored in the DB -
                    # cheap (no face detection re-run), fixes old events like
                    # ones synced before this change without a full re-sync.
                    if not existing.thumbnail_data:
                        try:
                            tmp_path = os.path.join(event_dir, "_backfill_" + f["id"])
                            if os.path.exists(existing.local_path):
                                tmp_path = existing.local_path
                            else:
                                google_drive.download_file(service, f["id"], tmp_path)
                            existing.thumbnail_data = face_utils.make_thumbnail_bytes(tmp_path)
                            if tmp_path != existing.local_path and os.path.exists(tmp_path):
                                os.remove(tmp_path)
                        except Exception:
                            pass
                    event.processed_photos += 1
                    since_commit += 1
                    if since_commit >= COMMIT_BATCH_SIZE or i == len(files):
                        db.session.commit()
                        since_commit = 0
                    continue

                # Wrap each photo independently so one bad file (corrupt
                # image, transient network hiccup) can't kill the whole sync.
                try:
                    local_path = os.path.join(event_dir, f["id"] + "_" + f["name"])
                    google_drive.download_file(service, f["id"], local_path)

                    thumb_bytes = None
                    try:
                        thumb_bytes = face_utils.make_thumbnail_bytes(local_path)
                    except Exception:
                        pass

                    photo = Photo(
                        event_id=event.id,
                        drive_file_id=f["id"],
                        filename=f["name"],
                        local_path=local_path,
                        thumbnail_data=thumb_bytes,
                    )
                    db.session.add(photo)
                    db.session.flush()  # get photo.id without a full round trip

                    encodings = face_utils.encode_faces_in_image(local_path)
                    for enc in encodings:
                        fe = FaceEmbedding(photo_id=photo.id)
                        fe.vector = enc
                        db.session.add(fe)
                    photo.faces_processed = True

                except Exception as e:
                    event.sync_message = f"Skipped {f.get('name', '?')}: {e}"

                event.processed_photos += 1
                since_commit += 1

                if since_commit >= COMMIT_BATCH_SIZE or i == len(files):
                    db.session.commit()
                    since_commit = 0

                if i % GC_EVERY == 0:
                    gc.collect()

            event.sync_status = "ready"
            event.sync_message = f"Sync complete. {event.processed_photos}/{event.total_photos} photos processed."
            db.session.commit()

        except Exception as e:
            db.session.rollback()
            event.sync_status = "error"
            event.sync_message = str(e)
            db.session.commit()
