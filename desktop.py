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
import socket
import subprocess
import threading
import time
from urllib.parse import unquote

# Inside an installed app Playwright would keep Chromium in the .app (lost on every update).
# Use the normal shared spot instead.
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", os.path.expanduser("~/Library/Caches/ms-playwright"))

import requests
import webview
from waitress import serve
from webview.menu import Menu, MenuAction

from app import app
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


def _port_free(host, port) -> bool:
    with socket.socket() as s:
        return s.connect_ex((host, port)) != 0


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


LOADING_PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>
  html, body { height: 100%; margin: 0; font-family: -apple-system, system-ui, sans-serif; background: #fafafa; }
  body { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 22px; color: #333; }
  .spin { width: 44px; height: 44px; border: 4px solid #ddd; border-top-color: #111; border-radius: 50%;
          animation: s 0.9s linear infinite; }
  @keyframes s { to { transform: rotate(360deg); } }
  #slow { color: #888; font-size: 14px; visibility: hidden; }
</style></head><body>
  <div class="spin"></div>
  <div style="font-size:18px">Loading the artworks…</div>
  <div id="slow">Still loading. This can take a bit longer on a slow internet connection.</div>
  <script>setTimeout(function () { document.getElementById('slow').style.visibility = 'visible'; }, 12000);</script>
</body></html>"""


def _load_then_show(url):
    """While the loading screen shows: fetch the Sheet and the designs. Then show the app; pictures follow quietly."""
    from artistdb.repository import NotConfigured, get_repo
    done = threading.Event()

    def load():
        with app.app_context():
            try:
                get_repo().preload()
            except NotConfigured:
                pass  # first start: the setup page asks for the connection link
            except Exception:
                log.exception("loading the Sheet failed")  # the app's pages explain what's wrong
            finally:
                done.set()
            try:
                get_repo().preload_rest()
            except Exception:
                log.exception("loading designs and pictures failed")

    threading.Thread(target=load, daemon=True).start()
    started = time.time()
    done.wait(timeout=60)  # never keep people waiting forever
    log.info("loading screen shown for %.1fs", time.time() - started)
    window.load_url(url)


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

    window = webview.create_window("Artist Database", html=LOADING_PAGE, js_api=Api(url),
                                   width=1280, height=860, min_size=(900, 600))
    webview.start(_load_then_show, (url,), menu=[Menu("Help", [
        MenuAction("Check for Updates…", check_updates),
        MenuAction("Show Log File", show_log),
        MenuAction(f"Version {VERSION}", lambda: None),
    ])])


if __name__ == "__main__":
    main()
