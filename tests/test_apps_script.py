"""
Runs the real connector script (apps_script.gs) in headless Chromium,
against small JavaScript stand-ins for Google's SpreadsheetApp, DriveApp,
etc. This checks the script's own logic; Google's real services can only be
tested after deploying it (see SETUP.md).
"""

import base64

import pytest

from artistdb.repository import connector_script

MOCKS = r"""
const _store = { props: {}, locks: 0, items: {}, nextId: 1, protections: [] };
function _id(p) { return p + (_store.nextId++); }

// ---------------- Drive
function _item(id) { const it = _store.items[id]; if (!it) throw new Error('No item with the given ID could be found'); return it; }
function _iter(arr) { let i = 0; return { hasNext: () => i < arr.length, next: () => arr[i++] }; }
function _wrap(it) {
  return {
    getId: () => it.id, getName: () => it.name, isTrashed: () => !!it.trashed,
    getParents: () => _iter(it.parents.map(p => _wrap(_item(p)))),
    getFoldersByName: (n) => _iter(Object.values(_store.items).filter(x => x.folder && x.name === n && x.parents.includes(it.id)).map(_wrap)),
    getFilesByName: (n) => _iter(Object.values(_store.items).filter(x => !x.folder && x.name === n && x.parents.includes(it.id)).map(_wrap)),
    createFolder: (n) => { const f = { id: _id('F'), name: n, folder: true, parents: [it.id] }; _store.items[f.id] = f; return _wrap(f); },
    createFile: (blob) => { const f = { id: _id('D'), name: blob.name, folder: false, parents: [it.id], bytes: blob.bytes, updated: Date.now() }; _store.items[f.id] = f; return _wrap(f); },
    setDescription: (d) => { it.desc = d; },
    getBlob: () => ({ getBytes: () => it.bytes }),
    setContent: (t) => { it.bytes = Array.from(new TextEncoder().encode(t)); it.updated = Date.now() + 1; },
    getLastUpdated: () => new Date(it.updated),
    moveTo: (folder) => { it.parents = [folder.getId()]; },
  };
}
const DriveApp = {
  getFolderById: (id) => { const it = _item(id); if (!it.folder) throw new Error('not a folder'); return _wrap(it); },
  getFileById: (id) => { const it = _item(id); if (it.folder) throw new Error('not a file'); return _wrap(it); },
  getRootFolder: () => _wrap(_item('ROOT')),
};
_store.items['ROOT'] = { id: 'ROOT', name: 'My Drive', folder: true, parents: [] };
_store.items['SHARED'] = { id: 'SHARED', name: 'Artist Database', folder: true, parents: ['ROOT'] };
_store.items['SECRETDOC'] = { id: 'SECRETDOC', name: 'private.txt', folder: false, parents: ['ROOT'], bytes: [104, 105] };
_store.items['SHEET1'] = { id: 'SHEET1', name: 'Archive', folder: false, parents: ['SHARED'] };

// ---------------- Sheets
function _sheet(name, id) {
  const sh = { name, id, data: [], fmt: {}, maxRows: 1000, maxCols: 26, frozen: 0, hidden: false };
  function get(r, c) { return (sh.data[r - 1] || [])[c - 1] ?? ''; }
  function set(r, c, v) {
    while (sh.data.length < r) sh.data.push([]);
    const row = sh.data[r - 1];
    while (row.length < c) row.push('');
    // Like Google: without plain-text format, "2020" becomes a number, "TRUE" a boolean
    if (sh.fmt[r + ',' + c] !== '@' && typeof v === 'string') {
      if (/^-?\d+(\.\d+)?$/.test(v)) v = Number(v); else if (v === 'TRUE') v = true;
    }
    row[c - 1] = v;
  }
  function disp(v) { return v instanceof Date ? v.toISOString().slice(0, 10) : (v === true ? 'TRUE' : String(v)); }
  function range(r, c, nr, nc) {
    if (r + nr - 1 > sh.maxRows || c + nc - 1 > sh.maxCols) throw new Error('Range out of bounds');
    const grid = (f) => Array.from({ length: nr }, (_, i) => Array.from({ length: nc }, (_, j) => f(get(r + i, c + j))));
    return {
      getValues: () => grid(v => v), getDisplayValues: () => grid(disp), getDisplayValue: () => disp(get(r, c)),
      setNumberFormat: function (f) { for (let i = 0; i < nr; i++) for (let j = 0; j < nc; j++) sh.fmt[(r + i) + ',' + (c + j)] = f; return this; },
      setValue: function (v) { set(r, c, v); return this; },
      setValues: function (vs) { vs.forEach((row, i) => row.forEach((v, j) => set(r + i, c + j, v))); return this; },
    };
  }
  return {
    _sh: sh,
    getName: () => sh.name, getSheetId: () => sh.id, hideSheet: () => { sh.hidden = true; },
    getMaxRows: () => sh.maxRows, getMaxColumns: () => sh.maxCols,
    insertRowsAfter: (a, n) => { sh.maxRows += n; }, insertColumnsAfter: (a, n) => { sh.maxCols += n; },
    getLastRow: () => { let n = sh.data.length; while (n && sh.data[n - 1].every(v => v === '')) n--; return n; },
    getDataRange: function () {
      const rows = Math.max(1, this.getLastRow());
      const cols = Math.max(1, ...sh.data.map(r => r.length));
      return range(1, 1, rows, cols);
    },
    getRange: function (r, c, nr, nc) {
      if (typeof r === 'string') return { protect: () => { const p = { range: r, sheet: sh.name, d: '', w: false,
        setDescription(d) { this.d = d; }, setWarningOnly(w) { this.w = w; }, getDescription() { return this.d; } };
        _store.protections.push(p); return p; } };
      return range(r, c, nr || 1, nc || 1);
    },
    setFrozenRows: (n) => { sh.frozen = n; },
  };
}
const _ss = { sheets: [_sheet('Sheet1', 0)] };
const SpreadsheetApp = {
  getActive: () => ({
    getId: () => 'SHEET1', getName: () => 'Archive', getSpreadsheetTimeZone: () => 'Europe/Brussels',
    getSheets: () => _ss.sheets.slice(),
    getSheetByName: (n) => _ss.sheets.find(s => s.getName() === n) || null,
    insertSheet: (n) => { const s = _sheet(n, 100 + _ss.sheets.length); _ss.sheets.push(s); return s; },
    getProtections: () => _store.protections,
  }),
  flush: () => {},
  ProtectionType: { RANGE: 'RANGE' },
};

// ---------------- the rest
const PropertiesService = { getScriptProperties: () => ({
  getProperty: (k) => _store.props[k] ?? null, setProperty: (k, v) => { _store.props[k] = v; } }) };
const LockService = { getScriptLock: () => ({ waitLock: () => { _store.locks++; }, releaseLock: () => {} }) };
const ContentService = { MimeType: { JSON: 'json' },
  createTextOutput: (s) => ({ s, setMimeType: function () { return this; } }) };
const Utilities = {
  base64Decode: (s) => Array.from(atob(s), ch => ch.charCodeAt(0)),
  base64Encode: (bytes) => btoa(String.fromCharCode(...bytes.map(b => b & 255))),
  newBlob: (bytes, mime, name) => ({ bytes, mime, name,
    getDataAsString: () => new TextDecoder().decode(new Uint8Array(bytes.map(b => b & 255))) }),
};
"""


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def gs(browser):
    page = browser.new_page()
    page.set_content("<html><body></body></html>")
    page.add_script_tag(content=MOCKS)
    page.add_script_tag(content=connector_script("s3cret", "Artist Database files"))
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def call(op, key="s3cret", **args):
        assert not errors, errors
        return page.evaluate(
            "([op, args, key]) => JSON.parse(doPost({postData: {contents: JSON.stringify({key, op, args})}}).s)",
            [op, args, key])

    call.page = page
    yield call
    page.close()


