"""
Google Drive integration.

Setup (one-time, done by you the admin):
1. Go to Google Cloud Console -> create a project -> enable the "Google Drive API".
2. Create a Service Account, then create a JSON key for it and download it.
3. Paste the ENTIRE JSON contents into the GOOGLE_SERVICE_ACCOUNT_JSON env var on Render.
4. For every event's Google Drive folder, share that folder with the service account's
   email address (looks like xxxx@yyyy.iam.gserviceaccount.com) as "Viewer".
5. Paste the folder's share link into the "Create Event" form in the app.
"""

import base64
import io
import json
import re

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]

IMAGE_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
}


def extract_folder_id(drive_link_or_id: str) -> str:
    """Accepts a full Drive folder URL or a bare folder ID and returns the ID."""
    match = re.search(r"/folders/([a-zA-Z0-9_-]+)", drive_link_or_id)
    if match:
        return match.group(1)
    match = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", drive_link_or_id)
    if match:
        return match.group(1)
    # assume the whole string is already an ID
    return drive_link_or_id.strip()


def get_drive_service(service_account_json: str):
    if not service_account_json:
        raise RuntimeError(
            "GOOGLE_SERVICE_ACCOUNT_JSON is not set. Add your service account "
            "credentials as an environment variable."
        )
    raw = service_account_json.strip()
    try:
        info = json.loads(raw)
    except json.JSONDecodeError:
        # Fallback: the value is base64-encoded JSON (recommended - avoids
        # multi-line private key content getting mangled by web form inputs).
        try:
            decoded = base64.b64decode(raw).decode("utf-8")
            info = json.loads(decoded)
        except Exception as e:
            raise RuntimeError(
                "GOOGLE_SERVICE_ACCOUNT_JSON is neither valid JSON nor valid "
                f"base64-encoded JSON. Re-check how it was pasted. ({e})"
            )
    creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_images_in_folder(service, folder_id: str):
    """Returns a list of dicts: {id, name, mimeType} for every image directly in the folder."""
    files = []
    page_token = None
    query = f"'{folder_id}' in parents and trashed = false"
    while True:
        response = (
            service.files()
            .list(
                q=query,
                spaces="drive",
                fields="nextPageToken, files(id, name, mimeType)",
                pageToken=page_token,
                pageSize=1000,
            )
            .execute()
        )
        for f in response.get("files", []):
            if f.get("mimeType") in IMAGE_MIME_TYPES:
                files.append(f)
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    return files


def download_file(service, file_id: str, dest_path: str):
    request = service.files().get_media(fileId=file_id)
    with io.FileIO(dest_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    return dest_path
