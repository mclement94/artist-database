"""The connector client (ScriptClient / ScriptSheets / ScriptDrive), no network."""

import base64
import json

import pytest
import requests

from artistdb.repository import Repository, build_repo
from artistdb.repository.backends import (
    ScriptClient, ScriptDrive, ScriptSheets, StorageError, WriteConflict, split_connection_link,
)
from fakes import FakeDrive, FakeSheets

from conftest import PNG

LINK = "https://script.google.com/macros/s/ABC123/exec?key=s3cret"


class Resp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body
        self.text = text if text is not None else json.dumps(body)

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


class Session:
    """Replays a list of responses (or exceptions) and records requests."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.posts = []

    def post(self, url, json=None, timeout=None, allow_redirects=True):
        self.posts.append((url, json))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def client(*responses):
    sleeps = []
    c = ScriptClient(LINK, session=Session(*responses), sleep=sleeps.append)
    return c, sleeps


def test_split_connection_link():
    assert split_connection_link(LINK) == ("https://script.google.com/macros/s/ABC123/exec", "s3cret")


def test_key_sent_in_body_not_url():
    c, _ = client(Resp(body={"ok": True, "result": {"a": 1}}))
    assert c.call("tabs") == {"a": 1}
    url, body = c.session.posts[0]
    assert "s3cret" not in url and body == {"key": "s3cret", "op": "tabs", "args": {}}


def test_retries_quota_and_network_errors_with_backoff():
    c, sleeps = client(
        Resp(429, body={}),
        requests.ConnectionError("down"),
        Resp(body={"ok": False, "error": "Service invoked too many times for one day"}),
        Resp(body={"ok": True, "result": 5}),
    )
    assert c.call("tabs") == 5
    assert len(sleeps) == 3 and sleeps[0] < sleeps[1] < sleeps[2]


def test_gives_up_with_friendly_message():
    c, _ = client(*[Resp(429, body={})] * 6)
    with pytest.raises(StorageError, match="usage limit"):
        c.call("tabs")


def test_wrong_key_message():
    c, _ = client(Resp(body={"ok": False, "code": 403, "error": "Wrong key"}))
    with pytest.raises(StorageError, match="wrong key"):
        c.call("tabs")


def test_html_answer_means_wrong_deployment_settings():
    c, _ = client(Resp(200, body=None, text="<html>Sign in</html>"))
    with pytest.raises(StorageError, match="Who has access: Anyone"):
        c.call("tabs")


def test_not_configured_without_valid_link(tmp_path):
    from artistdb.repository import NotConfigured
    for link in ("", "https://example.com/exec?key=x", "https://script.google.com/macros/s/X/exec"):
        with pytest.raises(NotConfigured):
            build_repo({"CONNECTION_LINK": link, "IMAGE_CACHE_DIR": str(tmp_path)})


# ---------------------------------------------------------------- full round trip through the protocol

class ScriptEmulator:
    """
    Behaves like apps_script.gs on the wire (JSON in, JSON out), backed by
    the in-memory fakes. Lets the real ScriptClient/ScriptSheets/ScriptDrive
    and Repository run end to end.
    """

    def __init__(self):
        self.sheets, self.drive = FakeSheets(), FakeDrive()

    def post(self, url, json=None, timeout=None, allow_redirects=True):
        if json["key"] != "s3cret":
            return Resp(body={"ok": False, "code": 403, "error": "Wrong key"})
        a, op = json["args"], json["op"]
        s, d = self.sheets, self.drive
        try:
            result = {
                "info": lambda: {"sheet_id": "SHEETXYZ", "name": "Archive", "tz": "Europe/Brussels"},
                "tabs": s.tabs,
                "add_tab": lambda: s.add_tab(a["title"], a.get("hidden")),
                "read_tabs": lambda: s.read_tabs(a["titles"]),
                "write_cells": lambda: self._write(a),
                "append_rows": lambda: s.append_rows(a["tab"], a["rows"]),
                "protect_column": lambda: s.protect_column(a["gid"], a["col"], a["description"]),
                "protected_descriptions": lambda: sorted(s.protected_descriptions()),
                "ensure_app_folder": lambda: d.ensure_app_folder(a["name"]),
                "find": lambda: d.find(a["name"], a["parent"], folder=a["folder"]),
                "create_folder": lambda: d.create_folder(a["name"], a["parent"]),
                "upload": lambda: d.upload(a["name"], base64.b64decode(a["data"]), a["mime"], a["parent"], a["props"]),
                "update_content": lambda: d.update_content(a["id"], base64.b64decode(a["data"]), a["mime"]),
                "download": lambda: base64.b64encode(d.download(a["id"])).decode(),
                "modified_time": lambda: d.modified_time(a["id"]),
                "move": lambda: d.move(a["id"], a["new_parent"]),
            }[op]()
        except KeyError:
            return Resp(body={"ok": False, "error": "Unknown operation"})
        return Resp(body={"ok": True, "result": result})

    def _write(self, a):
        try:
            self.sheets.write_cells(a["tab"], [tuple(c) for c in a["cells"]], [tuple(e) for e in a["expect"]])
        except WriteConflict:
            return {"conflict": True}
        return {"conflict": False}


def test_repository_over_the_wire(tmp_path):
    emu = ScriptEmulator()
    c = ScriptClient(LINK, session=emu)
    repo = Repository(ScriptSheets(c), ScriptDrive(c), image_cache_dir=str(tmp_path), user_name="bob")
    aid = repo.create_artwork({"title": "Wire", "medium": "Ink", "year": "2020"})
    assert repo.sheet_id == "SHEETXYZ"
    base = repo.get_artwork(aid).field_values()
    repo.update_artwork(aid, dict(base, title="Wired"), base=base)
    repo.refresh()
    assert repo.get_artwork(aid).title == "Wired" and repo.get_artwork(aid).year == "2020"
    fid = repo.upload_image(aid, "p.png", PNG)
    other = Repository(ScriptSheets(c), ScriptDrive(c), image_cache_dir=str(tmp_path / "other"))
    assert open(other.image_path(fid), "rb").read() == PNG
    t = repo.save_template("print", "{}", "<p>x</p>")
    assert repo.get_template("print")["updated_at"] == t


def test_row_shift_between_read_and_write_is_caught(tmp_path):
    """Someone inserts a row above while we save: the locked check refuses, we re-read and retry."""
    emu = ScriptEmulator()
    c = ScriptClient(LINK, session=emu)
    repo = Repository(ScriptSheets(c), ScriptDrive(c), image_cache_dir=str(tmp_path), user_name="bob")
    a1 = repo.create_artwork({"title": "one", "medium": "x"})
    a2 = repo.create_artwork({"title": "two", "medium": "x"})

    real_read = emu.sheets.read_tabs
    shifted = {"done": False}

    def read_then_shift(titles):
        out = real_read(titles)
        if not shifted["done"] and titles == ["Artworks"]:
            shifted["done"] = True  # right after our fresh read, the sheet changes
            data = emu.sheets.data["Artworks"]
            data.insert(1, [""] * len(data[0]))
        return out

    emu.sheets.read_tabs = read_then_shift
    repo.update_artwork(a1, {"title": "ONE"})
    emu.sheets.read_tabs = real_read
    repo.refresh()
    assert repo.get_artwork(a1).title == "ONE" and repo.get_artwork(a2).title == "two"