def ok(res):
    assert res["ok"], res
    return res["result"]


def test_wrong_key_and_unknown_op(gs):
    assert gs("tabs", key="nope") == {"ok": False, "code": 403, "error": "Wrong key"}
    assert gs("delete_everything")["ok"] is False


def test_tabs_read_write_append(gs):
    ok(gs("add_tab", title="Artworks"))
    gid = ok(gs("add_tab", title="_meta", hidden=True))
    assert set(ok(gs("tabs"))) == {"Sheet1", "Artworks", "_meta"}
    assert gs.page.evaluate("_ss.sheets.find(s => s.getName() === '_meta')._sh.hidden")

    assert ok(gs("read_tabs", titles=["Artworks"])) == {"Artworks": []}
    ok(gs("write_cells", tab="Artworks", cells=[[1, 1, "id"], [1, 2, "year"], [1, 30, "far"]], expect=[]))
    ok(gs("append_rows", tab="Artworks", rows=[["7", "2020"], ["8", "TRUE", "x"]]))
    rows = ok(gs("read_tabs", titles=["Artworks"]))["Artworks"]
    assert rows[0][:2] == ["id", "year"] and rows[0][29] == "far"
    assert rows[1] == ["7", "2020"] and rows[2] == ["8", "TRUE", "x"]
    # stored as text, not converted to numbers/booleans
    assert gs.page.evaluate("typeof _ss.sheets.find(s => s.getName() === 'Artworks')._sh.data[1][1]") == "string"


