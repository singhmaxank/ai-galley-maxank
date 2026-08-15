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

## 3. Deploy to Render (free tier)

This repo uses `dlib-bin` (a prebuilt-wheel version of dlib), so it no longer
needs a compiler or 6-8GB of build RAM — it fits Render's free plan.

**Free tier has two real constraints to work around:**
- No persistent disk → local files and SQLite get wiped on every restart/spin-down.
- The service spins down after 15 minutes idle, then cold-starts on the next visit.

The code already handles the first one (photo files are re-fetched from Drive
on demand if missing — see `_ensure_local_file` in `routes/guest.py`). For
the second, your **database** needs to live outside the container:

### Free tier setup
1. Create a free Postgres database at [neon.tech](https://neon.tech) or
   [supabase.com](https://supabase.com) (either works fine for this scale).
   Copy its connection string — it looks like:
   `postgresql://user:password@host/dbname?sslmode=require`
2. Push this project to a GitHub repo.
3. On Render: **New → Blueprint**, point it at your repo (reads `render.yaml`).
4. Set these env vars when prompted:
   - `ADMIN_PASSWORD`
   - `GOOGLE_SERVICE_ACCOUNT_JSON`
   - `DATABASE_URL` → paste your Neon/Supabase connection string here
5. Deploy. Because there's no compile step anymore, this build should take a
   couple of minutes instead of timing out or OOMing.

### What to expect on free tier
- **Cold starts**: the first request after 15 min idle takes ~30-60s while
  the container spins back up. Photo bytes are re-downloaded from Drive
  automatically the first time each one is requested after a cold start (a
  bit slower on that first request, instant after).
- **Face embeddings survive restarts** since they're in your external
  Postgres, not local disk — so guests never need to be re-scanned or
  re-synced after a spin-down.
- **RAM**: free tier gives 512MB at runtime. Processing one selfie or one
  event photo at a time comfortably fits; just don't expect it to handle many
  simultaneous face scans at once — it'll queue rather than crash, but will
  feel slow under real concurrent load.
- If this becomes a real bottleneck (e.g. a big live event with lots of
  guests scanning at the same time), upgrading to the **Starter** paid plan
  removes the spin-down and gives more consistent RAM — everything else in
  the code stays the same.

## 4. Using the app

**As admin:**
- Log in at `/login` with your admin credentials.
- Create an event: give it a name, paste the Drive folder link, and set an **event code**
  (e.g. `SEEDBALL26`) — this is what guests use to unlock this specific event's photos.
  Syncing starts automatically in the background; refresh the dashboard to watch
  progress (`processed / total` photos).
- The "Guests Who Joined" table shows phone numbers that have self-registered —
  there's nothing to create manually; guests register themselves at `/join`.

**As a guest:**
- Go to `/join`, enter your 10-digit mobile number and the event code your host
  shared with you. No password, no account setup.
- This unlocks only that one event's photos for your session — a guest can't
  browse or guess their way into a different event without its code.
- "Download Full Album" streams a zip of every photo.
- "Scan My Face" opens your live camera, capture a selfie, and it shows only
  matching photos, with per-photo download buttons and a "Download My Photos"
  zip button.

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
