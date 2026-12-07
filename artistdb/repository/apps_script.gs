/**
 * Artist Database connector
 * -------------------------
 * Lives inside the shared Google Sheet (Extensions → Apps Script) and is
 * deployed as a Web app. The Artist Database app on each computer sends it
 * small requests ("read these tabs", "write these cells", "upload this
 * image") together with the secret key below.
 *
 * It can only touch:
 *   - this spreadsheet, and
 *   - the "{{FOLDER_NAME}}" folder next to it (and what is inside).
 */

const SECRET = '{{SECRET}}';
const APP_FOLDER_NAME = '{{FOLDER_NAME}}';

// Requests that change something run one at a time (LockService), so two
// computers saving at the same moment cannot overwrite each other.
const WRITE_OPS = ['add_tab', 'write_cells', 'append_rows', 'protect_column', 'ensure_app_folder',
                   'create_folder', 'upload', 'update_content', 'move'];

function doPost(e) {
  let req;
  try {
    req = JSON.parse(e.postData.contents);
  } catch (err) {
    return out_({ ok: false, code: 400, error: 'Bad request' });
  }
  if (!req || req.key !== SECRET) {
    return out_({ ok: false, code: 403, error: 'Wrong key' });
  }
  const fn = OPS[req.op];
  if (!fn) {
    return out_({ ok: false, code: 400, error: 'Unknown operation: ' + req.op });
  }
  let lock = null;
  try {
    if (WRITE_OPS.indexOf(req.op) >= 0) {
      lock = LockService.getScriptLock();
      lock.waitLock(30000);
    }
    const result = fn(req.args || {});
    if (lock) SpreadsheetApp.flush();
    return out_({ ok: true, result: result });
  } catch (err) {
    return out_({ ok: false, code: err.code || 500, error: String((err && err.message) || err) });
  } finally {
    if (lock) lock.releaseLock();
  }
}

function doGet() {
  return out_({ ok: true, result: 'The Artist Database connector is running.' });
}

function out_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

// ------------------------------------------------------------------ sheet

function ss_() {
  return SpreadsheetApp.getActive();
}

function sheet_(title) {
  const s = ss_().getSheetByName(title);
  if (!s) throw new Error('No tab named ' + title);
  return s;
}

/** Same shape as the Sheets API: no trailing empty cells or rows. */
function trim_(rows) {
  const out = rows.map(function (r) {
    let n = r.length;
    while (n > 0 && (r[n - 1] === '' || r[n - 1] === null)) n--;
    return r.slice(0, n).map(function (c) { return c === null ? '' : c; });
  });
  while (out.length && out[out.length - 1].length === 0) out.pop();
  return out;
}

/** Make sure the sheet is big enough for (row, col). */
function ensureSize_(s, row, col) {
  if (row > s.getMaxRows()) s.insertRowsAfter(s.getMaxRows(), row - s.getMaxRows());
  if (col > s.getMaxColumns()) s.insertColumnsAfter(s.getMaxColumns(), col - s.getMaxColumns());
}

function colLetter_(col) {
  let s = '';
  while (col > 0) {
    const m = (col - 1) % 26;
    s = String.fromCharCode(65 + m) + s;
    col = Math.floor((col - 1) / 26);
  }
  return s;
}