def test_write_with_expectations_is_all_or_nothing(gs):
    ok(gs("add_tab", title="T"))
    ok(gs("append_rows", tab="T", rows=[["id", "price"], ["A1", "100"]]))
    res = ok(gs("write_cells", tab="T", cells=[[2, 2, "200"]], expect=[[2, 1, "A1"], [2, 2, "999"]]))
    assert res["conflict"] is True
    assert ok(gs("read_tabs", titles=["T"]))["T"][1] == ["A1", "100"]  # nothing written
    res = ok(gs("write_cells", tab="T", cells=[[2, 2, "200"]], expect=[[2, 1, "A1"], [2, 2, "100"]]))
    assert res["conflict"] is False
    assert ok(gs("read_tabs", titles=["T"]))["T"][1] == ["A1", "200"]
    assert gs.page.evaluate("_store.locks") >= 3  # writes ran under the lock


def test_raw_dates_are_iso(gs):
    ok(gs("add_tab", title="Form Responses 1"))
    gs.page.evaluate("""_ss.sheets.find(s => s.getName() === 'Form Responses 1')._sh.data =
        [['Timestamp', 'Artwork'], [new Date(Date.UTC(2026, 11, 2, 11, 0, 0)), 'A1']]""")
    raw = ok(gs("read_tabs", titles=["Form Responses 1"], raw_dates=True))["Form Responses 1"]
    assert raw[1] == ["2026-12-02T11:00:00.000Z", "A1"]


def test_protect_column(gs):
    gid = ok(gs("add_tab", title="Artworks"))
    ok(gs("protect_column", gid=gid, col=1, description="IDs"))
    assert ok(gs("protected_descriptions")) == ["IDs"]
    assert gs.page.evaluate("_store.protections[0].range") == "A:A"
    assert gs.page.evaluate("_store.protections[0].w") is True


def test_drive_folder_files_and_safety(gs):
    root = ok(gs("ensure_app_folder", name="Artist Database files"))
    assert ok(gs("ensure_app_folder", name="Artist Database files")) == root  # only once
    # created next to the Sheet, in the shared folder
    assert gs.page.evaluate(f"_store.items['{root}'].parents") == ["SHARED"]

    images = ok(gs("create_folder", name="images", parent=root))
    assert ok(gs("find", name="images", parent=root, folder=True)) == images
    data = base64.b64encode(bytes(range(256))).decode()
    fid = ok(gs("upload", name="p.png", data=data, mime="image/png", parent=images, props={"artwork_id": "A1"}))
    assert base64.b64decode(ok(gs("download", id=fid))) == bytes(range(256))
    assert ok(gs("find", name="p.png", parent=images, folder=False)) == fid

    t = ok(gs("upload", name="print.html", data=base64.b64encode(b"<p>1</p>").decode(),
              mime="text/html", parent=root, props=None))
    before = ok(gs("modified_time", id=t))
    ok(gs("update_content", id=t, data=base64.b64encode("<p>2 é</p>".encode()).decode(), mime="text/html"))
    assert base64.b64decode(ok(gs("download", id=t))).decode() == "<p>2 é</p>"
    assert ok(gs("modified_time", id=t)) != before

    trash = ok(gs("create_folder", name="_trash", parent=root))
    ok(gs("move", id=fid, new_parent=trash))
    assert ok(gs("find", name="p.png", parent=trash, folder=False)) == fid

    # Nothing outside the app folder can be read, listed or written
    for op, args in [("download", {"id": "SECRETDOC"}), ("find", {"name": "x", "parent": "ROOT", "folder": False}),
                     ("create_folder", {"name": "x", "parent": "SHARED"}), ("move", {"id": "SECRETDOC", "new_parent": root}),
                     ("move", {"id": fid, "new_parent": "ROOT"})]:
        res = gs(op, **args)
        assert res["ok"] is False and "outside" in res["error"], (op, res)


def test_info(gs):
    assert ok(gs("info")) == {"sheet_id": "SHEET1", "name": "Archive", "tz": "Europe/Brussels"}
