# Google Sheet backup of the MIS activity log – setup guide

This copies every line of the MIS activity log (who asked what, what the bot heard in a voice note,
the answer, whether it worked, how long it took) into a Google Sheet that **you own**. It takes about
10 minutes, once. The MIS keeps its own copy on the office computer as well (90 days or more).

Nothing is sent anywhere else. The Sheet only accepts rows that carry your secret.

## What you need
- A Google account (the one that should own the Sheet).
- The office computer with the MIS open (to paste two things at the end).

## Already using the backup? Update the script (version 3) – 2 minutes, once
Version 3 splits **Person** and **Role** into two columns (e.g. Person "Asha Rao", Role "CFO"; the owner is
Person "Owner", Role "Owner"; questions typed on the dashboard show Person "Dashboard (this PC)").
It keeps everything from version 2: separate **Date** (22-Nov-2026) and **Time** (14:05:09) columns, **newest rows
on top**, **Time taken (s)**, and **Rebuild Sheet from MIS log**.
1. Open your backup Sheet > **Extensions > Apps Script**.
2. Select all the code and delete it. Paste the new script (end of this guide, or
   http://127.0.0.1:8766/sheet-guide/script). Put **your existing secret** back on the `const SECRET = '...'` line.
3. Click **Save**.
4. **Deploy > Manage deployments** > pencil (Edit) > Version: **New version** > **Deploy**.
   The URL stays the same – nothing to change in the MIS.
5. Optional: in the MIS open **Owner settings** > **Send test row** – it appears on top with Person and Role.
   (A **Rebuild Sheet from MIS log** is not needed: the script converts the existing rows by itself.)

Until you do this the older script keeps working (one "Person (role)" column). The first time the new script
receives a row it converts the existing sheet by itself: the "Person (role)" column becomes Person + Role
(a version-1 sheet is also converted: Date/Time split, ms to seconds, newest on top). Dates, times and the
order of the rows are not touched.

## Step 1 – Make the Sheet
1. Go to sheets.google.com and create a new blank spreadsheet.
2. Name it, for example, "MIS activity backup".

## Step 2 – Paste the script
1. In that Sheet, click **Extensions > Apps Script**. A new tab opens with a code box.
2. Delete everything in the code box.
3. Copy the whole script at the end of this guide (it is also on the MIS at
   http://127.0.0.1:8766/sheet-guide/script) and paste it into the code box.
4. On the line `const SECRET = 'CHANGE-ME-to-your-own-long-secret';` replace the text between the quotes
   with your own secret – like a long password, at least 12 letters and numbers, e.g. `Mango-River-7392-Kite`.
   Keep the quotes. Write the secret down; you need it in Step 4.
5. Click the **Save** icon (floppy disk).

## Step 3 – Publish it as a web app
1. Click **Deploy > New deployment**.
2. Next to "Select type", click the gear icon and choose **Web app**.
3. Description: "MIS backup". **Execute as: Me**. **Who has access: Anyone**.
   ("Anyone" is needed so the office computer can reach it without signing in; the secret keeps others out.)
4. Click **Deploy**. Google asks you to **Authorize access** – choose your account, click **Advanced >
   Go to (project name)** and **Allow**. This lets the script write into your own Sheet.
5. Copy the **Web app URL**. It looks like `https://script.google.com/macros/s/AKfy…/exec`.

## Step 4 – Tell the MIS
1. On the office computer open **http://127.0.0.1:8766/owner-setup** (Owner settings).
2. Under **Google Sheet backup**: paste the Web app URL, type the same secret, tick **Back up continuously**,
   and click **Save**.
3. Click **Send test row**. Within a few seconds a sheet tab called "MIS activity" appears in your
   spreadsheet with a test line. (You can delete that line.)
4. From now on new activity is copied every minute. Older activity still on the computer is sent too.

## Good to know
- Columns: Date | Time | Person | Role | Company | Channel | Question | Heard (voice) | Answer | OK |
  Time taken (s) | Feedback. Date and time are India time (IST). The newest row is always just under the header.
- **Rebuild Sheet from MIS log** (Owner settings) empties the Sheet's rows and sends the whole MIS log again.
  Use it once after the update, or if the Sheet was edited by hand. If the MIS has already deleted old log
  rows (older than the keep period), those can't be sent again – the MIS warns you and asks a second time.
- If the internet is down, rows wait on the office computer and are sent later (they are marked as sent
  only after Google confirms).
- Very long answers are split across extra cells to the right (Google allows 50,000 characters per cell).
- "Person" and "Role" are the name and note exactly as on the Access page's People tab, e.g. Person
  "Asha Rao", Role "CFO". The owner always shows as Person "Owner", Role "Owner" – never by name.
  Dashboard questions: Person "Dashboard (this PC)". A message from someone not on the People tab:
  "Unknown sender". (With "Hide people's names" ticked in Owner settings, Person shows "(name hidden)".)
- The Activity panel on the Access page shows whether the backup is connected, when it last synced and how
  many rows are waiting.
- To stop: untick **Back up continuously** (or click **Forget address and secret**). To change the
  secret: change it in the script, click **Deploy > Manage deployments > Edit > New version > Deploy**,
  then type the new secret in Owner settings.
- If you edit the script later, always publish a **new version** (Deploy > Manage deployments) – the
  URL stays the same.

## The script, version 3 (copy everything between the lines)

----------------------------------------------------------------
// MIS Tool – activity log backup to this Google Sheet  (script version 3)
// Paste this whole file into Extensions > Apps Script of YOUR Google Sheet (see the guide).
// 1) Change the secret below to your own long password-like text (keep the one you already use).
// 2) Type the SAME text into the MIS (Owner settings > Google Sheet backup > Shared secret).
// Version 3: separate "Person" and "Role" columns. Version 2: separate Date and Time columns, newest rows on
// top, "Time taken (s)", "Rebuild Sheet from MIS log". An older sheet is converted automatically the first time,
// and rows sent by an older MIS are converted too.
const SECRET = 'CHANGE-ME-to-your-own-long-secret';
const SHEET_NAME = 'MIS activity';
const VERSION = 3;
const HEADER = ['Date', 'Time', 'Person', 'Role', 'Company', 'Channel', 'Question', 'Heard (voice)', 'Answer', 'OK', 'Time taken (s)', 'Feedback'];
const V2_HEADER = ['Date', 'Time', 'Person (role)', 'Company', 'Channel', 'Question', 'Heard (voice)', 'Answer', 'OK', 'Time taken (s)', 'Feedback'];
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
    // rows from an older MIS are converted to the current columns
    let rows = data.rows || [];
    const h = data.header || [];
    if (String(h[0]) === 'Time') rows = rows.map(fromOld).map(fromV2);          // version-1 MIS
    else if (String(h[2]) === 'Person (role)') rows = rows.map(fromV2);         // version-2 MIS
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

// header row: create it, or convert an older sheet in place (version 1 -> 2 -> 3)
function migrate(sh) {
  if (sh.getLastRow() === 0) {
    sh.getRange(1, 1, 1, HEADER.length).setValues([HEADER]);
    sh.setFrozenRows(1);
    return;
  }
  if (String(sh.getRange(1, 1).getValue()) === 'Time') {     // version 1: one Time column, ms, oldest first
    const n = sh.getLastRow() - 1;
    const width = Math.max(OLD_HEADER.length, sh.getLastColumn());
    const old = n > 0 ? sh.getRange(2, 1, n, width).getValues() : [];
    const conv = old.map(fromOld).reverse();
    sh.insertColumnAfter(1);
    sh.getRange(1, 1, 1, V2_HEADER.length).setValues([V2_HEADER]);
    if (conv.length) {
      const w = Math.max.apply(null, conv.map(function (r) { return r.length; }));
      const vals = conv.map(function (r) { const x = r.slice(); while (x.length < w) x.push(''); return x; });
      sh.getRange(2, 1, vals.length, w).setValues(vals);
    }
    sh.setFrozenRows(1);
  }
  if (String(sh.getRange(1, 3).getValue()) === 'Person (role)') {   // version 2: split Person and Role
    const n = sh.getLastRow() - 1;
    const who = n > 0 ? sh.getRange(2, 3, n, 1).getValues() : [];
    sh.insertColumnAfter(3);                                       // only columns C:D are rewritten
    sh.getRange(1, 1, 1, HEADER.length).setValues([HEADER]);
    if (n > 0) sh.getRange(2, 3, n, 2).setValues(who.map(function (r) { return splitWho(r[0]); }));
    sh.setFrozenRows(1);
  }
}

// "Name · note" (version 2 label) -> [Person, Role]
function splitWho(v) {
  const s = String(v == null ? '' : v).trim();
  if (s === 'Owner' || /^Owner \(/.test(s)) return ['Owner', 'Owner'];
  const i = s.indexOf(' · ');
  if (i < 0) return [s, ''];
  return [s.slice(0, i).trim(), s.slice(i + 3).trim()];
}

// version-2 row [Date, Time, Person (role), Company, ...] -> version-3 row [Date, Time, Person, Role, Company, ...]
function fromV2(r) {
  return r.slice(0, 2).concat(splitWho(r[2]), r.slice(3));
}

// version-1 row [Time(ISO), Person, Company, Channel, Question, Heard, Answer, OK, ms, Feedback, ...] -> version-2 row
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
----------------------------------------------------------------
