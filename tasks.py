import os
import threading

from extensions import db
from models import Event, Photo, FaceEmbedding
import google_drive
import face_utils


def sync_event_async(app, event_id):
    """Kicks off sync in a background thread so the admin's HTTP request returns instantly."""
    thread = threading.Thread(target=_sync_event, args=(app, event_id), daemon=True)
    thread.start()


def _sync_event(app, event_id):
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
            thumb_dir = os.path.join(event_dir, "thumbs")
            os.makedirs(thumb_dir, exist_ok=True)

            existing_ids = {p.drive_file_id for p in event.photos}

            for f in files:
                if f["id"] in existing_ids:
                    event.processed_photos += 1
                    continue

                local_path = os.path.join(event_dir, f["id"] + "_" + f["name"])
                try:
                    google_drive.download_file(service, f["id"], local_path)
                except Exception as e:
                    event.sync_message = f"Failed to download {f['name']}: {e}"
                    db.session.commit()
                    continue

                thumb_path = os.path.join(thumb_dir, f["id"] + ".jpg")
                try:
                    face_utils.make_thumbnail(local_path, thumb_path)
                except Exception:
                    thumb_path = None

                photo = Photo(
                    event_id=event.id,
                    drive_file_id=f["id"],
                    filename=f["name"],
                    local_path=local_path,
                    thumbnail_path=thumb_path,
                )
                db.session.add(photo)
                db.session.commit()

                # Face detection + encoding (the expensive step) happens once, here.
                try:
                    encodings = face_utils.encode_faces_in_image(local_path)
                    for enc in encodings:
                        fe = FaceEmbedding(photo_id=photo.id)
                        fe.vector = enc
                        db.session.add(fe)
                    photo.faces_processed = True
                except Exception as e:
                    event.sync_message = f"Face processing failed on {f['name']}: {e}"

                event.processed_photos += 1
                db.session.commit()

            event.sync_status = "ready"
            event.sync_message = f"Sync complete. {event.processed_photos}/{event.total_photos} photos processed."
            db.session.commit()

        except Exception as e:
            event.sync_status = "error"
            event.sync_message = str(e)
            db.session.commit()
