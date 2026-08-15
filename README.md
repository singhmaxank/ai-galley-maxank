# Event Photo Gallery with Face Matching

A Flask app where you (admin) create events pointing to a Google Drive folder of
photos. Guests log in, pick an event, and either download the full album or scan
their own face to instantly find and download only their photos.

## How the speed problem is solved

Face recognition is slow **per photo**. Doing it live every time a guest scans
their face would be unusable at a few hundred photos, let alone thousands. So:

- Photos are downloaded from Drive and face-encoded **once**, in the background,
  when you create/re-sync an event.
- A guest's face scan only computes **one** new encoding, then compares it
  against the pre-computed list in memory — this is fast (well under a second
  for a few thousand photos).
- Full-album and matched-photo downloads are streamed as an uncompressed zip
  (photos are already JPEG-compressed, so re-compressing wastes time for no
  size benefit).

For 500–3000 photos per event, expect the background sync to take a while the
first time (face detection is the bottleneck, roughly 0.3–1s per photo on a
standard CPU), but guest-facing scanning and downloading will feel instant.

## 1. Google Drive setup (one-time)

1. Go to the [Google Cloud Console](https://console.cloud.google.com/), create
   a project, and enable the **Google Drive API**.
2. Create a **Service Account** (IAM & Admin → Service Accounts).
3. Create a JSON key for it and download the file.
4. Open the JSON file, copy its entire contents, and set it as the
   `GOOGLE_SERVICE_ACCOUNT_JSON` environment variable (see `.env.example`).
5. For every event folder in Google Drive, click **Share** and add the service
   account's email (looks like `xxxx@yyyy.iam.gserviceaccount.com`, found in
   the JSON key) as a **Viewer**.

## 2. Local development

```bash
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env       # then fill in your real values
export $(cat .env | xargs) # or use python-dotenv / your OS's env loading
python app.py
```

App runs at http://localhost:5000. On first run it auto-creates an admin
account using `ADMIN_USERNAME` / `ADMIN_PASSWORD` from your env.

> **Note on installing `dlib` locally:** it needs `cmake` and a C++ compiler.
> On Mac: `brew install cmake`. On Ubuntu: `sudo apt install cmake build-essential`.
> On Windows, it's easiest to develop inside WSL or just test via Docker.

## 3. Deploy to Render

This repo includes a `Dockerfile` (required — `dlib` needs build tools that
Render's plain Python buildpack doesn't provide) and a `render.yaml`.

1. Push this project to a GitHub repo.
2. On Render: **New → Blueprint**, point it at your repo. It will read
   `render.yaml` automatically.
3. Set the secret env vars in the Render dashboard (they're marked
   `sync: false` in render.yaml so Render will prompt you):
   - `ADMIN_PASSWORD`
   - `GOOGLE_SERVICE_ACCOUNT_JSON`
4. The `disk` block in `render.yaml` mounts a persistent volume at
   `/app/drive_cache` so downloaded photos survive restarts/deploys — Render's
   filesystem is otherwise ephemeral.
5. Use at least the **Standard** plan. Face detection is CPU/RAM hungry, and
   the free tier (512MB RAM, shared CPU) will be too slow/unstable for
   500–3000 photos per event.

## 4. Using the app

**As admin:**
- Log in with your admin credentials.
- Create guest users (name, username, password) — you can change any user's
  password later from the same dashboard.
- Create an event: give it a name and paste the Drive folder link. Syncing
  starts automatically in the background; refresh the dashboard to watch
  progress (`processed / total` photos).

**As a guest:**
- Log in, pick an event.
- "Download Full Album" streams a zip of every photo.
- "Scan My Face" uploads a selfie (or use the device camera via the file
  input's capture attribute on mobile) and shows only matching photos, with
  per-photo download buttons and a "Download My Photos" zip button.

## Tuning match accuracy

`FACE_MATCH_TOLERANCE` in your env controls strictness (default `0.5`).
Lower = stricter (fewer false positives, might miss some real matches at bad
angles/lighting). Higher = looser (catches more angles, more false positives).
Typical useful range is `0.4`–`0.6`.

## Scaling beyond ~3000 photos per event

The current background sync uses a simple Python thread per sync job, which
is fine for your target scale. If you outgrow it:
- Move sync work to a proper task queue (Celery + Redis, or RQ) so it survives
  process restarts and can run on a separate worker dyno.
- Swap SQLite for PostgreSQL (Render's managed Postgres) for better write
  concurrency across many simultaneous guest downloads.
- Consider `insightface`/`onnxruntime` instead of `dlib`-based
  `face_recognition` for faster encoding at larger volumes.
