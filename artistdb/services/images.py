# artistdb/services/images.py
"""Pictures: accept any photo (iPhone HEIC, WebP, huge camera files) and make smaller copies."""

import io
import os

from PIL import Image, ImageOps, UnidentifiedImageError

try:  # iPhone photos
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

MAX_SIDE = 4000           # pixels: what we store (plenty for certificates and prints)
MAX_BYTES = 8 * 1024 * 1024


class BadImage(ValueError):
    pass


def resize(data: bytes, max_side: int):
    """-> (bytes, ".jpg"/".png") at most max_side pixels. Small JPG/PNG files come back untouched."""
    img = Image.open(io.BytesIO(data))
    if img.format in ("JPEG", "PNG") and max(img.size) <= max_side and len(data) <= MAX_BYTES:
        return data, ".png" if img.format == "PNG" else ".jpg"
    keep_png = img.format == "PNG" or img.mode in ("RGBA", "LA") or "transparency" in img.info
    img = ImageOps.exif_transpose(img)  # phone photos: keep them the right way up
    img.thumbnail((max_side, max_side))
    out = io.BytesIO()
    if keep_png:
        img.save(out, "PNG", optimize=True)
    else:
        img.convert("RGB").save(out, "JPEG", quality=90)
    return out.getvalue(), ".png" if keep_png else ".jpg"


def prepare(filename: str, data: bytes):
    """An uploaded file -> (filename, bytes) ready to store, or BadImage if it isn't a picture."""
    try:
        Image.open(io.BytesIO(data)).load()
        data, ext = resize(data, MAX_SIDE)
    except (UnidentifiedImageError, OSError):
        raise BadImage(f"“{filename}” is not a picture the app can read. Use a JPG, PNG or iPhone photo.")
    name, old_ext = os.path.splitext(filename)
    return (filename if old_ext.lower() in (ext, ".jpeg") else name + ext), data
