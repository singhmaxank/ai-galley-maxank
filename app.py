from datetime import datetime
import os

from flask import Flask
from flask_login import current_user

from config import Config
from extensions import db, login_manager
from models import User


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    os.makedirs("instance", exist_ok=True)
    os.makedirs(app.config["CACHE_DIR"], exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    @app.context_processor
    def inject_globals():
        return {"current_year": datetime.utcnow().year}

    from routes.auth import bp as auth_bp
    from routes.admin import bp as admin_bp
    from routes.guest import bp as guest_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(guest_bp)

    with app.app_context():
        db.create_all()
        _migrate_add_missing_columns(app)
        _bootstrap_admin(app)

    return app


def _migrate_add_missing_columns(app):
    """
    Lightweight migration for a small single-tenant app (no Alembic).
    Each statement is safe to run every startup - either IF NOT EXISTS makes
    it a no-op, or (for DROP NOT NULL) re-running a constraint that's already
    dropped is itself a harmless no-op in Postgres.
    """
    from sqlalchemy import text
    statements = [
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS phone VARCHAR(20)",
        "ALTER TABLE users ALTER COLUMN username DROP NOT NULL",
        "ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL",
        "ALTER TABLE events ADD COLUMN IF NOT EXISTS event_code VARCHAR(20)",
        "ALTER TABLE photos ADD COLUMN IF NOT EXISTS thumbnail_data BYTEA",
    ]
    try:
        with db.engine.connect() as conn:
            for stmt in statements:
                conn.execute(text(stmt))
            conn.commit()
    except Exception as e:
        print(f"[migrate] Skipped (likely SQLite, which doesn't support these statements): {e}")


def _bootstrap_admin(app):
    """Creates the first admin account from env vars if no admin exists yet."""
    if User.query.filter_by(role="admin").first():
        return
    admin = User(
        name="Administrator",
        username=app.config["ADMIN_USERNAME"],
        role="admin",
    )
    admin.set_password(app.config["ADMIN_PASSWORD"])
    db.session.add(admin)
    db.session.commit()
    print(f"[bootstrap] Created admin user '{app.config['ADMIN_USERNAME']}'. "
          f"Change the password after first login.")


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
