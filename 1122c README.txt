MIS update 1122c - amounts in words (crore / lakh, never "Cr"), unit once in tight spots; Google Sheet backup v2
================================================================================================================

Needs: deploy_1122b_activity installed (this zip is built on top of it). Do NOT unzip over an older version.

Install (MIS app folder, e.g. C:\MIS\app):
 1. Close the MIS window.
 2. Make a backup folder  app\_backup\before_1122c  and copy into it these existing files (if present):
      mis_engine.py  ratios.py  qa3.py  telegram_bot.py  access.py  ops.py  mis.py
      mis_dashboard_v2.html  mis_dashboard.html  mis_dashboard_classic.html  owner_setup.html
      sheet_backup_script.gs  SHEET_BACKUP_GUIDE.md
      _tests\test_night.py  _tests\test_telegram.py  _tests\test_v2_consistency.py
 3. Copy everything inside this zip's  app\  folder over the app folder (overwrite).
 4. Start the MIS again (OPEN MIS.bat). RESTART IS NEEDED. Then Ctrl+F5 once in the browser.
 5. Google Sheet: update the Apps Script once (steps below). Until you do, backup keeps working the old way.

Undo: close the MIS, copy the files back from app\_backup\before_1122c, start again
(_tests\gs_harness.js and _tests\sheet_backup_script_v1.gs are new test files; they can stay or be deleted).

Database changes: NONE. data\owner_settings.json may get "pruned_total" (count of log rows already removed by
the keep-period clean-up; used to warn before a Sheet rebuild) and the sheet "script_version".

Update the Google Sheet script (2 minutes, once)
 1. Open the backup Sheet > Extensions > Apps Script.
 2. Select all the code, delete it, paste the new script (app\sheet_backup_script.gs, or
    http://127.0.0.1:8766/sheet-guide/script). Put YOUR existing secret back on the  const SECRET = '...'  line.
 3. Save.
 4. Deploy > Manage deployments > pencil (Edit) > Version: New version > Deploy.
    The URL stays the same - nothing to change in the MIS.
 5. MIS > Owner settings > "Rebuild Sheet from MIS log" (confirm) once.

What changes
 1. Amounts are always written in words: "₹10.08 crore", "₹3.84 lakh", "₹45,000" (Indian grouping).
    "Cr" (reads as credit), "L", "Lac" and "K" are no longer used anywhere: Telegram replies, briefs, voice-reply
    text, dashboard answers, tiles, tables, charts (also the Telegram chart pictures), Sheet / activity previews,
    the original dashboard and the classic page. Debit / credit are written out ("₹2.10 lakh credit").
    One central formatter (mis_engine.inr in Python, inr() in the pages). Figures themselves are unchanged.
 2. Tight spots carry the unit once, in the heading: KPI tiles "Cash & bank (₹ crore)  19.24",
    table columns "Closing (₹ crore)", lists "Amounts in ₹ lakh", charts "₹ in crore" at the top left.
    One unit per tile / table column / list / chart: crore when the largest figure is >= 1 crore, else lakh,
    else plain rupees. Never two units in one column. Hover a number to see the full amount.
    Statements and the cash forecast table now switch to crore from 1 crore (was 100 crore).
 3. Telegram: with many companies the per-company lists shorten (5 -> 4 -> 3 rows) so the reply stays one
    message; chart bars below 0.1 of the unit show 2 decimals instead of "0.0".
 4. Google Sheet backup v2: separate Date (22-Nov-2026) and Time (14:05:09, IST) columns, newest row on top
    (just under the header), "Time taken (s)" in seconds instead of ms.
    New owner button "Rebuild Sheet from MIS log" (Owner settings, asks to confirm; POST /api/owner/sheet-rebuild):
    empties the Sheet's rows and sends the whole MIS log again with today's labels (People-tab names, "Owner"),
    oldest first in batches so the newest ends up on top. Refused (with a message) while the old script is still
    deployed. If old log rows were already removed on this computer it warns and asks a second time.
    The new script converts an old sheet by itself on the first row it receives (Date/Time split, ms -> seconds,
    newest on top) and still accepts rows from an older MIS.