const OPS = {
  info: function () {
    const ss = ss_();
    return { sheet_id: ss.getId(), name: ss.getName(), tz: ss.getSpreadsheetTimeZone() };
  },

  tabs: function () {
    const o = {};
    ss_().getSheets().forEach(function (s) { o[s.getName()] = s.getSheetId(); });
    return o;
  },

  timezone: function () {
    return ss_().getSpreadsheetTimeZone();
  },

  add_tab: function (a) {
    let s = ss_().getSheetByName(a.title);
    if (!s) {
      s = ss_().insertSheet(a.title);
      if (a.hidden) s.hideSheet();
    }
    return s.getSheetId();
  },

  /** {titles:[...], raw_dates:bool} -> {title: rows}. Values as shown, or raw with ISO dates. */
  read_tabs: function (a) {
    const o = {};
    a.titles.forEach(function (t) {
      const s = ss_().getSheetByName(t);
      if (!s) { o[t] = []; return; }
      const range = s.getDataRange();
      const values = a.raw_dates
        ? range.getValues().map(function (r) {
            return r.map(function (c) { return c instanceof Date ? c.toISOString() : c; });
          })
        : range.getDisplayValues();
      o[t] = trim_(values);
    });
    return o;
  },

  /**
   * {tab, cells:[[row,col,value]], expect:[[row,col,value]]}
   * Under the lock: first check every `expect` cell still holds the value
   * the app saw (the artwork's ID in that row, the old field values). If
   * anything differs, write nothing and report a conflict.
   * Values are stored as plain text (no auto-conversion to dates/numbers).
   */
  write_cells: function (a) {
    const s = sheet_(a.tab);
    const expect = a.expect || [];
    for (let i = 0; i < expect.length; i++) {
      const e = expect[i];
      const actual = (e[0] <= s.getMaxRows() && e[1] <= s.getMaxColumns())
        ? String(s.getRange(e[0], e[1]).getDisplayValue()).trim() : '';
      if (actual !== String(e[2]).trim()) {
        return { conflict: true, row: e[0], col: e[1], actual: actual };
      }
    }
    a.cells.forEach(function (c) {
      ensureSize_(s, c[0], c[1]);
      s.getRange(c[0], c[1]).setNumberFormat('@').setValue(String(c[2]));
    });
    return { conflict: false };
  },

  /** {tab, rows:[[...]]} appended below the last row, as plain text. */
  append_rows: function (a) {
    const s = sheet_(a.tab);
    if (!a.rows.length) return 0;
    let width = 1;
    a.rows.forEach(function (r) { width = Math.max(width, r.length); });
    const rows = a.rows.map(function (r) {
      const out = r.map(String);
      while (out.length < width) out.push('');
      return out;
    });
    const start = s.getLastRow() + 1;
    ensureSize_(s, start + rows.length - 1, width);
    s.getRange(start, 1, rows.length, width).setNumberFormat('@').setValues(rows);
    return rows.length;
  },

  /** Warning-only protection on a whole column, and freeze the header row. */
  protect_column: function (a) {
    const s = ss_().getSheets().filter(function (x) { return x.getSheetId() === a.gid; })[0];
    if (!s) throw new Error('No tab with id ' + a.gid);
    const L = colLetter_(a.col);
    const p = s.getRange(L + ':' + L).protect();
    p.setDescription(a.description);
    p.setWarningOnly(true);
    s.setFrozenRows(1);
    return true;
  },

  protected_descriptions: function () {
    return ss_().getProtections(SpreadsheetApp.ProtectionType.RANGE).map(function (p) {
      return p.getDescription();
    });
  },

  // ---------------------------------------------------------------- drive

  /** The app's folder, next to this spreadsheet. Created if missing. */
  ensure_app_folder: function () {
    const props = PropertiesService.getScriptProperties();
    const known = props.getProperty('app_folder_id');
    if (known) {
      try {
        const f = DriveApp.getFolderById(known);
        if (!f.isTrashed()) return known;
      } catch (err) { /* deleted: make a new one */ }
    }
    const parents = DriveApp.getFileById(ss_().getId()).getParents();
    const parent = parents.hasNext() ? parents.next() : DriveApp.getRootFolder();
    const existing = parent.getFoldersByName(APP_FOLDER_NAME);
    let folder = null;
    while (existing.hasNext()) {
      const f = existing.next();
      if (!f.isTrashed()) { folder = f; break; }
    }
    if (!folder) folder = parent.createFolder(APP_FOLDER_NAME);
    props.setProperty('app_folder_id', folder.getId());
    return folder.getId();
  },

  find: function (a) {
    const parent = folder_(a.parent);
    const it = a.folder ? parent.getFoldersByName(a.name) : parent.getFilesByName(a.name);
    while (it.hasNext()) {
      const f = it.next();
      if (!f.isTrashed()) return f.getId();
    }
    return null;
  },

  create_folder: function (a) {
    return folder_(a.parent).createFolder(a.name).getId();
  },

  upload: function (a) {
    const blob = Utilities.newBlob(Utilities.base64Decode(a.data), a.mime, a.name);
    const f = folder_(a.parent).createFile(blob);
    if (a.props) f.setDescription(JSON.stringify(a.props));
    return f.getId();
  },

  update_content: function (a) {
    const text = Utilities.newBlob(Utilities.base64Decode(a.data)).getDataAsString('UTF-8');
    file_(a.id).setContent(text);
    return true;
  },

  download: function (a) {
    return Utilities.base64Encode(file_(a.id).getBlob().getBytes());
  },

  modified_time: function (a) {
    return file_(a.id).getLastUpdated().toISOString();
  },

  move: function (a) {
    file_(a.id).moveTo(folder_(a.new_parent));
    return true;
  }
};

// ------------------------------------------------------------------ safety: stay inside the app folder

function appFolderId_() {
  const id = PropertiesService.getScriptProperties().getProperty('app_folder_id');
  if (!id) throw new Error('App folder not set up yet');
  return id;
}

/** True if `item` (a File or Folder) is the app folder or inside it (up to 4 levels). */
function inAppFolder_(item, depth) {
  const root = appFolderId_();
  if (item.getId() === root) return true;
  if (depth > 4) return false;
  const parents = item.getParents();
  while (parents.hasNext()) {
    if (inAppFolder_(parents.next(), depth + 1)) return true;
  }
  return false;
}

function folder_(id) {
  const f = DriveApp.getFolderById(id);
  if (!inAppFolder_(f, 0)) throw denied_();
  return f;
}

function file_(id) {
  const f = DriveApp.getFileById(id);
  if (!inAppFolder_(f, 0)) throw denied_();
  return f;
}

function denied_() {
  const e = new Error('Not allowed: outside the Artist Database folder');
  e.code = 403;
  return e;
}
