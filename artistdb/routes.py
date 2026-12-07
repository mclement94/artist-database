# artistdb/routes.py
"""All pages. Data goes through get_repo() (the Google Sheet + Drive), PDFs through services.documents."""

import io
import json
import os
import secrets
import threading
from dataclasses import replace

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, send_file, url_for
from werkzeug.utils import secure_filename

from . import updater
from .models import EDITABLE_FIELDS, Artwork
from .repository import (ConflictError, NotConfigured, NotFound, ScriptClient, StorageError, TemplateConflict,
                         connector_script, get_repo, looks_like_script_url, normalize_web_app_url, reset_repo,
                         split_connection_link)
from .repository.repo import QR_PLACEHOLDER
from .services import documents, images

bp = Blueprint("main", __name__)

STATUSES = ["working", "for_sale", "sold"]
TEXT_FIELDS = [f for f in EDITABLE_FIELDS if f not in ("for_sale", "images", "certificate_image")]
BULK_FIELDS = ["status", "for_sale", "price", "notes", "series", "year"]


# ---------------------------------------------------------------- home

@bp.route("/")
def home():
    return render_template("home.html", user=get_repo().user_name)


@bp.route("/refresh", methods=["POST"])
def refresh():
    """The ↻ Refresh button: forget the cache, back to the same page."""
    get_repo().refresh()
    back = request.referrer or ""
    return redirect(back if back.startswith(request.host_url) else url_for("main.home"))


@bp.route("/update", methods=["POST"])
def install_update():
    """The "Install update" button: swap in the new app, then quit (it restarts by itself)."""
    if not updater.available:
        return redirect(url_for("main.home"))
    try:
        updater.install(updater.available[1])
    except Exception as e:
        return render_template("error.html", title="The update didn't work", message=str(e)), 500
    threading.Timer(1.0, os._exit, [0]).start()
    return render_template("error.html", title="Updating…", reload_after=20,
                           message="The new version is being installed. This page reloads by itself in about "
                                   "20 seconds; if it doesn't, open Artist Database again.")


# ---------------------------------------------------------------- artworks

def _form_values() -> dict:
    values = {f: request.form.get(f, "") for f in TEXT_FIELDS}
    values["status"] = values["status"].strip() or "working"
    values["for_sale"] = "TRUE" if values["status"] == "for_sale" else "FALSE"
    return values


def _uploaded_images():
    """[(filename, bytes)] of the chosen photos, converted where needed (raises BadImage)."""
    return [images.prepare(secure_filename(f.filename) or "image.jpg", f.read())
            for f in request.files.getlist("images") if f and f.filename]


@bp.route("/uploads/<path:filename>")
def uploaded_file(filename):
    """An artwork picture (?size=600 for a small copy), from this computer's cache or Drive."""
    repo = get_repo()
    size = request.args.get("size", type=int)
    try:
        path = repo.image_sized(filename, min(size, 4000)) if size else repo.image_path(filename)
    except NotFound:
        abort(404)
    with open(path, "rb") as f:
        mime = "image/png" if f.read(8) == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    return send_file(path, mimetype=mime, max_age=86400)


@bp.route("/artworks")
def artwork_list():
    repo = get_repo()
    status = (request.args.get("status") or "").strip().lower()
    return render_template("artwork_list.html", artworks=repo.list_artworks(status if status in STATUSES else None),
                           status=status, loaded_at=repo.loaded_at(), rows_without_id=repo.rows_without_id(),
                           duplicate_ids=repo.duplicate_ids())


@bp.route("/artworks/<artwork_id>")
def artwork_detail(artwork_id):
    repo = get_repo()
    return render_template("artwork_detail.html", artwork=repo.get_artwork(artwork_id),
                           latest=repo.current_location(artwork_id))


