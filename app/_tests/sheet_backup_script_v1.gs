// MIS Tool – activity log backup to this Google Sheet.
// Paste this whole file into Extensions > Apps Script of YOUR Google Sheet (see the guide).
// 1) Change the secret below to your own long password-like text.
// 2) Type the SAME text into the MIS (Owner settings > Google Sheet backup > Shared secret).
const SECRET = 'CHANGE-ME-to-your-own-long-secret';
const SHEET_NAME = 'MIS activity';

function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const data = JSON.parse(e.postData.contents);
    if (!data || data.secret !== SECRET) return out({ ok: false, error: 'wrong secret' });
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const sh = ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME);
    if (sh.getLastRow() === 0 && data.header) {
      sh.appendRow(data.header);
      sh.setFrozenRows(1);
    }
    const rows = data.rows || [];
    if (rows.length) {
      const width = Math.max.apply(null, rows.map(function (r) { return r.length; }));
      const vals = rows.map(function (r) {
        const x = r.slice();
        while (x.length < width) x.push('');
        // text that starts with = + - @ is stored as plain text, never as a formula
        return x.map(function (v) { return (typeof v === 'string' && /^[=+\-@]/.test(v)) ? "'" + v : v; });
      });
      sh.getRange(sh.getLastRow() + 1, 1, vals.length, width).setValues(vals);
    }
    return out({ ok: true, added: rows.length });
  } catch (err) {
    return out({ ok: false, error: String(err) });
  } finally {
    lock.releaseLock();
  }
}

function doGet() {
  return out({ ok: true, info: 'MIS backup web app is running' });
}

function out(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}
