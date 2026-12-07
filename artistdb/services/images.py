# artistdb/services/images.py
"""Accept any photo people throw at it (iPhone HEIC, WebP, huge camera files) and store a sane JPG/PNG."""

import io
import os

from PIL import Image, ImageOps, UnidentifiedImageError

try:  # iPhone photos
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

MAX_SIDE = 4000           # pixels; plenty for certificates and prints
MAX_BYTES = 8 * 1024 * 1024


class BadImage(ValueError):
    pass


def prepare(filename: str, data: bytes):
    """-> (filename, bytes). JPG/PNG that are small enough pass through untouched."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError):
        raise BadImage(f"“{filename}” is not a picture the app can read. Use a JPG, PNG or iPhone photo.")
    if img.format in ("JPEG", "PNG") and max(img.size) <= MAX_SIDE and len(data) <= MAX_BYTES:
        return filename, data

    keep_png = img.format == "PNG" or img.mode in ("RGBA", "LA") or "transparency" in img.info
    img = ImageOps.exif_transpose(img)  # phone photos: keep them the right way up
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    if keep_png:
        img.save(out, "PNG", optimize=True)
        ext = ".png"
    else:
        img.convert("RGB").save(out, "JPEG", quality=90)
        ext = ".jpg"
    return os.path.splitext(filename)[0] + ext, out.getvalue()
