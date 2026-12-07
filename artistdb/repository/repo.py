# artistdb/repository/repo.py
"""
The Repository: the only place that reads or writes the shared data.

  Google Sheet (single source of truth)
    Artworks     one row per artwork, found by its `id` column
    LocationLog  append-only history of box locations
    _meta        hidden; IDs of the Drive folders below, the QR form link
    (a tab made by the QR Google Form, if linked: read as extra location history)

  Drive folder "Artist Database files" (next to the Sheet)
    images/  templates/  _trash/

Reads are cached for `cache_seconds`. Writes re-read the sheet, find the row
by ID (people may sort the sheet), write only changed cells, and let the
connector check under a lock that nothing changed in between.
Deleting sets deleted=TRUE; rows are never removed.
"""

import base64
import functools
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from urllib.parse import quote

from ..models import ARTWORK_FIELDS, EDITABLE_FIELDS, LOG_FIELDS, TIME_FORMAT, Artwork, LocationLog, parse_time, truthy
from .backends import StorageError, WriteConflict

ARTWORKS, LOGS, META = "Artworks", "LocationLog", "_meta"
ID_PROTECTION = "Artwork IDs: do not edit (the app finds rows by this ID)"
THUMB = 600            # pixels: pictures in lists and small previews
QR_PLACEHOLDER = "XXXX"  # in the Form's pre-filled link, where the artwork goes
_FILE_ID = re.compile(r"^[A-Za-z0-9_-]{1,200}$")
_ID_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I


class NotFound(Exception):
    pass


class ConflictError(Exception):
    """Someone else changed the same field(s) since the page was loaded."""

    def __init__(self, conflicts: list, current: dict):
        self.conflicts = conflicts  # [{field, was, theirs, mine}]
        self.current = current      # the row as it is in the sheet now
        super().__init__("Changed by someone else: " + ", ".join(c["field"] for c in conflicts))


class TemplateConflict(Exception):
    def __init__(self, updated_at: str):
        self.updated_at = updated_at
        super().__init__("Template saved by someone else in the meantime.")


def now_str() -> str:
    return datetime.now(timezone.utc).strftime(TIME_FORMAT)


def _norm(field: str, value) -> str:
    """Normalise so harmless differences (spaces, 'yes' vs 'TRUE') don't count as changes."""
    v = "" if value is None else str(value).strip()
    if field in ("for_sale", "deleted"):
        return "TRUE" if truthy(v) else "FALSE"
    if field == "images":
        return ",".join(x.strip() for x in v.split(",") if x.strip())
    if field == "status":
        return v.lower()
    return v.replace("\r\n", "\n")


def _num(value) -> float:
    try:
        return float(str(value or 0).replace(",", "."))
    except ValueError:
        return 0.0


def _fmt_num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else repr(float(x))


def _new_id(taken) -> str:
    while True:
        new = "A" + "".join(secrets.choice(_ID_CHARS) for _ in range(5))
        if new not in taken:
            return new


def _shrink(src: str, dst: str, max_side: int):
    """Smaller copy for PDFs (the original stays as it is in Drive)."""
    from PIL import Image
    img = Image.open(src)
    if max(img.size) <= max_side:
        with open(src, "rb") as f, open(dst + ".part", "wb") as out:
            out.write(f.read())
    else:
        keep_png = img.format == "PNG"
        img.thumbnail((max_side, max_side))
        if keep_png:
            img.save(dst + ".part", "PNG")
        else:
            img.convert("RGB").save(dst + ".part", "JPEG", quality=88)
    os.replace(dst + ".part", dst)


