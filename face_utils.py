"""
Face detection / encoding / matching, built on the `face_recognition` library.

Design principle: encode every event photo ONCE, at sync/upload time (see tasks.py).
Guest-facing matching just compares one new selfie encoding against the pre-computed
list, which is fast even for a few thousand photos.
"""

import numpy as np
import face_recognition
from PIL import Image


def make_thumbnail(src_path: str, dest_path: str, max_size=(500, 500)):
    with Image.open(src_path) as img:
        img = img.convert("RGB")
        img.thumbnail(max_size)
        img.save(dest_path, "JPEG", quality=85)


def encode_faces_in_image(image_path: str):
    """Returns a list of 128-d numpy encodings, one per face found in the image."""
    image = face_recognition.load_image_file(image_path)
    # 'hog' model is CPU-friendly and fast enough for batch processing.
    # switch to model='cnn' if you have a GPU worker for higher accuracy.
    face_locations = face_recognition.face_locations(image, model="hog")
    if not face_locations:
        return []
    return face_recognition.face_encodings(image, known_face_locations=face_locations)


def encode_selfie(image_path: str):
    """Returns a single encoding for the most prominent face in a selfie, or None."""
    image = face_recognition.load_image_file(image_path)
    locations = face_recognition.face_locations(image, model="hog")
    if not locations:
        return None
    # pick the largest face box (closest to camera) in case of accidental extras
    def area(loc):
        top, right, bottom, left = loc
        return (bottom - top) * (right - left)

    locations = sorted(locations, key=area, reverse=True)
    encodings = face_recognition.face_encodings(image, known_face_locations=[locations[0]])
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
