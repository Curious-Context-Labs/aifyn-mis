# Google Sheet backup of the MIS activity log – setup guide

This copies every line of the MIS activity log (who asked what, what the bot heard in a voice note,
the answer, whether it worked, how long it took) into a Google Sheet that **you own**. It takes about
10 minutes, once. The MIS keeps its own copy on the office computer as well (90 days or more).

Nothing is sent anywhere else. The Sheet only accepts rows that carry your secret.

## What you need
- A Google account (the one that should own the Sheet).
- The office computer with the MIS open (to paste two things at the end).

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
- If the internet is down, rows wait on the office computer and are sent later (they are marked as sent
  only after Google confirms).
- Very long answers are split across extra cells to the right (Google allows 50,000 characters per cell).
- People appear by their role and number (e.g. "CFO (#3)"), not by name, unless you switch names on in
  Owner settings.
- To stop: untick **Back up continuously** (or click **Forget address and secret**). To change the
  secret: change it in the script, click **Deploy > Manage deployments > Edit > New version > Deploy**,
  then type the new secret in Owner settings.
- If you edit the script later, always publish a **new version** (Deploy > Manage deployments) – the
  URL stays the same.

## The script (copy everything between the lines)

----------------------------------------------------------------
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
----------------------------------------------------------------
