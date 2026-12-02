# artistdb/services/box.py
"""
"Box" feature logic:
- create/verify QR token
- get artwork current location (latest log)

This logic is used by routes/box.py and routes/artworks.py.
"""

import os
from flask import request
from itsdangerous import URLSafeTimedSerializer

from ..models import LocationLog


def public_base_url() -> str:
    """
    Used for QR links.
    - On Render you can set PUBLIC_BASE_URL in env
    - Locally it uses request.url_root
    """
    return os.environ.get("PUBLIC_BASE_URL", request.url_root.rstrip("/"))


def serializer(secret_key: str) -> URLSafeTimedSerializer:
    """Serializer for signed tokens (prevents random people forging access)."""
    return URLSafeTimedSerializer(secret_key, salt="box-token")


def make_box_token(secret_key: str, artwork_id: int) -> str:
    """Generate a signed token that encodes artwork_id."""
    return serializer(secret_key).dumps({"artwork_id": artwork_id})


def verify_box_token(secret_key: str, token: str, max_age_seconds: int = 60 * 60 * 24 * 365 * 5):
    """
    Verify token signature + age.
    Default max age = 5 years.
    """
    return serializer(secret_key).loads(token, max_age=max_age_seconds)


def current_location(artwork_id: int):
    """Return the latest LocationLog row (or None)."""
    return (
        LocationLog.query.filter_by(artwork_id=artwork_id)
        .order_by(LocationLog.changed_at.desc())
        .first()
    )


def box_qr_values(secret_key: str, artwork_id: int) -> dict:
    """
    Merge-tag values for print templates:
      %%box_url%%     -> signed link to the box page
      %%qr_code_url%% -> data: URI of a QR code PNG pointing at box_url
    Must be called inside a request (uses url_for / request.url_root).
    """
    import base64
    import io

    import qrcode
    from flask import url_for

    token = make_box_token(secret_key, artwork_id)
    box_url = f"{public_base_url()}{url_for('box.box_page', artwork_id=artwork_id, token=token)}"

    buf = io.BytesIO()
    qrcode.make(box_url).save(buf)
    qr_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    return {"box_url": box_url, "qr_code_url": qr_uri}
