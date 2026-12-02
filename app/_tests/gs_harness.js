// Runs sheet_backup_script.gs against an in-memory fake of Google Sheets (for tests; no Google involved).
// usage: node gs_harness.js <script.gs> <state.json>  ; stdin = POST body ; stdout = reply ; state updated in place
const fs = require('fs'), vm = require('vm');
const [script, statef] = process.argv.slice(2);
let st = fs.existsSync(statef) ? JSON.parse(fs.readFileSync(statef, 'utf8')) : { rows: [], frozen: 0 };
const R = st.rows;
const width = () => Math.max(0, ...R.map(r => { let n = r.length; while (n && (r[n - 1] === '' || r[n - 1] == null)) n--; return n; }));
const lastRow = () => { let n = R.length; while (n && R[n - 1].every(v => v === '' || v == null)) n--; return n; };
function rng(r, c, nr = 1, nc = 1) {
  return {
    setValues(v) { if (v.length !== nr || v.some(x => x.length !== nc)) throw new Error('size mismatch'); for (let i = 0; i < nr; i++) { while (R.length < r + i) R.push([]); const row = R[r + i - 1]; for (let j = 0; j < nc; j++) { while (row.length < c + j) row.push(''); row[c + j - 1] = v[i][j]; } } },
    getValues() { const o = []; for (let i = 0; i < nr; i++) { const row = R[r + i - 1] || []; const x = []; for (let j = 0; j < nc; j++) x.push(row[c + j - 1] ?? ''); o.push(x); } return o; },
    getValue() { return (R[r - 1] || [])[c - 1] ?? ''; },
    clearContent() { for (let i = 0; i < nr; i++) { const row = R[r + i - 1]; if (row) for (let j = 0; j < nc; j++) if (row.length >= c + j) row[c + j - 1] = ''; } },
  };
}
const sheet = {
  getLastRow: lastRow, getLastColumn: width, getRange: rng,
  insertRowsAfter(after, n) { const blank = Array.from({ length: n }, () => []); R.splice(after, 0, ...blank); },
  appendRow(vals) { R.push(vals.slice()); },
  insertColumnAfter(c) { R.forEach(row => { while (row.length < c) row.push(''); row.splice(c, 0, ''); }); },
  deleteRows(r, n) { if (r - 1 + n >= lastRow() && r - 1 <= st.frozen) throw new Error('Sorry, it is not possible to delete all non-frozen rows.'); R.splice(r - 1, n); },
  setFrozenRows(n) { st.frozen = n; },
};
const ctx = {
  SpreadsheetApp: { getActiveSpreadsheet: () => ({ getSheetByName: () => sheet, insertSheet: () => sheet }) },
  LockService: { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) },
  ContentService: { MimeType: { JSON: 'json' }, createTextOutput: t => ({ setMimeType: () => t }) },
  Utilities: { formatDate: d => String(d) }, JSON, Math, String, Number, isFinite, Date,
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(script, 'utf8'), ctx);
const body = fs.readFileSync(0, 'utf8');
const out = vm.runInContext('doPost', ctx)({ postData: { contents: body } });
fs.writeFileSync(statef + ".tmp", JSON.stringify(st)); fs.renameSync(statef + ".tmp", statef);   // atomic: the test reads it meanwhile
process.stdout.write(out);
