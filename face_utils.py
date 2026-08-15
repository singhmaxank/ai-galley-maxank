"""
Face detection / encoding / matching, built on the `face_recognition` library.

Design principle: encode every event photo ONCE, at sync/upload time (see tasks.py).
Guest-facing matching just compares one new selfie encoding against the pre-computed
list, which is fast even for a few thousand photos.
"""

import numpy as np
import face_recognition
from PIL import Image, ImageOps

# Cap the longest edge before face detection. This is the single biggest lever
# on both memory use and speed - a 4000x3000 phone photo has ~25x more pixels
# to scan than one capped at 1280px, for no real accuracy loss on group photos.
MAX_DETECTION_DIM = 1280


def _load_resized_array(image_path: str, max_dim: int = MAX_DETECTION_DIM):
    with Image.open(image_path) as img:
        img = ImageOps.exif_transpose(img)  # respect phone camera orientation
        img = img.convert("RGB")
        if max(img.size) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.LANCZOS)
        return np.array(img)


def make_thumbnail(src_path: str, dest_path: str, max_size=(500, 500)):
    with Image.open(src_path) as img:
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
        img.thumbnail(max_size)
        img.save(dest_path, "JPEG", quality=85)


def encode_faces_in_image(image_path: str):
    """Returns a list of 128-d numpy encodings, one per face found in the image."""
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
    image = _load_resized_array(image_path)
    locations = face_recognition.face_locations(image, model="hog")
    if not locations:
        del image
        return None

    def area(loc):
        top, right, bottom, left = loc
        return (bottom - top) * (right - left)

    locations = sorted(locations, key=area, reverse=True)
    encodings = face_recognition.face_encodings(image, known_face_locations=[locations[0]])
    del image
    return encodings[0] if encodings else None


def find_matching_photo_ids(selfie_encoding, photo_embeddings, tolerance=0.5):
    """
    photo_embeddings: list of (photo_id, [vectors...]) pairs, one entry per photo,
        since a single photo can contain multiple faces/embeddings.
    Returns a set of photo_ids where at least one face matches the selfie.
    """
    matched_ids = set()
    for photo_id, vectors in photo_embeddings:
        if not vectors:
            continue
        known = np.array(vectors)
        distances = face_recognition.face_distance(known, selfie_encoding)
        if len(distances) and distances.min() <= tolerance:
            matched_ids.add(photo_id)
    return matched_ids
