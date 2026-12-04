"""Private App Storage access using Replit's signing sidecar.

The browser uploads directly to a short-lived signed URL. Published profile
images are decoded/re-encoded to a different, never-presigned-for-write object.
This prevents an upload URL from overwriting the validated image later.
"""
import io
import json
import os
import time
import urllib.request
import urllib.error
import warnings
from datetime import datetime, timezone, timedelta
from PIL import Image, ImageOps, UnidentifiedImageError
from .security import APIError

MAX_PHOTO_BYTES = 1024 * 1024
CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}


def object_path(name):
    root = os.environ.get("PRIVATE_OBJECT_DIR", "").strip("/")
    if not root or "/" not in root:
        raise APIError("Profile photo storage is not configured.", 503)
    return "/" + root + "/customer-photos/" + name


def signed_url(path, method, seconds=120):
    bucket, name = path.lstrip("/").split("/", 1)
    payload = {
        "bucket_name": bucket, "object_name": name, "method": method,
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(),
    }
    req = urllib.request.Request(
        "http://127.0.0.1:1106/object-storage/signed-object-url",
        data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.load(response)["signed_url"]
    except (OSError, ValueError, KeyError):
        raise APIError("Profile photo storage is unavailable. Please try again.", 503)


def download(path):
    try:
        req = urllib.request.Request(signed_url(path, "GET"), headers={"Range": f"bytes=0-{MAX_PHOTO_BYTES}"})
        with urllib.request.urlopen(req, timeout=20) as response:
            data = response.read(MAX_PHOTO_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise APIError("Photo upload not found. Please select the image again.", 404)
        raise APIError("Could not read your photo. Please try again.", 503)
    except OSError:
        raise APIError("Could not read your photo. Please try again.", 503)
    if not data or len(data) > MAX_PHOTO_BYTES:
        raise APIError("Choose a photo no larger than 1 MB.")
    return data


def sanitized_image(data):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in ("JPEG", "PNG", "WEBP") or image.width * image.height > 16_000_000:
                    raise ValueError()
                image.load()
                image = ImageOps.exif_transpose(image).convert("RGB")
                image.thumbnail((512, 512))
                output = io.BytesIO()
                image.save(output, format="JPEG", quality=85)
                return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise APIError("Choose a valid PNG, JPEG or WebP photo up to 16 megapixels.")


def upload_validated(path, data):
    req = urllib.request.Request(signed_url(path, "PUT"), data=data, method="PUT",
                                 headers={"Content-Type": "image/jpeg"})
    try:
        with urllib.request.urlopen(req, timeout=20):
            pass
    except OSError:
        raise APIError("Could not save your photo. Please try again.", 503)


def delete_object(path):
    try:
        req = urllib.request.Request(signed_url(path, "DELETE"), method="DELETE")
        with urllib.request.urlopen(req, timeout=15):
            pass
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise APIError("Could not remove a stored photo.", 503)
    except OSError:
        raise APIError("Could not remove a stored photo.", 503)


def queue_delete(db, path, not_before=0):
    if path:
        db.execute("""INSERT INTO storage_deletions(object_path,not_before) VALUES (?,?)
                      ON CONFLICT(object_path) DO UPDATE SET not_before=GREATEST(storage_deletions.not_before,EXCLUDED.not_before)""",
                   (path, not_before))


def cleanup(db, limit=3):
    """Retry durable cleanup; upload objects wait until signed write URLs expire."""
    now = int(time.time())
    with db:
        for row in db.execute("SELECT object_path FROM customer_photo_uploads WHERE expires_at<=?", (now,)):
            queue_delete(db, row["object_path"])
        db.execute("DELETE FROM customer_photo_uploads WHERE expires_at<=?", (now,))
    for row in db.execute("SELECT object_path FROM storage_deletions WHERE not_before<=? LIMIT ?", (now, limit)):
        try:
            delete_object(row["object_path"])
        except APIError:
            continue  # Retained in the durable queue for the next cleanup.
        with db:
            db.execute("DELETE FROM storage_deletions WHERE object_path=?", (row["object_path"],))