@bp.route("/add-artwork", methods=["GET", "POST"])
def add_artwork():
    if request.method == "GET":
        return render_template("artwork_form.html", artwork=Artwork(id=""), conflicts=None)
    repo = get_repo()
    values, photos = _form_values(), _uploaded_images()
    new_id = repo.new_artwork_id()
    image_ids = [repo.upload_image(new_id, name, data) for name, data in photos]
    values.update(images=",".join(image_ids), certificate_image=image_ids[0] if image_ids else "")
    return redirect(url_for("main.artwork_detail", artwork_id=repo.create_artwork(values, artwork_id=new_id)))


@bp.route("/artworks/<artwork_id>/edit", methods=["GET", "POST"])
def edit_artwork(artwork_id):
    repo = get_repo()
    artwork = repo.get_artwork(artwork_id)
    if request.method == "GET":
        return render_template("artwork_form.html", artwork=artwork,
                               base_json=json.dumps(artwork.field_values()), conflicts=None)

    try:
        base = json.loads(request.form.get("_base") or "{}")  # the values when the page was opened
    except ValueError:
        base = {}
    changes = _form_values()
    # Pictures: those on the form, minus the ones ticked for removal, plus new uploads
    removed = set(request.form.getlist("delete_image_filenames"))
    image_ids = [x for x in (request.form.get("_images") or "").split(",") if x and x not in removed]
    image_ids += [repo.upload_image(artwork_id, name, data) for name, data in _uploaded_images()]
    chosen = request.form.get("certificate_image_filename")
    cert = chosen if chosen in image_ids else (image_ids[0] if image_ids else "")
    changes.update(images=",".join(image_ids), certificate_image=cert)

    try:
        repo.update_artwork(artwork_id, changes, base=base)
    except ConflictError as e:
        # Show the person's own values again, with what someone else changed meanwhile.
        # The next save compares against the Sheet as it is now, so it overwrites.
        mine = replace(artwork, **{f: changes[f] for f in TEXT_FIELDS}, images=image_ids,
                       certificate_image_filename=cert)
        current = {k: e.current.get(k, "") for k in base} or e.current
        return render_template("artwork_form.html", artwork=mine, base_json=json.dumps(current),
                               conflicts=e.conflicts), 409
    for file_id in removed:
        repo.trash_image(file_id)
    return redirect(url_for("main.artwork_detail", artwork_id=artwork_id))


@bp.route("/artworks/<artwork_id>/delete", methods=["POST"])
def delete_artwork(artwork_id):
    get_repo().delete_artwork(artwork_id)  # soft delete: deleted=TRUE in the Sheet
    return redirect(url_for("main.artwork_list"))


@bp.route("/artworks/reorder", methods=["POST"])
def reorder_artworks():
    """Drag and drop: {artwork_id, above_id, below_id}."""
    data = request.get_json(silent=True) or {}
    if not data.get("artwork_id"):
        return jsonify({"error": "Missing artwork_id"}), 400
    try:
        get_repo().move_artwork(str(data["artwork_id"]), data.get("above_id"), data.get("below_id"))
    except NotFound:
        return jsonify({"error": "Artwork not found"}), 404
    return jsonify({"success": True})


@bp.route("/artworks/bulk-update", methods=["POST"])
def bulk_update_artworks():
    """{artwork_ids, field, value}: one field for many artworks (sold ones are skipped)."""
    data = request.get_json(silent=True) or {}
    if not data.get("artwork_ids") or data.get("value") is None or data.get("field") not in BULK_FIELDS:
        return jsonify({"error": "Missing or unknown artwork_ids, field or value"}), 400
    updated, skipped = get_repo().bulk_update([str(i) for i in data["artwork_ids"]], data["field"],
                                              str(data["value"]))
    message = f"Updated {updated} artwork(s)"
    if skipped:
        message += f". {skipped} sold artwork(s) were skipped (cannot edit sold items)."
    return jsonify({"success": True, "message": message})


