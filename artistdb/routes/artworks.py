# artistdb/routes/artworks.py
"""
Artwork list / add / edit / delete / reorder / bulk update.
All data access goes through the Repository (Google Sheet + Drive).
"""

import json
from dataclasses import replace

from flask import Blueprint, abort, jsonify, redirect, render_template, request, send_file, url_for

from ..repository import ConflictError, NotFound, get_repo
from werkzeug.utils import secure_filename

from ..services import images

bp = Blueprint("artworks", __name__)

STATUSES = ["working", "for_sale", "sold"]


def _form_values() -> dict:
    """The editable text fields from the add/edit form."""
    f = request.form
    status = (f.get("status") or "working").strip()
    return {
        "title": f.get("title", ""),
        "year": f.get("year", ""),
        "series": f.get("series", ""),
        "medium": f.get("medium", ""),
        "dimensions": f.get("dimensions", ""),
        "description": f.get("description", ""),
        "edition_type": f.get("edition_type", ""),
        "edition_info": f.get("edition_info", ""),
        "status": status,
        "for_sale": "TRUE" if status == "for_sale" else "FALSE",
        "price": f.get("price", ""),
        "notes": f.get("notes", ""),
    }


def _uploaded_images():
    """[(safe filename, bytes)] of the chosen photos, converted where needed (raises BadImage)."""
    files = [f for f in request.files.getlist("images") if f and f.filename]
    return [images.prepare(secure_filename(f.filename) or "image.jpg", f.read()) for f in files]


@bp.route("/uploads/<path:filename>")
def uploaded_file(filename):
    """Serve an artwork image (from the local cache, downloaded from Drive if needed)."""
    repo = get_repo()
    size = request.args.get("size", type=int)  # ?size=600: a smaller copy, much faster to show
    try:
        path = repo.image_sized(filename, min(size, 4000)) if size else repo.image_path(filename)
    except NotFound:
        abort(404)
    with open(path, "rb") as f:
        mime = "image/png" if f.read(8) == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    return send_file(path, mimetype=mime, max_age=86400)


@bp.route("/artworks")
def artwork_list():
    """List artworks with optional status filter (working / for_sale / sold)."""
    repo = get_repo()
    status = (request.args.get("status") or "").strip().lower()
    artworks = repo.list_artworks(status if status in STATUSES else None)
    return render_template(
        "artwork_list.html",
        artworks=artworks,
        status=status,
        loaded_at=repo.loaded_at(),
        rows_without_id=repo.rows_without_id(),
        duplicate_ids=repo.duplicate_ids(),
    )


@bp.route("/artworks/<artwork_id>")
def artwork_detail(artwork_id):
    repo = get_repo()
    artwork = repo.get_artwork(artwork_id)
    return render_template("artwork_detail.html", artwork=artwork, latest=repo.current_location(artwork_id))


@bp.route("/add-artwork", methods=["GET", "POST"])
def add_artwork():
    if request.method == "POST":
        repo = get_repo()
        values = _form_values()
        photos = _uploaded_images()
        new_id = repo.new_artwork_id()
        image_ids = [repo.upload_image(new_id, name, data) for name, data in photos]
        values["images"] = ",".join(image_ids)
        values["certificate_image"] = image_ids[0] if image_ids else ""
        artwork_id = repo.create_artwork(values, artwork_id=new_id)
        return redirect(url_for("artworks.artwork_detail", artwork_id=artwork_id))

    return render_template("add_artwork.html")


@bp.route("/artworks/<artwork_id>/edit", methods=["GET", "POST"])
def edit_artwork(artwork_id):
    repo = get_repo()
    artwork = repo.get_artwork(artwork_id)

    if request.method == "GET":
        return render_template("edit_artwork.html", artwork=artwork,
                               base_json=json.dumps(artwork.field_values()), conflicts=None)

    try:
        base = json.loads(request.form.get("_base") or "{}")
    except ValueError:
        base = {}

    changes = _form_values()

    # Images: the list shown on the form, minus removed ones, plus new uploads
    image_ids = [x for x in (request.form.get("_images") or "").split(",") if x]
    removed = set(request.form.getlist("delete_image_filenames"))
    image_ids = [x for x in image_ids if x not in removed]
    for name, data in _uploaded_images():
        image_ids.append(repo.upload_image(artwork_id, name, data))
    chosen = request.form.get("certificate_image_filename")
    cert = chosen if chosen in image_ids else (image_ids[0] if image_ids else "")
    changes["images"] = ",".join(image_ids)
    changes["certificate_image"] = cert

    try:
        repo.update_artwork(artwork_id, changes, base=base)
    except ConflictError as e:
        # Show the person their own values again, with what changed meanwhile.
        mine = replace(
            artwork,
            **{k: v for k, v in changes.items() if k in ("title", "year", "series", "medium", "dimensions",
                                                     "description", "edition_type", "edition_info",
                                                     "status", "price", "notes")},
            images=image_ids,
            certificate_image_filename=cert,
        )
        # Next save compares against the sheet as it is now -> it will overwrite.
        current_base = {k: e.current.get(k, "") for k in base} or e.current
        return render_template("edit_artwork.html", artwork=mine, base_json=json.dumps(current_base),
                               conflicts=e.conflicts), 409

    for file_id in removed:
        repo.trash_image(file_id)
    return redirect(url_for("artworks.artwork_detail", artwork_id=artwork_id))


@bp.route("/artworks/<artwork_id>/delete", methods=["POST"])
def delete_artwork(artwork_id):
    """Soft delete: the row stays in the sheet, marked deleted=TRUE."""
    get_repo().delete_artwork(artwork_id)
    return redirect(url_for("artworks.artwork_list"))


@bp.route("/artworks/reorder", methods=["POST"])
def reorder_artworks():
    """
    Drag-and-drop. Expects JSON:
      { artwork_id: "A7F3K2", above_id: "12" | null, below_id: "A9XY22" | null }
    Only the moved artwork's sort_order cell is written.
    """
    data = request.get_json(silent=True) or {}
    if not data.get("artwork_id"):
        return jsonify({"error": "Missing artwork_id"}), 400
    try:
        get_repo().move_artwork(str(data["artwork_id"]), data.get("above_id"), data.get("below_id"))
    except NotFound:
        return jsonify({"error": "Artwork not found"}), 404
    return jsonify({"success": True}), 200


@bp.route("/artworks/bulk-update", methods=["POST"])
def bulk_update_artworks():
    """
    Bulk update multiple artworks with the same setting.
    Expects JSON: { artwork_ids: ["1", "A7F3K2"], field: "status", value: "for_sale" }
    Sold artworks are skipped.
    """
    data = request.get_json(silent=True) or {}
    if not data.get("artwork_ids") or not data.get("field") or data.get("value") is None:
        return jsonify({"error": "Missing artwork_ids, field, or value"}), 400

    allowed_fields = ["status", "for_sale", "price", "notes", "series", "year"]
    field = data["field"]
    if field not in allowed_fields:
        return jsonify({"error": f"Field '{field}' is not allowed for bulk update"}), 400

    updated, skipped = get_repo().bulk_update([str(i) for i in data["artwork_ids"]], field, str(data["value"]))
    message = f"Updated {updated} artwork(s)"
    if skipped:
        message += f". {skipped} sold artwork(s) were skipped (cannot edit sold items)."
    return jsonify({"success": True, "message": message}), 200
