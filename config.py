import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", f"sqlite:///{os.path.join(BASE_DIR, 'instance', 'gallery.db')}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Where downloaded Drive photos + thumbnails + zips are cached on disk
    CACHE_DIR = os.environ.get("CACHE_DIR", os.path.join(BASE_DIR, "drive_cache"))

    # Google service account JSON credentials (paste full JSON as one env var on Render)
    GOOGLE_SERVICE_ACCOUNT_JSON = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")

    # First-run admin bootstrap (only used if no admin exists yet)
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "changeme123")

    # Face matching tolerance: lower = stricter match. 0.6 is the face_recognition default.
    FACE_MATCH_TOLERANCE = float(os.environ.get("FACE_MATCH_TOLERANCE", "0.5"))

    MAX_CONTENT_LENGTH = 20 * 1024 * 1024  # 20MB max upload (selfie scans)
