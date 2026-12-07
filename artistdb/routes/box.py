# artistdb/routes/box.py
"""Box page (location history, log a new location) and the box label PDF."""

from flask import Blueprint, render_template, request

from ..repository import get_repo
from .certificates import print_pdf

bp = Blueprint("box", __name__)


@bp.route("/artworks/<artwork_id>/box", methods=["GET", "POST"])
def box_page(artwork_id):
    repo = get_repo()
    artwork = repo.get_artwork(artwork_id)
    location = (request.form.get("location") or "").strip()
    if request.method == "POST" and location:
        repo.add_location(artwork.id, location, (request.form.get("note") or "").strip())
    return render_template(
        "box_page.html",
        artwork=artwork,
        latest=repo.current_location(artwork.id),
        history=repo.location_logs(artwork.id),
        success=request.method == "POST" and bool(location),
        error="Location required." if request.method == "POST" and not location else None,
    )


@bp.route("/artworks/<artwork_id>/box-label")
def box_label_pdf(artwork_id):
    return print_pdf([get_repo().get_artwork(artwork_id)], f"box_label_{artwork_id}.pdf")
