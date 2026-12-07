"""
In-memory stand-ins for ScriptSheets / ScriptDrive, behaving like the
Apps Script connector (incl. the check-then-write under a lock).
"""

import itertools
from datetime import datetime, timezone

from artistdb.repository.backends import WriteConflict


class FakeSheets:
    def __init__(self):
        self.data = {}        # title -> list of rows (lists of str)
        self.gids = {}
        self.protected = []   # descriptions
        self.calls = []       # for asserting how many API calls were made
        self._gid = itertools.count(100)
        self.tz = "Europe/Brussels"

    def tabs(self):
        self.calls.append("tabs")
        return dict(self.gids)

    def add_tab(self, title, hidden=False):
        self.calls.append(("add_tab", title))
        self.data[title] = []
        self.gids[title] = next(self._gid)
        return self.gids[title]

    def info(self):
        return {"sheet_id": "FAKESHEET", "name": "Fake", "tz": self.tz}

    def read_tabs(self, titles, raw_dates=False):
        self.calls.append(("read_tabs", tuple(titles)))
        out = {}
        for t in titles:
            rows = [list(r) for r in self.data.get(t, [])]
            # Google drops trailing empty cells and trailing empty rows
            rows = [r[: max([i + 1 for i, c in enumerate(r) if c != ""] or [0])] for r in rows]
            while rows and not rows[-1]:
                rows.pop()
            out[t] = rows
        return out

    def _get(self, tab, r, c):
        rows = self.data[tab]
        return rows[r - 1][c - 1] if r <= len(rows) and c <= len(rows[r - 1]) else ""

    def write_cells(self, tab, cells, expect=None):
        if not cells:
            return
        self.calls.append(("write_cells", tab, len(cells)))
        for r, c, v in expect or []:
            if str(self._get(tab, r, c)).strip() != str(v).strip():
                raise WriteConflict({"row": r, "col": c})
        rows = self.data[tab]
        for r, c, v in cells:
            while len(rows) < r:
                rows.append([])
            row = rows[r - 1]
            while len(row) < c:
                row.append("")
            row[c - 1] = str(v)

    def append_rows(self, tab, rows):
        if not rows:
            return
        self.calls.append(("append_rows", tab, len(rows)))
        existing = self.data[tab]
        while existing and not any(existing[-1]):
            existing.pop()
        existing.extend([str(v) for v in r] for r in rows)

    def protect_column(self, gid, col, description):
        self.calls.append(("protect", description))
        self.protected.append(description)

    def protected_descriptions(self):
        return set(self.protected)

    # --- helpers for tests: simulate a person editing the sheet by hand ---
    def hand_edit(self, tab, row, header, value):
        col = self.data[tab][0].index(header) + 1
        self.write_cells(tab, [(row, col, value)])


class FakeDrive:
    def __init__(self):
        self.files = {}   # id -> dict(name, parent, data, mime, props, modified, folder)
        self._ids = itertools.count(1)

    def _now(self):
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")

    def _new(self, **kw):
        fid = f"drv{next(self._ids)}"
        kw.setdefault("modified", self._now())
        self.files[fid] = kw
        return fid

    def ensure_app_folder(self, name):
        return self.find(name, "root", folder=True) or self.create_folder(name, "root")

    def find(self, name, parent, *, folder=False):
        for fid, f in self.files.items():
            if f["name"] == name and f["parent"] == parent and (not folder or f.get("folder")):
                return fid
        return None

    def create_folder(self, name, parent=None):
        return self._new(name=name, parent=parent or "root", folder=True, data=b"", mime="folder")

    def upload(self, name, data, mime, parent, props=None):
        return self._new(name=name, parent=parent, data=bytes(data), mime=mime, props=props or {})

    def update_content(self, file_id, data, mime):
        f = self.files[file_id]
        f["data"] = bytes(data)
        f["modified"] = self._now()

    def download(self, file_id):
        return self.files[file_id]["data"]

    def modified_time(self, file_id):
        return self.files[file_id]["modified"]

    def move(self, file_id, new_parent):
        self.files[file_id]["parent"] = new_parent
