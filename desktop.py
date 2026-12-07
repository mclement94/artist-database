# desktop.py
"""
Entry point of the installed Mac app (Artist Database.app, built by build_mac.sh).

Runs the web app in the background and shows it in its own window.
Closing the window quits the app. PDFs are saved to Downloads and opened
in Preview; the Google Sheet link opens in the normal browser.
"""

import json
import logging
import os
import re
import subprocess
import threading
from urllib.parse import unquote

# Inside an installed app Playwright would keep Chromium in the .app (lost on every update).
# Use the normal shared spot instead.
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", os.path.expanduser("~/Library/Caches/ms-playwright"))

import requests
import webview
from waitress import serve
from webview.menu import Menu, MenuAction

from app import _port_free, app
from artistdb import updater
from artistdb.services import documents
from artistdb.version import VERSION

LOG_FILE = os.path.join(app.config["DATA_DIR"], "app.log")
logging.basicConfig(filename=LOG_FILE, level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("desktop")
window = None


def _alert(message: str):
    window.evaluate_js(f"alert({json.dumps(message)})")


class Api:
    """Called from static/app.js as window.pywebview.api.<name>(...)."""

    def __init__(self, base_url):
        self.base_url = base_url

    def open_pdf(self, url):
        """Make the PDF, save it in Downloads and open it in Preview. Returns an error message or ""."""
        if not url.startswith(self.base_url):
            return "Not a PDF of this app."
        try:
            r = requests.get(url, timeout=600)
        except requests.RequestException as e:
            return f"Could not make the PDF: {e}"
        if r.status_code != 200 or not r.headers.get("Content-Type", "").startswith("application/pdf"):
            m = re.search(r"<p>(.*?)</p>", r.text, re.S)
            return re.sub(r"<[^>]+>", "", m.group(1) if m else r.text).strip()[:500] or "Could not make the PDF."
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)', r.headers.get("Content-Disposition", ""))
        name = os.path.basename(unquote(m.group(1))) if m else "artwork.pdf"
        stem, ext = os.path.splitext(name)
        path, n = os.path.join(os.path.expanduser("~/Downloads"), name), 2
        while os.path.exists(path):
            path, n = os.path.join(os.path.expanduser("~/Downloads"), f"{stem} ({n}){ext}"), n + 1
        with open(path, "wb") as f:
            f.write(r.content)
        subprocess.run(["open", path])
        return ""


def check_updates():
    try:
        found = updater.latest()
    except Exception as e:
        _alert(f"Could not check for updates. Is the internet connected?\n\n{e}")
        return
    if not found:
        _alert(f"You're up to date: Artist Database {VERSION} is the newest version.")
        return
    updater.available = found
    if window.create_confirmation_dialog(
            "Update available", f"Version {found[0]} is ready (you have {VERSION}). Install it now? "
                                "The app restarts by itself in a few seconds."):
        try:
            updater.install(found[1])
        except Exception as e:
            log.exception("update failed")
            _alert(f"The update didn't work: {e}")
            return
        window.destroy()


def show_log():
    subprocess.run(["open", "-R", LOG_FILE])


def _background(fn, what):
    def run():
        try:
            fn()
        except Exception:
            log.exception("%s failed", what)
    threading.Thread(target=run, daemon=True).start()


def _check_quietly():
    updater.available = updater.latest()


def _preload():
    """Fetch the Sheet while the window opens, so the artwork list is ready when you click it."""
    from artistdb.repository import NotConfigured, get_repo
    with app.app_context():
        try:
            get_repo().preload()
        except NotConfigured:
            pass  # first start: the setup page asks for the connection link


def main():
    global window
    host, port = app.config["HOST"], app.config["PORT"]
    while not _port_free(host, port):
        port += 1
    url = f"http://{host}:{port}/"
    log.info("starting %s on %s", VERSION, url)
    threading.Thread(target=serve, args=(app,), kwargs={"host": host, "port": port, "threads": 8},
                     daemon=True).start()
    while _port_free(host, port):  # wait until the server listens
        threading.Event().wait(0.05)
    _background(documents.ensure_chromium, "installing the PDF engine")
    _background(_check_quietly, "update check")
    _background(_preload, "loading the Sheet")

    window = webview.create_window("Artist Database", url, js_api=Api(url),
                                   width=1280, height=860, min_size=(900, 600))
    webview.start(menu=[Menu("Help", [
        MenuAction("Check for Updates…", check_updates),
        MenuAction("Show Log File", show_log),
        MenuAction(f"Version {VERSION}", lambda: None),
    ])])


if __name__ == "__main__":
    main()