def _mime(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


def _to_dicts(rows):
    """Sheet rows -> (headers, [(row number, {header: value})])"""
    if not rows:
        return [], []
    headers = [h.strip() for h in rows[0]]
    return headers, [(i, {h: (r[j] if j < len(r) else "") for j, h in enumerate(headers) if h})
                     for i, r in enumerate(rows[1:], start=2)]


# Recorded in _meta once the full setup has run; then a start needs only one read
_SETUP_KEYS = ("sheet_id", "artworks_gid", "drive_folder_id", "images_folder_id", "templates_folder_id",
               "trash_folder_id")


def _form_columns(headers):
    """Column numbers of a QR form answers tab ({artwork, location, note, email}), or None if it isn't one."""
    find = lambda *words: next((i for i, h in enumerate(headers) if any(w in str(h).lower() for w in words)), None)
    cols = {"artwork": find("artwork", "kunstwerk"), "location": find("location", "locatie", "where", "waar"),
            "note": find("note", "notitie", "opmerking"), "email": find("mail")}
    return cols if cols["artwork"] is not None and cols["location"] is not None else None


def _retry_if_sheet_changed(method):
    """The connector refused the write because the sheet changed meanwhile: re-read and retry."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        for _ in range(3):
            try:
                return method(self, *args, **kwargs)
            except WriteConflict:
                self._invalidate()
        raise StorageError("The sheet kept changing while saving. Please try again.")
    return wrapper


class Repository:
    def __init__(self, sheets, drive, *, image_cache_dir: str, user_name: str = "",
                 cache_seconds: int = 30, drive_folder_name: str = "Artist Database files", sheet_id: str = ""):
        self.sheets, self.drive = sheets, drive
        self.image_cache_dir = image_cache_dir
        os.makedirs(image_cache_dir, exist_ok=True)
        self.user_name = user_name or "unknown"
        self.cache_seconds = cache_seconds
        self.drive_folder_name = drive_folder_name
        self.sheet_id = sheet_id
        self._lock = threading.RLock()
        self._setup_done = False
        self._first_data = None   # the read done by ensure_setup, reused as the first snapshot
        self._snapshot, self._snapshot_at = None, 0.0
        self._gen = 0             # bumped by every write, so an older background read is thrown away
        self._refreshing = False
        self._meta, self._gids = {}, {}
        self._templates = {}     # kind -> (time loaded, data)
        self._templates_loading = set()
        self._template_lock = threading.Lock()
        self._template_ids = {}  # kind -> (json file id, html file id)

    # ------------------------------------------------------------------ setup

    def ensure_setup(self):
        """
        Make sure tabs, headers, ID protection and Drive folders exist. Safe to repeat.
        Normally one read: everything checked before is recorded in _meta. Only a new or
        damaged Sheet needs the full check (about 6 round trips to Google).
        """
        with self._lock:
            if self._setup_done:
                return
            data = self.sheets.read_tabs([ARTWORKS, LOGS, META])
            meta = {r[0]: r[1] for r in data[META][1:] if len(r) >= 2 and r[0]}
            headers_ok = all(data[t] and set(fields) <= set(data[t][0])
                             for t, fields in ((ARTWORKS, ARTWORK_FIELDS), (LOGS, LOG_FIELDS)))
            if headers_ok and all(meta.get(k) for k in _SETUP_KEYS):
                self._meta, self._first_data = meta, data
                self.sheet_id = self.sheet_id or meta["sheet_id"]
                self._gids = {ARTWORKS: int(meta["artworks_gid"])}
                self._setup_done = True
                return
            self._full_setup()

    def _full_setup(self):
        with self._lock:
            self.sheet_id = self.sheet_id or self.sheets.info()["sheet_id"]
            self._gids = self.sheets.tabs()
            for title in (ARTWORKS, LOGS, META):
                if title not in self._gids:
                    self._gids[title] = self.sheets.add_tab(title, hidden=title == META)

            data = self.sheets.read_tabs([ARTWORKS, LOGS, META])
            for tab, fields in ((ARTWORKS, ARTWORK_FIELDS), (LOGS, LOG_FIELDS), (META, ["key", "value"])):
                headers = data[tab][0] if data[tab] else []
                missing = [f for f in fields if f not in headers]
                self.sheets.write_cells(tab, [(1, len(headers) + i + 1, f) for i, f in enumerate(missing)])
                if tab == ARTWORKS and ID_PROTECTION not in self.sheets.protected_descriptions():
                    self.sheets.protect_column(self._gids[ARTWORKS], (headers + missing).index("id") + 1,
                                               ID_PROTECTION)

            self._meta = {r[0]: r[1] for r in data[META][1:] if len(r) >= 2 and r[0]}
            root = self.drive.ensure_app_folder(self.drive_folder_name)
            if self._meta.get("drive_folder_id") != root:
                self._meta = {}
                self._set_meta("drive_folder_id", root)
            for sub in ("images", "templates", "_trash"):
                key = f"{sub.strip('_')}_folder_id"
                if not self._meta.get(key):
                    self._set_meta(key, self.drive.find(sub, root, folder=True) or self.drive.create_folder(sub, root))
            for key, value in (("sheet_id", self.sheet_id), ("artworks_gid", str(self._gids[ARTWORKS]))):
                if self._meta.get(key) != value:
                    self._set_meta(key, value)
            self._setup_done = True

    def _set_meta(self, key, value):
        rows = self.sheets.read_tabs([META])[META]
        row = next((i for i, r in enumerate(rows, start=1) if i > 1 and r and r[0] == key), None)
        if row:
            self.sheets.write_cells(META, [(row, 2, value)])
        else:
            self.sheets.append_rows(META, [[key, value]])
        self._meta[key] = value

    def folder(self, name: str) -> str:
        """Drive folder ID: "images", "templates" or "trash"."""
        self.ensure_setup()
        return self._meta[f"{name}_folder_id"]

    # ------------------------------------------------------------------ reads

    def refresh(self):
        """The Refresh button: forget everything cached."""
        with self._lock:
            self._invalidate()
            self._templates.clear()

    def _invalidate(self):
        """After our own writes (and Refresh): the next read waits for fresh data."""
        self._snapshot = None
        self._gen += 1

    def _load(self):
        """
        The cached Sheet. Older than cache_seconds? Pages still get the cached copy right
        away while a fresh one loads in the background; only the very first load (and the
        one after a save or Refresh) waits.
        """
        with self._lock:
            if self._snapshot:
                if time.time() - self._snapshot_at >= self.cache_seconds and not self._refreshing:
                    self._refreshing = True
                    threading.Thread(target=self._reload_in_background, args=(self._gen,), daemon=True).start()
                return self._snapshot
            gen = self._gen
            snap = self._read_snapshot()
            self._store(snap, gen)
            return snap

    def _reload_in_background(self, gen):
        try:
            snap = self._read_snapshot()
            with self._lock:
                self._store(snap, gen)
        except Exception:
            pass  # keep the cached copy; the next page view tries again
        finally:
            self._refreshing = False

    def _store(self, snap, gen):
        if gen == self._gen:  # nothing was written meanwhile
            self._snapshot, self._snapshot_at = snap, time.time()

    def preload(self):
        """The Sheet, before anyone asks (the app shows a loading screen meanwhile)."""
        self.list_artworks()

    def preload_rest(self):
        """In the background after start: the designs (for PDFs) and any pictures this computer lacks."""
        for kind in ("certificate", "print"):
            try:
                self.get_template(kind)
            except Exception:
                pass
        for artwork in self.list_artworks():
            for file_id in artwork.images:
                try:
                    self.image_sized(file_id, THUMB)  # downloads once, then it's on this computer
                except Exception:
                    pass

    def _read_snapshot(self) -> dict:
        self.ensure_setup()
        data, self._first_data = self._first_data, None
        if not data:
            data = self.sheets.read_tabs([ARTWORKS, LOGS, META])
        self._meta.update({r[0]: r[1] for r in data[META][1:] if len(r) >= 2 and r[0]})
        if self._adopt_rows(_to_dicts(data[ARTWORKS])):
            data[ARTWORKS] = self.sheets.read_tabs([ARTWORKS])[ARTWORKS]
        art_rows, log_rows = _to_dicts(data[ARTWORKS])[1], _to_dicts(data[LOGS])[1]
        ids = [d.get("id", "").strip() for _, d in art_rows]
        return {
            "artworks": {a.id: a for a in (Artwork.from_row(d, row=i) for i, d in art_rows) if a.id},
            "rows_without_id": sum(1 for _, d in art_rows if not d.get("id", "").strip() and any(d.values())),
            "duplicate_ids": sorted({i for i in ids if i and ids.count(i) > 1}),
            "logs": [LocationLog.from_row(d) for _, d in log_rows if d.get("artwork_id", "").strip()],
            "form_logs": None,  # read on first use (only the box and detail pages need them)
            "loaded_at": now_str(),
        }

    def list_artworks(self, status: str = None) -> list:
        arts = [a for a in self._load()["artworks"].values() if not a.deleted and (not status or a.status == status)]
        return sorted(arts, key=lambda a: (a.sort_order, a.created_at or datetime.min), reverse=True)

    def get_artwork(self, artwork_id) -> Artwork:
        a = self._load()["artworks"].get(str(artwork_id))
        if not a or a.deleted:
            raise NotFound(artwork_id)
        return a

    def get_many(self, ids) -> list:
        arts = self._load()["artworks"]
        return [arts[i] for i in map(str, ids) if i in arts and not arts[i].deleted]

    def latest_artwork(self):
        return max(self.list_artworks(), key=lambda a: a.created_at or datetime.min, default=None)

    def rows_without_id(self) -> int:
        return self._load()["rows_without_id"]

    def duplicate_ids(self) -> list:
        """IDs that appear on more than one row (someone copy-pasted a row): those can't be edited."""
        return self._load()["duplicate_ids"]

    def loaded_at(self) -> str:
        return self._load()["loaded_at"]

    def location_logs(self, artwork_id) -> list:
        """Locations logged in the app and through the QR form, newest first."""
        snap = self._load()
        if snap["form_logs"] is None:
            snap["form_logs"] = self._read_form_logs()
        logs = [l for l in snap["logs"] + snap["form_logs"] if l.artwork_id == str(artwork_id)]
        return sorted(logs, key=lambda l: l.changed_at or datetime.min, reverse=True)

    # ------------------------------------------------------------------ QR form

    def qr_form_url(self) -> str:
        """The Google Form's pre-filled link (shared by everyone through the Sheet), or ""."""
        self._load()
        return self._meta.get("qr_form_url", "")

    def set_qr_form_url(self, url: str):
        self.ensure_setup()
        self._set_meta("qr_form_url", url)
        self._form_tab = None
        self._invalidate()

    def qr_url(self, artwork) -> str:
        """Where the QR code on a box label leads: the form with this artwork filled in, else its Sheet row."""
        form = self.qr_form_url()
        if not form:
            return self.sheet_row_url(artwork.id)
        label = f"{artwork.id} – {artwork.title}" if artwork.title else artwork.id
        return form.replace(QR_PLACEHOLDER, quote(label))

    _form_tab = None

    def _read_form_logs(self) -> list:
        """Answers of the QR form, from the tab Google adds when the form is linked to this Sheet."""
        if not self.qr_form_url():
            return []
        try:
            if self._form_tab:
                rows = self.sheets.read_tabs([self._form_tab], raw_dates=True)[self._form_tab]
            else:
                others = [t for t in self.sheets.tabs() if t not in (ARTWORKS, LOGS, META)]
                data = self.sheets.read_tabs(others, raw_dates=True) if others else {}
                self._form_tab, rows = next(((t, r) for t, r in data.items() if r and _form_columns(r[0])),
                                            (None, []))
        except StorageError:
            return []
        cols = _form_columns(rows[0]) if rows else None
        if not cols:
            self._form_tab = None  # renamed or removed: look again next time
            return []
        logs = []
        for i, r in enumerate(rows[1:], start=2):
            cell = lambda key: r[cols[key]].strip() if cols.get(key) is not None and cols[key] < len(r) else ""
            m = re.match(r"\s*([A-Za-z0-9]+)", cell("artwork"))
            artwork_id = m.group(1).upper() if m else ""
            if artwork_id and cell("location"):
                logs.append(LocationLog(log_id=f"F{i}", artwork_id=artwork_id, location=cell("location"),
                                        note=cell("note"), changed_at=parse_time(r[0]),
                                        changed_by=cell("email") or "QR form"))
        return logs

    def current_location(self, artwork_id):
        return next(iter(self.location_logs(artwork_id)), None)

    def sheet_row_url(self, artwork_id) -> str:
        """Link to the artwork's row in the Sheet (as of the last read)."""
        a = self._load()["artworks"].get(str(artwork_id))
        return (f"https://docs.google.com/spreadsheets/d/{self.sheet_id}/edit"
                f"#gid={self._gids.get(ARTWORKS, 0)}&range=A{a.row if a else 1}")

    # ------------------------------------------------------------------ writes

    def _fresh(self):
        """The Artworks tab as it is right now (no cache)."""
        self.ensure_setup()
        fresh = _to_dicts(self.sheets.read_tabs([ARTWORKS])[ARTWORKS])
        if self._restore_headers(ARTWORKS, ARTWORK_FIELDS, fresh[0]):
            fresh = _to_dicts(self.sheets.read_tabs([ARTWORKS])[ARTWORKS])
        return fresh

    def _restore_headers(self, tab, fields, headers) -> bool:
        """Someone renamed or deleted a header: add the missing column back at the end."""
        missing = [f for f in fields if f not in headers]
        self.sheets.write_cells(tab, [(1, len(headers) + k + 1, f) for k, f in enumerate(missing)])
        return bool(missing)

    def _adopt_rows(self, fresh) -> bool:
        """Rows typed straight into the Sheet (no ID yet) get an ID, so the app shows them."""
        headers, rows = fresh
        new = [(i, d) for i, d in rows if not d.get("id", "").strip() and any(v.strip() for v in d.values())]
        if not new or self._restore_headers(ARTWORKS, ARTWORK_FIELDS, headers):
            return False  # headers fixed first; rows get adopted on the next load
        top = max((_num(d.get("sort_order")) for _, d in rows), default=0)
        taken = {d.get("id", "").strip() for _, d in rows}
        cells, expect = [], []
        for k, (i, d) in enumerate(new, start=1):
            aid = _new_id(taken)
            taken.add(aid)
            fill = {"id": aid, "sort_order": _fmt_num(top + k), "created_at": now_str(), "deleted": "FALSE",
                    "status": "working", "updated_at": now_str(), "updated_by": self.user_name}
            cells += [self._cell(headers, i, f, v) for f, v in fill.items()
                      if f in ("id", "updated_at", "updated_by") or not d.get(f, "").strip()]
            expect += [self._cell(headers, i, f, d.get(f, "")) for f in ("id", "title")]
        try:
            self.sheets.write_cells(ARTWORKS, cells, expect=expect)
        except WriteConflict:
            return False  # someone is editing right now; try again next load
        return True

    @staticmethod
    def _find_row(artwork_id, fresh):
        headers, rows = fresh
        matches = [(i, d) for i, d in rows if d.get("id", "").strip() == str(artwork_id)]
        if len(matches) != 1:
            # 0: gone. 2+: someone copy-pasted a row; refuse to guess which one.
            raise NotFound(artwork_id if not matches else f"{artwork_id} (appears {len(matches)} times in the sheet)")
        return matches[0]

    @staticmethod
    def _cell(headers, row, field, value):
        return (row, headers.index(field) + 1, value)

    def _stamp(self, headers, row):
        return [self._cell(headers, row, "updated_at", now_str()),
                self._cell(headers, row, "updated_by", self.user_name)]

    def _expect(self, headers, row, current, *fields):
        """Cells that must still hold what we read (checked by the connector under its lock)."""
        return [self._cell(headers, row, f, current.get(f, "")) for f in ("id",) + fields]

    def new_artwork_id(self) -> str:
        return _new_id({d.get("id", "").strip() for _, d in self._fresh()[1]})

    def create_artwork(self, values: dict, *, artwork_id: str = None, sort_order: float = None) -> str:
        """Append a row. New artworks go to the top of the list unless sort_order is given."""
        with self._lock:
            headers, rows = self._fresh()
            artwork_id = artwork_id or self.new_artwork_id()
            if sort_order is None:
                sort_order = max((_num(d.get("sort_order")) for _, d in rows), default=0) + 1
            record = {f: _norm(f, values.get(f, "")) for f in EDITABLE_FIELDS}
            record.update(id=artwork_id, sort_order=_fmt_num(sort_order), created_at=now_str(), deleted="FALSE",
                          updated_at=now_str(), updated_by=self.user_name)
            self.sheets.append_rows(ARTWORKS, [[record.get(h, "") for h in headers]])
            self._invalidate()
            return artwork_id

    @_retry_if_sheet_changed
    def update_artwork(self, artwork_id, changes: dict, base: dict = None, force: bool = False) -> int:
        """
        changes: {field: value} as entered; base: the values when the edit page was opened.
        Writes only what differs from the sheet. If someone else changed a field
        the person also changed, raise ConflictError (unless force).
        """
        with self._lock:
            fresh = self._fresh()
            headers = fresh[0]
            row, current = self._find_row(artwork_id, fresh)
            if truthy(current.get("deleted")):
                raise NotFound(artwork_id)
            conflicts, fields = [], []
            for field in EDITABLE_FIELDS:
                if field not in changes:
                    continue
                mine, theirs = _norm(field, changes[field]), _norm(field, current.get(field))
                was = _norm(field, base[field]) if base and field in base else theirs
                if mine == theirs or (theirs != was and mine == was):
                    continue  # nothing to do, or only the other person changed it
                if theirs != was and not force:
                    conflicts.append({"field": field, "was": was, "theirs": theirs, "mine": mine})
                else:
                    fields.append(field)
            if conflicts:
                raise ConflictError(conflicts, current)
            if fields:
                cells = [self._cell(headers, row, f, _norm(f, changes[f])) for f in fields]
                self.sheets.write_cells(ARTWORKS, cells + self._stamp(headers, row),
                                        expect=self._expect(headers, row, current, *fields))
                self._invalidate()
            return len(fields)

    @_retry_if_sheet_changed
    def delete_artwork(self, artwork_id):
        """Soft delete: the row stays, with deleted=TRUE."""
        with self._lock:
            fresh = self._fresh()
            headers = fresh[0]
            row, current = self._find_row(artwork_id, fresh)
            self.sheets.write_cells(ARTWORKS, [self._cell(headers, row, "deleted", "TRUE")] + self._stamp(headers, row),
                                    expect=self._expect(headers, row, current))
            self._invalidate()

    @_retry_if_sheet_changed
    def bulk_update(self, ids, field: str, value: str):
        """Set one field on many artworks in one write. Sold artworks are skipped."""
        with self._lock:
            fresh = self._fresh()
            headers = fresh[0]
            cells, expect, updated, skipped = [], [], 0, 0
            for aid in ids:
                try:
                    row, current = self._find_row(aid, fresh)
                except NotFound:
                    continue
                if truthy(current.get("deleted")):
                    continue
                if _norm("status", current.get("status")) == "sold":
                    skipped += 1
                    continue
                cells += [self._cell(headers, row, field, _norm(field, value))] + self._stamp(headers, row)
                expect += self._expect(headers, row, current, "status")
                updated += 1
            self.sheets.write_cells(ARTWORKS, cells, expect=expect)
            self._invalidate()
            return updated, skipped

    @_retry_if_sheet_changed
    def move_artwork(self, artwork_id, above_id=None, below_id=None) -> int:
        """
        Drag and drop: put the artwork between above_id and below_id (as shown,
        highest sort_order first). Writes one cell, unless the neighbours share
        a sort_order: then the whole order column is renumbered.
        """
        with self._lock:
            fresh = self._fresh()
            headers, rows = fresh
            live = [(i, d) for i, d in rows if d.get("id", "").strip() and not truthy(d.get("deleted"))]
            order = {d["id"].strip(): _num(d.get("sort_order")) for _, d in live}
            hi, lo = order.get(str(above_id)), order.get(str(below_id))
            if hi is None and lo is None:
                return 0
            new = lo + 1 if hi is None else hi - 1 if lo is None else (hi + lo) / 2
            if (hi is None or new < hi) and (lo is None or new > lo):
                row, current = self._find_row(artwork_id, fresh)
                expect = self._expect(headers, row, current)
                for nid in filter(None, (above_id, below_id)):
                    expect += self._expect(headers, *self._find_row(nid, fresh), "sort_order")
                cells = [self._cell(headers, row, "sort_order", _fmt_num(new))]
            else:
                ids = [d["id"].strip() for _, d in sorted(live, key=lambda x: _num(x[1].get("sort_order")), reverse=True)]
                ids.remove(str(artwork_id))
                pos = ids.index(str(above_id)) + 1 if above_id in ids else ids.index(str(below_id)) if below_id in ids else 0
                ids.insert(pos, str(artwork_id))
                row_of = {d["id"].strip(): (i, d) for i, d in live}
                cells = [self._cell(headers, row_of[a][0], "sort_order", str(len(ids) - k)) for k, a in enumerate(ids)]
                expect = [e for i, d in live for e in self._expect(headers, i, d, "sort_order")]
            self.sheets.write_cells(ARTWORKS, cells, expect=expect)
            self._invalidate()
            return len(cells)

    def add_location(self, artwork_id, location: str, note: str = "", changed_at: str = None):
        self.ensure_setup()
        headers = (self.sheets.read_tabs([LOGS])[LOGS] or [[]])[0]
        if self._restore_headers(LOGS, LOG_FIELDS, headers):
            headers = self.sheets.read_tabs([LOGS])[LOGS][0]
        record = {"log_id": "L" + secrets.token_hex(5), "artwork_id": str(artwork_id), "location": location,
                  "note": note, "changed_at": changed_at or now_str(), "changed_by": self.user_name}
        self.sheets.append_rows(LOGS, [[record.get(h, "") for h in headers]])
        self._invalidate()

    # ------------------------------------------------------------------ images

    def _cache_path(self, file_id: str) -> str:
        if not _FILE_ID.match(file_id or ""):
            raise NotFound(file_id)
        return os.path.join(self.image_cache_dir, file_id)

    def upload_image(self, artwork_id, filename: str, data: bytes) -> str:
        fid = self.drive.upload(f"{artwork_id}_{filename}", data, _mime(data), self.folder("images"),
                                {"artwork_id": str(artwork_id)})
        with open(self._cache_path(fid), "wb") as f:
            f.write(data)
        return fid

    def image_path(self, file_id: str) -> str:
        """Local copy of a Drive image (downloaded once, then cached)."""
        path = self._cache_path(file_id)
        if not os.path.isfile(path):
            with open(path + ".part", "wb") as f:
                f.write(self.drive.download(file_id))
            os.replace(path + ".part", path)
        return path

    def image_mime(self, file_id: str) -> str:
        with open(self.image_path(file_id), "rb") as f:
            return _mime(f.read(8))

    def image_sized(self, file_id: str, max_side: int) -> str:
        """Local copy of the picture at most max_side pixels wide/high (made once, then kept)."""
        path = self.image_path(file_id)
        small = f"{path}.{max_side}"
        if not os.path.isfile(small):
            _shrink(path, small, max_side)
        return small

    def image_data_uri(self, file_id: str, max_side: int = 2000) -> str:
        """The picture, at most max_side pixels (plenty for A4 print), ready to put in a PDF page."""
        if not file_id:
            return ""
        try:
            with open(self.image_sized(file_id, max_side), "rb") as f:
                data = f.read()
        except Exception:
            return ""
        return f"data:{_mime(data)};base64,{base64.b64encode(data).decode()}"

    def trash_image(self, file_id: str):
        """Move to the _trash folder (recoverable)."""
        try:
            self.drive.move(file_id, self.folder("trash"))
        except Exception:
            pass

    # ------------------------------------------------------------------ templates (certificate / print)

    def _template_files(self, kind: str):
        """(json file ID, html file ID) of a saved design; remembered in _meta so we rarely have to search."""
        if not self._template_ids.get(kind):
            self.ensure_setup()  # reads _meta
            known = self._meta.get(f"{kind}_template_files", "").split(",")
            if len(known) == 2 and all(known):
                self._template_ids[kind] = tuple(known)
            else:
                folder = self.folder("templates")
                ids = (self.drive.find(f"{kind}.json", folder), self.drive.find(f"{kind}.html", folder))
                if not all(ids):
                    return ids
                self._remember_template_files(kind, ids)
        return self._template_ids[kind]

    def _remember_template_files(self, kind, ids):
        self._template_ids[kind] = tuple(ids)
        if self._meta.get(f"{kind}_template_files") != ",".join(ids):
            self._set_meta(f"{kind}_template_files", ",".join(ids))

    def get_template(self, kind: str) -> dict:
        """
        {design_json, html, updated_at}, all None if nothing saved yet.
        Like the Sheet: an older copy is used right away while a fresh one loads in the background.
        """
        with self._lock:
            hit = self._templates.get(kind)
            if hit:
                if time.time() - hit[0] >= self.cache_seconds and kind not in self._templates_loading:
                    self._templates_loading.add(kind)
                    threading.Thread(target=self._reload_template, args=(kind,), daemon=True).start()
                return hit[1]
        # First time: download, without holding up the rest of the app (artwork list, ...)
        with self._template_lock:
            hit = self._templates.get(kind)
            if hit:
                return hit[1]
            out = self._download_template(kind)
            with self._lock:
                self._templates[kind] = (time.time(), out)
            return out

    def _download_template(self, kind: str, retry: bool = True) -> dict:
        json_id, html_id = self._template_files(kind)
        if not json_id:
            return {"design_json": None, "html": None, "updated_at": None}
        try:
            return {"design_json": self.drive.download(json_id).decode(),
                    "html": self.drive.download(html_id).decode() if html_id else None,
                    "updated_at": self.drive.modified_time(json_id)}
        except StorageError:
            if not retry:
                raise
            # The remembered files are gone (replaced by hand?): search the folder again
            self._template_ids.pop(kind, None)
            self._meta.pop(f"{kind}_template_files", None)
            return self._download_template(kind, retry=False)

    def _reload_template(self, kind: str):
        try:
            before = self._templates.get(kind)
            out = self._download_template(kind)
            with self._lock:
                if self._templates.get(kind) is before:  # not saved by us meanwhile
                    self._templates[kind] = (time.time(), out)
        except Exception:
            pass
        finally:
            self._templates_loading.discard(kind)

    def save_template(self, kind: str, design_json: str, html: str, base_updated_at: str = None,
                      force: bool = False) -> str:
        """Save both files; TemplateConflict if someone saved since base_updated_at. Returns new updated_at."""
        with self._lock:
            json_id, html_id = self._template_files(kind)
            folder = self.folder("templates")
            if json_id:
                current = self.drive.modified_time(json_id)
                if base_updated_at and current != base_updated_at and not force:
                    raise TemplateConflict(current)
                self.drive.update_content(json_id, design_json.encode(), "application/json")
            else:
                json_id = self.drive.upload(f"{kind}.json", design_json.encode(), "application/json", folder)
            if html_id:
                self.drive.update_content(html_id, html.encode(), "text/html")
            else:
                html_id = self.drive.upload(f"{kind}.html", html.encode(), "text/html", folder)
            self._remember_template_files(kind, (json_id, html_id))
            updated_at = self.drive.modified_time(json_id)
            self._templates[kind] = (time.time(), {"design_json": design_json, "html": html, "updated_at": updated_at})
            return updated_at
