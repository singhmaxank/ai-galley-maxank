import json
from datetime import datetime

from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

from extensions import db


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=True, index=True)
    phone = db.Column(db.String(20), unique=True, nullable=True, index=True)
    password_hash = db.Column(db.String(255), nullable=True)
    role = db.Column(db.String(20), nullable=False, default="guest")  # 'admin' or 'guest'
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self):
        return self.role == "admin"


class Event(db.Model):
    __tablename__ = "events"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    drive_folder_link = db.Column(db.String(500), nullable=False)
    drive_folder_id = db.Column(db.String(200), nullable=False)
    event_code = db.Column(db.String(20), unique=True, nullable=True, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # sync status: 'not_synced', 'syncing', 'ready', 'error'
    sync_status = db.Column(db.String(20), default="not_synced")
    sync_message = db.Column(db.String(500), default="")
    total_photos = db.Column(db.Integer, default=0)
    processed_photos = db.Column(db.Integer, default=0)

    photos = db.relationship("Photo", backref="event", cascade="all, delete-orphan")


class Photo(db.Model):
    __tablename__ = "photos"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("events.id"), nullable=False)
    drive_file_id = db.Column(db.String(200), nullable=False)
    filename = db.Column(db.String(300), nullable=False)
    local_path = db.Column(db.String(500), nullable=False)
    thumbnail_path = db.Column(db.String(500), nullable=True)
    # Thumbnail bytes stored directly in the database (small - a few dozen KB
    # each). This is what makes thumbnails load instantly and reliably even
    # after a free-tier restart wipes local disk: they never depend on the
    # filesystem or a live re-fetch from Google Drive.
    thumbnail_data = db.Column(db.LargeBinary, nullable=True)
    faces_processed = db.Column(db.Boolean, default=False)

    embeddings = db.relationship(
        "FaceEmbedding", backref="photo", cascade="all, delete-orphan"
    )


class FaceEmbedding(db.Model):
    __tablename__ = "face_embeddings"

    id = db.Column(db.Integer, primary_key=True)
    photo_id = db.Column(db.Integer, db.ForeignKey("photos.id"), nullable=False)
    # 128-d face_recognition encoding stored as JSON text
    vector_json = db.Column(db.Text, nullable=False)

    @property
    def vector(self):
        return json.loads(self.vector_json)

    @vector.setter
    def vector(self, arr):
        self.vector_json = json.dumps(list(map(float, arr)))
