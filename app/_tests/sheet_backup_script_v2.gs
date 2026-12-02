// MIS Tool – activity log backup to this Google Sheet  (script version 2)
// Paste this whole file into Extensions > Apps Script of YOUR Google Sheet (see the guide).
// 1) Change the secret below to your own long password-like text (keep the one you already use).
// 2) Type the SAME text into the MIS (Owner settings > Google Sheet backup > Shared secret).
// Version 2: separate Date and Time columns, newest rows on top, "Time taken (s)", and "Rebuild Sheet
// from MIS log". An old sheet (single Time column, ms) is converted automatically the first time.
const SECRET = 'CHANGE-ME-to-your-own-long-secret';
const SHEET_NAME = 'MIS activity';
const VERSION = 2;
const HEADER = ['Date', 'Time', 'Person (role)', 'Company', 'Channel', 'Question', 'Heard (voice)', 'Answer', 'OK', 'Time taken (s)', 'Feedback'];
const OLD_HEADER = ['Time', 'Person (role)', 'Company', 'Channel', 'Question', 'Heard (voice)', 'Answer', 'OK', 'ms', 'Feedback'];
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const data = JSON.parse(e.postData.contents);
    if (!data || data.secret !== SECRET) return out({ ok: false, error: 'wrong secret' });
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const sh = ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME);
    migrate(sh);
    const action = data.action || 'add';
    if (action === 'ping') return out({ ok: true, version: VERSION, rows: Math.max(0, sh.getLastRow() - 1) });
    if (action === 'rebuild' && data.part === 1 && sh.getLastRow() > 1) {
      // remove the data rows (the header stays). Google does not allow deleting every non-frozen row,
      // so one row is kept and emptied.
      const n = sh.getLastRow() - 1;
      if (n > 1) sh.deleteRows(3, n - 1);
      sh.getRange(2, 1, 1, Math.max(1, sh.getLastColumn())).clearContent();
    }
    // rows from an older MIS (single Time column, ms) are converted to the new columns
    let rows = data.rows || [];
    if (data.header && String(data.header[0]) === 'Time') rows = rows.map(fromOld);
    if (rows.length) {
      const width = Math.max(HEADER.length, Math.max.apply(null, rows.map(function (r) { return r.length; })));
      const vals = rows.map(function (r) {
        const x = r.slice();
        while (x.length < width) x.push('');
        // text that starts with = + - @ is stored as plain text, never as a formula
        return x.map(function (v) { return (typeof v === 'string' && /^[=+\-@]/.test(v)) ? "'" + v : v; });
      }).reverse();                                    // newest first
      sh.insertRowsAfter(1, vals.length);              // newest rows go right under the header
      sh.getRange(2, 1, vals.length, width).setValues(vals);
    }
    return out({ ok: true, added: rows.length, version: VERSION });
  } catch (err) {
    return out({ ok: false, error: String(err) });
  } finally {
    lock.releaseLock();
  }
}

// header row: create it, or convert a version-1 sheet (Time | ... | ms | Feedback) in place
function migrate(sh) {
  if (sh.getLastRow() === 0) {
    sh.getRange(1, 1, 1, HEADER.length).setValues([HEADER]);
    sh.setFrozenRows(1);
    return;
  }
  const first = String(sh.getRange(1, 1).getValue());
  if (first !== 'Time') return;                        // already version 2
  const n = sh.getLastRow() - 1;
  const width = Math.max(OLD_HEADER.length, sh.getLastColumn());
  const old = n > 0 ? sh.getRange(2, 1, n, width).getValues() : [];
  const conv = old.map(fromOld).reverse();             // old sheets were oldest-first: put newest on top
  sh.insertColumnAfter(1);
  sh.getRange(1, 1, 1, HEADER.length).setValues([HEADER]);
  if (conv.length) {
    const w = Math.max.apply(null, conv.map(function (r) { return r.length; }));
    const vals = conv.map(function (r) { const x = r.slice(); while (x.length < w) x.push(''); return x; });
    sh.getRange(2, 1, vals.length, w).setValues(vals);
  }
  sh.setFrozenRows(1);
}

// version-1 row [Time(ISO), Person, Company, Channel, Question, Heard, Answer, OK, ms, Feedback, ...]
function fromOld(r) {
  const t = r[0];
  let d = '', tm = '';
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2}:\d{2})/.exec(String(t));
  if (m) { d = m[3] + '-' + MON[+m[2] - 1] + '-' + m[1]; tm = m[4]; }
  else if (t instanceof Date) {
    d = Utilities.formatDate(t, 'Asia/Kolkata', 'dd-MMM-yyyy'); tm = Utilities.formatDate(t, 'Asia/Kolkata', 'HH:mm:ss');
  } else { d = String(t); }
  const ms = Number(r[8]);
  const secs = isFinite(ms) && r[8] !== '' ? Math.round(ms / 100) / 10 : r[8];
  return [d, tm].concat(r.slice(1, 8), [secs], r.slice(9));
}

function doGet() {
  return out({ ok: true, version: VERSION, info: 'MIS backup web app is running' });
}

function out(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}
