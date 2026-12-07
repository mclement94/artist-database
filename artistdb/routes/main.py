# artistdb/routes/main.py
"""Home page, the Refresh button, and connecting the app to the Google Sheet."""

import os
import secrets
import threading

from flask import Blueprint, current_app, redirect, render_template, request, url_for

from .. import updater
from ..repository import (
    NotConfigured,
    ScriptClient,
    StorageError,
    connector_script,
    get_repo,
    looks_like_script_url,
    normalize_web_app_url,
    reset_repo,
    split_connection_link,
)
from ..repository.repo import QR_PLACEHOLDER

bp = Blueprint("main", __name__)


@bp.route("/")
def home():
    repo = get_repo()
    return render_template("home.html", user=repo.user_name)


@bp.route("/refresh", methods=["POST"])
def refresh():
    """Drop the 30-second cache so the next page shows the latest Sheet data."""
    get_repo().refresh()
    back = request.form.get("next") or request.referrer or url_for("main.home")
    if not back.startswith(("/", f"http://127.0.0.1:{current_app.config['PORT']}/")):
        back = url_for("main.home")
    return redirect(back)


# ---------------------------------------------------------------- connecting

def _pending_secret() -> str:
    """The secret key for a new connector script; stays the same until used."""
    path = os.path.join(current_app.config["DATA_DIR"], "connector_secret")
    if not os.path.isfile(path):
        with open(path, "w") as f:
            f.write(secrets.token_urlsafe(24))
    with open(path) as f:
        return f.read().strip()


def set_env_value(path: str, key: str, value: str):
    """Set KEY=value in the .env file (replacing an existing line)."""
    lines = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _connect(link: str):
    """Test a connection link; on success store it in .env. Returns an error message or None."""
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
    return render_template("error.html", title="Updating…",
                           message="The new version is being installed. This page reloads by itself in "
                                   "about 20 seconds; if it doesn't, open Artist Database again.",
                           reload_after=20)


@bp.route("/qr-form", methods=["GET", "POST"])
def qr_form():
    """Set the Google Form that QR codes on box labels open (stored in the Sheet, so it's the same for everyone)."""
    repo = get_repo()
    error, saved = None, False
    if request.method == "POST":
        url = (request.form.get("url") or "").strip()
        if request.form.get("remove"):
            repo.set_qr_form_url("")
            saved = True
        elif not url.startswith("https://docs.google.com/forms/"):
            error = "That isn't a Google Form link. It should start with https://docs.google.com/forms/"
        elif QR_PLACEHOLDER not in url:
            error = (f"The link doesn't contain {QR_PLACEHOLDER}. In the form's pre-filled link, type "
                     f"{QR_PLACEHOLDER} as the answer to the Artwork question (step 5).")
        else:
            repo.set_qr_form_url(url)
            saved = True
    sample = repo.latest_artwork()
    return render_template("qr_form.html", current=repo.qr_form_url(), error=error, saved=saved,
                           placeholder=QR_PLACEHOLDER, test_url=repo.qr_url(sample) if sample else None)


@bp.route("/ping")
def ping():
    """Lets app.py see that the app is already running."""
    return "artist-database"


@bp.route("/setup", methods=["GET", "POST"])
def setup_needed():
    secret = _pending_secret()
    error = None
    if request.method == "POST":
        if request.form.get("web_app_url"):
            link = f"{normalize_web_app_url(request.form['web_app_url'])}?key={secret}"
        else:
            link = (request.form.get("connection_link") or "").strip()
        error = _connect(link)
        if not error:
            if request.form.get("web_app_url"):
                # This secret is now in use; a future new script gets a new one
                os.remove(os.path.join(current_app.config["DATA_DIR"], "connector_secret"))
            return redirect(url_for("main.connection", new=1))
    return render_template(
        "setup_needed.html",
        script=connector_script(secret, current_app.config["DRIVE_FOLDER_NAME"]),
        error=error,
        connected=bool(current_app.config.get("CONNECTION_LINK")),
    )


@bp.route("/connection")
def connection():
    """The link to give to other computers."""
    try:
        get_repo()
    except NotConfigured:
        return redirect(url_for("main.setup_needed"))
    return render_template("connection.html", link=current_app.config["CONNECTION_LINK"],
                           new=bool(request.args.get("new")))