@bp.route("/artworks/<artwork_id>/box", methods=["GET", "POST"])
def box_page(artwork_id):
    """Location history; log a new location."""
    repo = get_repo()
    artwork = repo.get_artwork(artwork_id)
    location = (request.form.get("location") or "").strip()
    posted = request.method == "POST"
    if posted and location:
        repo.add_location(artwork.id, location, (request.form.get("note") or "").strip())
    return render_template("box_page.html", artwork=artwork, latest=repo.current_location(artwork.id),
                           history=repo.location_logs(artwork.id), success=posted and bool(location),
                           error="Location required." if posted and not location else None)


# ---------------------------------------------------------------- designs and PDFs

DESIGNERS = {
    "certificate": "Certificate Designer",
    "print": "Print Layout Designer",  # box labels and prints
}


def _designer(kind, preview_url):
    sample = get_repo().latest_artwork()
    return render_template("designer.html", kind=kind, title=DESIGNERS[kind], sample=sample,
                           preview_url=preview_url(sample) if sample else None,
                           unlayer_project_id=current_app.config["UNLAYER_PROJECT_ID"])


@bp.route("/certificate-designer")
def certificate_designer():
    return _designer("certificate", lambda a: url_for("main.certificate_pdf", artwork_id=a.id))


@bp.route("/print-layout-designer")
def print_layout_designer():
    return _designer("print", lambda a: url_for("main.print_designer_pdf", ids=a.id))


@bp.route("/api/<any(certificate, print):kind>-template", methods=["GET", "POST"])
def template_api(kind):
    repo = get_repo()
    if request.method == "GET":
        tpl = repo.get_template(kind)
        return jsonify({"design_json": json.loads(tpl["design_json"]) if tpl["design_json"] else None,
                        "updated_at": tpl["updated_at"]})
    data = request.get_json(silent=True) or {}
    if "design_json" not in data or "html" not in data:
        return "Missing design_json/html", 400
    try:
        updated_at = repo.save_template(kind, json.dumps(data["design_json"]), data["html"],
                                        base_updated_at=data.get("base_updated_at"), force=bool(data.get("force")))
    except TemplateConflict as e:
        return jsonify({"conflict": True, "updated_at": e.updated_at}), 409
    return jsonify({"ok": True, "updated_at": updated_at})


def _pdf(kind, artworks, name):
    """One page per artwork, in the saved design (labels fall back to a simple built-in one)."""
    if not artworks:
        return "Select at least one artwork to print.", 400
    html = get_repo().get_template(kind)["html"]
    if not html and kind == "certificate":
        return "No certificate design saved yet. Open the Certificate Designer and click Save.", 400
    pages = documents.pages(html or documents.DEFAULT_PRINT_TEMPLATE, artworks, current_app.config["ARTIST_NAME"])
    return send_file(io.BytesIO(documents.pdf(pages)), mimetype="application/pdf", download_name=name)


def _selected():
    return get_repo().get_many(v.strip() for v in request.args.getlist("ids") if v.strip())


@bp.route("/artworks/<artwork_id>/certificate")
def certificate_pdf(artwork_id):
    return _pdf("certificate", [get_repo().get_artwork(artwork_id)], f"certificate_{artwork_id}.pdf")


@bp.route("/certificates/pdf")
def certificates_pdf():
    return _pdf("certificate", _selected(), "certificates.pdf")


@bp.route("/artworks/<artwork_id>/box-label")
def box_label_pdf(artwork_id):
    return _pdf("print", [get_repo().get_artwork(artwork_id)], f"box_label_{artwork_id}.pdf")


@bp.route("/print-designer/pdf")
def print_designer_pdf():
    return _pdf("print", _selected(), "labels.pdf")


@bp.route("/print-designer")
def print_designer():
    return render_template("print_designer.html", artworks=get_repo().list_artworks())


# ---------------------------------------------------------------- QR form

