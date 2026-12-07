# artistdb/services/documents.py
"""Certificates, print pages and box labels: fill an Unlayer HTML template, render a PDF."""

import base64
import io
import re
import subprocess
import threading
from datetime import datetime

import qrcode
from markupsafe import escape
from playwright.sync_api import sync_playwright

from ..repository import get_repo

# Used for prints and box labels until a layout is saved in the Print Designer
DEFAULT_PRINT_TEMPLATE = """
<div style="font-family:system-ui,sans-serif">
  <h1>%%artwork_title%%</h1>
  <p>%%artist_name%% · %%year%% · %%medium%% · %%dimensions%% · ID %%artwork_id%%</p>
  <img src="%%artwork_image_url%%" style="max-height:120mm">
  <p><img src="%%qr_code_url%%" style="width:40mm"></p>
</div>
"""

# %%tag%%, [[tag]], {{tag}} and the HTML-encoded brackets Unlayer sometimes produces
_TAG = re.compile(r"(?:%%|\[\[|\{\{|&#91;&#91;|&#123;&#123;|&lbrack;&lbrack;)\s*(\w+)\s*"
                  r"(?:%%|\]\]|\}\}|&#93;&#93;|&#125;&#125;|&rbrack;&rbrack;)")
_EMPTY_IMG = re.compile(r"<img\b[^>]*\bsrc=(['\"])\s*\1[^>]*>", re.IGNORECASE)


def _qr_data_uri(url: str) -> str:
    buf = io.BytesIO()
    qrcode.make(url).save(buf)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def tags(artwork, artist_name: str, used=None) -> dict:
    """The merge tags for one artwork. Pictures and the QR code only if the design uses them (`used`)."""
    repo = get_repo()
    want = lambda tag: used is None or tag in used
    box_url = repo.qr_url(artwork)  # where the QR code on a box label leads (the QR form, if set)
    text = {
        "artist_name": artist_name, "artwork_title": artwork.title, "year": artwork.year,
        "medium": artwork.medium, "dimensions": artwork.dimensions, "series": artwork.series,
        "edition_info": artwork.edition_info or "Unique", "artwork_id": artwork.id,
        "status": artwork.status, "price": artwork.price, "notes": artwork.notes,
        "description": artwork.description, "certificate_date": datetime.now().strftime("%Y-%m-%d"),
        "box_url": box_url,
    }
    values = {k: str(escape(v or "—")) for k, v in text.items()}
    for n, file_id in enumerate(artwork.images[:5], start=1):
        if want(f"artwork_image_url_{n}"):
            values[f"artwork_image_url_{n}"] = repo.image_data_uri(file_id)
    if want("artwork_image_url"):
        values["artwork_image_url"] = repo.image_data_uri(artwork.certificate_image)
    if want("qr_code_url"):
        values["qr_code_url"] = _qr_data_uri(box_url)
    values["signature_line"] = ('<span style="display:inline-block;border-bottom:1px solid #111;'
                                'min-width:260px;height:1.2em"></span>')
    return values


def fill(template_html: str, values: dict) -> str:
    """Replace known tags (unknown image tags become empty and their <img> is dropped)."""
    out = _TAG.sub(lambda m: values.get(m.group(1), "" if "image_url" in m.group(1) else m.group(0)),
                   template_html or "")
    return _EMPTY_IMG.sub("", out)


def pages(template_html: str, artworks, artist_name: str) -> str:
    """One page per artwork, as a full HTML document."""
    used = set(_TAG.findall(template_html or ""))
    body = "".join(f'<section style="break-after:page">{fill(template_html, tags(a, artist_name, used))}</section>'
                   for a in artworks)
    return f"""<!doctype html>
<html><head><meta charset="utf-8">
<style>
  @page {{ size: A4; margin: 20mm; }}
  html, body {{ margin: 0; padding: 0; }}
  * {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  img {{ max-width: 100%; height: auto; }}
  section:last-child {{ break-after: auto; }}
  a {{ color: inherit !important; text-decoration: none !important; }}
</style></head>
<body>{body}</body></html>"""


_install_lock = threading.Lock()


def ensure_chromium():
    """Download the PDF engine (Chromium, ~150 MB) if this computer doesn't have it yet. Safe to repeat."""
    from playwright._impl._driver import compute_driver_executable, get_driver_env
    with _install_lock:
        subprocess.run([*compute_driver_executable(), "install", "chromium"], env=get_driver_env(),
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def pdf(html: str) -> bytes:
    """Render HTML to an A4 PDF with headless Chromium (no network needed)."""
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:  # engine missing (first use, or deleted): fetch it once and retry
            ensure_chromium()
            browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(html, wait_until="load")
        data = page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
        browser.close()
        return data
