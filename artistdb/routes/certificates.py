# artistdb/routes/certificates.py
"""Certificate + print designers (Unlayer), their templates, and the PDFs made from them."""

import io
import json

from flask import Blueprint, Response, current_app, jsonify, render_template, request, send_file

from ..repository import TemplateConflict, get_repo
from ..services import documents

bp = Blueprint("certificates", __name__)


def send_pdf(html: str, name: str):
    return send_file(io.BytesIO(documents.pdf(html)), mimetype="application/pdf", download_name=name)


def print_pdf(artworks, name: str):
    """Artworks on the Print Designer layout (or the built-in default)."""
    template = get_repo().get_template("print")["html"] or documents.DEFAULT_PRINT_TEMPLATE
    return send_pdf(documents.pages(template, artworks, current_app.config["ARTIST_NAME"]), name)


# ---------------------------------------------------------------- designer pages + template API

@bp.route("/certificate-designer")
def certificate_designer():
    return render_template("certificate_designer.html", sample=get_repo().latest_artwork(),
                           unlayer_project_id=current_app.config["UNLAYER_PROJECT_ID"])


@bp.route("/print-layout-designer")
def print_layout_designer():
    return render_template("print_layout_designer.html", sample=get_repo().latest_artwork(),
                           unlayer_project_id=current_app.config["UNLAYER_PROJECT_ID"])


@bp.route("/api/<any(certificate, print):kind>-template", methods=["GET"])
def template_get(kind):
    tpl = get_repo().get_template(kind)
    design = json.loads(tpl["design_json"]) if tpl["design_json"] else None
    return jsonify({"design_json": design, "updated_at": tpl["updated_at"]})


@bp.route("/api/<any(certificate, print):kind>-template", methods=["POST"])
def template_save(kind):
    data = request.get_json(silent=True) or {}
    if "design_json" not in data or "html" not in data:
        return "Missing design_json/html", 400
    try:
        updated_at = get_repo().save_template(kind, json.dumps(data["design_json"]), data["html"],
                                              base_updated_at=data.get("base_updated_at"),
                                              force=bool(data.get("force")))
    except TemplateConflict as e:
        return jsonify({"conflict": True, "updated_at": e.updated_at}), 409
    return jsonify({"ok": True, "updated_at": updated_at})


# ---------------------------------------------------------------- PDFs

def certificates(artworks, name: str):
    template = get_repo().get_template("certificate")["html"]
    if not template:
        return Response("No certificate design saved yet. Open the Certificate Designer and click Save.", 400)
    return send_pdf(documents.pages(template, artworks, current_app.config["ARTIST_NAME"]), name)


def _selected():
    return get_repo().get_many(v.strip() for v in request.args.getlist("ids") if v.strip())


@bp.route("/artworks/<artwork_id>/certificate")
def certificate_pdf(artwork_id):
    return certificates([get_repo().get_artwork(artwork_id)], f"certificate_{artwork_id}.pdf")


@bp.route("/certificates/pdf")
def certificates_pdf():
    """Certificates for the artworks selected in the list, one per page."""
    artworks = _selected()
    if not artworks:
        return Response("Select at least one artwork to print.", 400)
    return certificates(artworks, "certificates.pdf")


@bp.route("/print-designer")
def print_designer():
    return render_template("print_designer.html", artworks=get_repo().list_artworks())


@bp.route("/print-designer/pdf")
def print_designer_pdf():
    artworks = _selected()
    if not artworks:
        return Response("Select at least one artwork to print.", 400)
    return print_pdf(artworks, "labels.pdf")
