"""
Face detection / encoding / matching, built on the `face_recognition` library.

Design principle: encode every event photo ONCE, at sync/upload time (see tasks.py).
Guest-facing matching just compares one new selfie encoding against the pre-computed
list, which is fast even for a few thousand photos.
"""

import threading

import numpy as np
import face_recognition
from PIL import Image, ImageOps
import io

# Cap the longest edge before face detection. This is the single biggest lever
# on both memory use and speed - a 4000x3000 phone photo has ~25x more pixels
# to scan than one capped at 1280px, for no real accuracy loss on group photos.
MAX_DETECTION_DIM = 1280
# The selfie only needs to find ONE close-up face, so it can use a smaller cap
# than group photos for a faster scan without hurting match accuracy.
SELFIE_DETECTION_DIM = 800

# Hard cap on how many image-decode/face-detection operations can run at the
# SAME TIME across the whole process, regardless of how many gunicorn threads
# or concurrent requests there are. This is what actually protects a 512MB
# instance: 8 threads all decoding full-size photos simultaneously (backfill,
# sync, and a guest's face scan overlapping) is exactly what blew past the
# memory limit last time. Everything still runs, just one/two at a time
# instead of all at once.
_processing_semaphore = threading.Semaphore(2)


def _load_resized_array(image_path: str, max_dim: int = MAX_DETECTION_DIM):
    with Image.open(image_path) as img:
        img = ImageOps.exif_transpose(img)  # respect phone camera orientation
        img = img.convert("RGB")
        if max(img.size) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.LANCZOS)
        return np.array(img)


def make_thumbnail_bytes(src_path: str, max_size=(420, 420), quality=78):
    """Returns JPEG thumbnail bytes (for storing in the DB) - see note in
    models.Photo.thumbnail_data on why thumbnails live in Postgres, not disk."""
    with _processing_semaphore:
        with Image.open(src_path) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGB")
            img.thumbnail(max_size, Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=quality, optimize=True)
            return buf.getvalue()


def encode_faces_in_image(image_path: str):
    """Returns a list of 128-d numpy encodings, one per face found in the image."""
    with _processing_semaphore:
        image = _load_resized_array(image_path)
        face_locations = face_recognition.face_locations(image, model="hog")
        if not face_locations:
            del image
            return []
        encodings = face_recognition.face_encodings(image, known_face_locations=face_locations)
        del image
        return encodings


def encode_selfie(image_path: str):
    """Returns a single encoding for the most prominent face in a selfie, or None."""
    # Bounded wait, not indefinite - if a sync is actively hogging processing
    # slots, a guest's scan should fail with a clear "try again" message
    # rather than hang until the browser gives up and shows a blank page.
    acquired = _processing_semaphore.acquire(timeout=20)
    if not acquired:
        raise TimeoutError("Server is busy processing photos right now. Please try again in a moment.")
    try:
        image = _load_resized_array(image_path, max_dim=SELFIE_DETECTION_DIM)
        locations = face_recognition.face_locations(image, model="hog")
        if not locations:
            del image
            return None

        def area(loc):
            top, right, bottom, left = loc
            return (bottom - top) * (right - left)

        locations = sorted(locations, key=area, reverse=True)
        # A couple of extra re-sampling passes (num_jitters) on this one face
        # meaningfully improves match accuracy for barely any extra time, since
        # it's a single small image rather than a whole group photo.
        encodings = face_recognition.face_encodings(
            image, known_face_locations=[locations[0]], num_jitters=2
        )
        del image
        return encodings[0] if encodings else None
    finally:
        _processing_semaphore.release()


def find_matching_photo_ids(selfie_encoding, photo_embeddings, tolerance=0.5):
    """
    photo_embeddings: list of (photo_id, [vectors...]) pairs, one entry per photo,
        since a single photo can contain multiple faces/embeddings.
    Returns a set of photo_ids where at least one face matches the selfie.

    Implementation note: flattens every face embedding across every photo into
    one matrix and does a single vectorized distance computation, instead of
    looping per-photo and calling face_distance repeatedly. This is
    meaningfully faster once an event has a few hundred photos.
    """
    all_vectors = []
    owner_photo_ids = []
    for photo_id, vectors in photo_embeddings:
        for v in vectors:
            all_vectors.append(v)
            owner_photo_ids.append(photo_id)

    if not all_vectors:
        return set()

    known = np.array(all_vectors)
    distances = face_recognition.face_distance(known, selfie_encoding)

    matched_ids = set()
    for photo_id, dist in zip(owner_photo_ids, distances):
        if dist <= tolerance:
            matched_ids.add(photo_id)
    return matched_ids