@bp.route("/qr-form", methods=["GET", "POST"])
def qr_form():
    """The Google Form that QR codes on box labels open (stored in the Sheet: the same for everyone)."""
    repo = get_repo()
    error = None
    url = (request.form.get("url") or "").strip()
    if request.method == "POST" and not request.form.get("remove"):
        if not url.startswith("https://docs.google.com/forms/"):
            error = "That isn't a Google Form link. It should start with https://docs.google.com/forms/"
        elif QR_PLACEHOLDER not in url:
            error = (f"The link doesn't contain {QR_PLACEHOLDER}. In the form's pre-filled link, type "
                     f"{QR_PLACEHOLDER} as the answer to the Artwork question (step 5).")
    saved = request.method == "POST" and not error
    if saved:
        repo.set_qr_form_url("" if request.form.get("remove") else url)
    sample = repo.latest_artwork()
    return render_template("qr_form.html", current=repo.qr_form_url(), error=error, saved=saved,
                           placeholder=QR_PLACEHOLDER, test_url=repo.qr_url(sample) if sample else None)


# ---------------------------------------------------------------- connecting to the Sheet

def _pending_secret() -> str:
    """The secret key for a new connector script; stays the same until used."""
    path = os.path.join(current_app.config["DATA_DIR"], "connector_secret")
    if not os.path.isfile(path):
        with open(path, "w") as f:
            f.write(secrets.token_urlsafe(24))
    with open(path) as f:
        return f.read().strip()


def set_env_value(path: str, key: str, value: str):
    """Set KEY=value in the settings file (replacing an existing line)."""
    lines = open(path, encoding="utf-8").read().splitlines() if os.path.isfile(path) else []
    lines = [l for l in lines if not l.strip().startswith(f"{key}=")] + [f"{key}={value}"]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _connect(link: str):
    """Test a connection link and save it. Returns an error message, or None."""
    url, key = split_connection_link(link)
    if not looks_like_script_url(url):
        if "/projects/" in url or url.endswith("/edit") or "/d/" in url:
            return ("That is the address of the Apps Script editor, not the Web app link. In Apps Script, click "
                    "Deploy → Manage deployments and copy the URL under 'Web app' (it ends with /exec).")
        if url.endswith("/dev"):
            return ("That is the test link (ends with /dev). Use Deploy → Manage deployments and copy the "
                    "Web app URL that ends with /exec.")
        return ("That doesn't look like the Web app link. In Apps Script, click Deploy → Manage deployments "
                "and copy the URL under 'Web app' (it starts with https://script.google.com/ and ends with /exec).")
    if not key:
        return "The connection link is missing its key (the part after ?key=)."
    try:
        ScriptClient(link, tries=2, timeout=60).call("info")
    except StorageError as e:
        return str(e)
    full = f"{url}?key={key}"
    set_env_value(current_app.config["ENV_FILE"], "CONNECTION_LINK", full)
    current_app.config["CONNECTION_LINK"] = full
    reset_repo()
    return None


@bp.route("/setup", methods=["GET", "POST"])
def setup_needed():
    """Paste a connection link, or (owner, once) set up the connector script in the Sheet."""
    secret = _pending_secret()
    error = None
    if request.method == "POST":
        new_script = bool(request.form.get("web_app_url"))
        link = (f"{normalize_web_app_url(request.form['web_app_url'])}?key={secret}" if new_script
                else (request.form.get("connection_link") or "").strip())
        error = _connect(link)
        if not error:
            if new_script:  # this secret is now in use; a future new script gets a new one
                os.remove(os.path.join(current_app.config["DATA_DIR"], "connector_secret"))
            return redirect(url_for("main.connection", new=1))
    return render_template("setup_needed.html", error=error,
                           script=connector_script(secret, current_app.config["DRIVE_FOLDER_NAME"]),
                           connected=bool(current_app.config.get("CONNECTION_LINK")))


@bp.route("/connection")
def connection():
    """The link to give to other computers."""
    try:
        get_repo()
    except NotConfigured:
        return redirect(url_for("main.setup_needed"))
    return render_template("connection.html", link=current_app.config["CONNECTION_LINK"],
                           new=bool(request.args.get("new")))
