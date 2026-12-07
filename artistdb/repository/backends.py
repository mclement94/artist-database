# artistdb/repository/backends.py
"""
Talks to the "Artist Database connector": a small Google Apps Script that
lives inside the shared Google Sheet (see apps_script.gs) and is deployed
as a Web app. No Google Cloud project or sign-in is needed on the
computers running the app; they only need the connection link
(the Web app URL with ?key=...).

ScriptSheets / ScriptDrive expose the small set of methods the Repository
uses. fake.py has in-memory versions with the same methods for tests.

Every request is retried with exponential backoff on quota errors (429),
temporary server errors (5xx) and network hiccups.
"""

import base64
import random
import re
import time
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import requests

RETRY_STATUSES = {429, 500, 502, 503, 504}
QUOTA_HINTS = ("too many", "service invoked", "rate", "quota", "simultaneous", "timed out", "lock")


class StorageError(Exception):
    """A problem talking to Google, worth showing to the person in plain words."""


class WriteConflict(Exception):
    """The sheet changed between reading and writing (checked inside the script's lock)."""


def split_connection_link(link: str):
    """'https://script.google.com/macros/s/X/exec?key=K' -> (url without key, key)"""
    link = (link or "").strip()
    u = urlparse(link)
    q = parse_qs(u.query)
    key = (q.pop("key", [""])[0] or "").strip()
    url = urlunparse(u._replace(query=urlencode({k: v[0] for k, v in q.items()})))
    return url, key


_SCRIPT_PATH = re.compile(r"^/(a/macros/[^/]+|macros)/s/[A-Za-z0-9_-]{20,}/exec/?$")
_DEPLOYMENT_ID = re.compile(r"^AKfy[A-Za-z0-9_-]{20,}$")


def looks_like_script_url(url: str) -> bool:
    """Web app URL, incl. the Workspace form .../a/macros/<domain>/s/<id>/exec"""
    u = urlparse(url)
    return u.scheme == "https" and u.netloc == "script.google.com" and bool(_SCRIPT_PATH.match(u.path))


def normalize_web_app_url(text: str) -> str:
    """Accept the Web app URL or just the deployment ID (AKfy...) and return the /exec URL."""
    text = (text or "").strip().strip("'\"<>")
    if _DEPLOYMENT_ID.match(text):
        return f"https://script.google.com/macros/s/{text}/exec"
    url = split_connection_link(text)[0]
    return url.rstrip("/") if url.endswith("/exec/") else url


class ScriptClient:
    def __init__(self, connection_link: str, *, session=None, sleep=time.sleep, tries: int = 6, timeout: int = 120):
        self.url, self.key = split_connection_link(connection_link)
        self.session = session or requests.Session()
        self.sleep = sleep
        self.tries = tries
        self.timeout = timeout

    def call(self, op: str, **args):
        payload = {"key": self.key, "op": op, "args": args}
        for attempt in range(self.tries):
            last = attempt == self.tries - 1
            try:
                # Apps Script answers a POST with a redirect to the result,
                # which must be fetched with GET; requests does that.
                resp = self.session.post(self.url, json=payload, timeout=self.timeout, allow_redirects=True)
            except (requests.ConnectionError, requests.Timeout) as e:
                if last:
                    raise StorageError("Could not reach Google. Check your internet connection and try again.") from e
                self._backoff(attempt)
                continue

            if resp.status_code in RETRY_STATUSES:
                if last:
                    raise StorageError("Google's usage limit was reached. Wait a minute and try again.")
                self._backoff(attempt)
                continue
            if resp.status_code == 404:
                raise StorageError("The connection link is not valid (Google says 'not found'). "
                                   "Check the link, or deploy the script again (see SETUP.md).")
            try:
                data = resp.json()
            except ValueError:
                raise StorageError(
                    "The connector script did not answer properly. In Apps Script, check that it is deployed "
                    "as a Web app with 'Execute as: Me' and 'Who has access: Anyone'."
                )

            if data.get("ok"):
                return data.get("result")
            error = str(data.get("error") or "unknown error")
            if data.get("code") == 403 and "key" in error.lower():
                raise StorageError("The connection link has the wrong key. Ask for the current link.")
            if any(h in error.lower() for h in QUOTA_HINTS) and not last:
                self._backoff(attempt)
                continue
            raise StorageError(f"Google Sheet connector error: {error}")

    def _backoff(self, attempt: int):
        self.sleep(min(2 ** attempt, 32) + random.random())


class ScriptSheets:
    def __init__(self, client: ScriptClient):
        self.c = client

    def info(self) -> dict:
        return self.c.call("info")

    def tabs(self) -> dict:
        return self.c.call("tabs")

    def add_tab(self, title: str, hidden: bool = False) -> int:
        return self.c.call("add_tab", title=title, hidden=hidden)

    def read_tabs(self, titles: list, raw_dates: bool = False) -> dict:
        """Cell values as shown in the Sheet; with raw_dates, real dates come as ISO (UTC) text."""
        data = self.c.call("read_tabs", titles=list(titles), raw_dates=raw_dates)
        return {t: [["" if c is None else str(c) for c in row] for row in rows] for t, rows in data.items()}

    def write_cells(self, tab: str, cells: list, expect: list = None):
        """
        cells:  [(row, col, value)] to write (1-based).
        expect: [(row, col, value)] that must still hold, checked under the
                script's lock; otherwise nothing is written -> WriteConflict.
        """
        if not cells:
            return
        res = self.c.call("write_cells", tab=tab, cells=[list(c) for c in cells],
                          expect=[list(e) for e in (expect or [])])
        if res and res.get("conflict"):
            raise WriteConflict(res)

    def append_rows(self, tab: str, rows: list):
        if rows:
            self.c.call("append_rows", tab=tab, rows=[[str(v) for v in r] for r in rows])

    def protect_column(self, gid: int, col: int, description: str):
        self.c.call("protect_column", gid=gid, col=col, description=description)

    def protected_descriptions(self) -> set:
        return set(self.c.call("protected_descriptions") or [])


class ScriptDrive:
    def __init__(self, client: ScriptClient):
        self.c = client

    def ensure_app_folder(self, name: str) -> str:
        return self.c.call("ensure_app_folder", name=name)

    def find(self, name: str, parent: str, *, folder: bool = False):
        return self.c.call("find", name=name, parent=parent, folder=folder)

    def create_folder(self, name: str, parent: str) -> str:
        return self.c.call("create_folder", name=name, parent=parent)

    def upload(self, name: str, data: bytes, mime: str, parent: str, props: dict = None) -> str:
        return self.c.call("upload", name=name, data=base64.b64encode(data).decode("ascii"),
                           mime=mime, parent=parent, props=props or None)

    def update_content(self, file_id: str, data: bytes, mime: str):
        self.c.call("update_content", id=file_id, data=base64.b64encode(data).decode("ascii"), mime=mime)

    def download(self, file_id: str) -> bytes:
        return base64.b64decode(self.c.call("download", id=file_id))

    def modified_time(self, file_id: str) -> str:
        return self.c.call("modified_time", id=file_id)

    def move(self, file_id: str, new_parent: str):
        self.c.call("move", id=file_id, new_parent=new_parent)
