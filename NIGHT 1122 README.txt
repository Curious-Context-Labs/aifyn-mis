MIS update 1122_night - Telegram fixes, activity log + Google Sheet backup, daily brief, owner admin + licence, Remove company
============================================================================================================================

Needs: deploy_1121_v2fix already installed (this zip is built on top of it).

Install (MIS app folder, e.g. C:\MIS\app):
 1. Close the MIS window.
 2. Make a backup folder  app\_backup\before_1122_night  and copy into it these existing files:
      mis.py  qa3.py  telegram_bot.py  access.py  warehouse.py  tally_sync.py
      access.html  companies.html  telegram_setup.html  mis_dashboard.html  mis_dashboard_v2.html
      _tests\mock_telegram.py
    and ALSO a copy of  app\data\access.db  (the activity log / people database).
    New files (nothing to back up; delete them on undo): ops.py  owner_setup.html  SHEET_BACKUP_GUIDE.md
      sheet_backup_script.gs  _tests\test_night.py
 3. Copy everything inside this zip's  app\  folder over the app folder (overwrite).
 4. Optional: check MD5s (MD5.txt):  certutil -hashfile ops.py MD5
 5. Start the MIS again (OPEN MIS.bat). RESTART IS NEEDED. Then Ctrl+F5 once in the browser.

Undo: close the MIS, copy the files (and data\access.db) back from app\_backup\before_1122_night,
delete the 5 new files, start again. (The extra columns in access.db are harmless to the old version.)

Database changes (automatic on start-up, non-destructive - columns are only ADDED, nothing dropped or rewritten):
 - data\access.db, table audit: new columns answer, heard, chart, mode, feedback, role, synced
   (+ indexes ix_audit_ts, ix_audit_synced). Old rows keep everything; new columns are empty for them.
 - data\access.db, table tg_users: new columns username, first_name, brief.
 - data\mis_warehouse.db: no schema change. A kv row "excluded_companies" is written only when a company is
   removed with "Remove and stop syncing".
 - New settings file data\owner_settings.json (created the first time something is saved on Owner settings).
 - Activity log retention: rows older than 90 days (configurable, minimum 90) are removed ONLY after they have
   been copied to the Google Sheet. Without a Sheet, nothing is ever deleted.

What changes
 1. Telegram cash flow: horizontal waterfall chart (labels never overlap), full row labels, opening/closing are
    CASH & BANK; the change in CC/OD is its own line ("CC / OD drawn"), CC/OD used shown separately, never netted.
 2. "Net profit after stock" with no stock entered: says which date has no closing stock, that the figure is before
    stock, where to enter it, and offers the latest FY that has stock at both ends as a button. Month labels no
    longer cut off under charts.
 3. Access page People: status from the Telegram link ("Connected on Telegram", last seen), Telegram @username/ID
    column, share message = bot link + /code. WhatsApp wording removed.
 4. (t206 v2 fixes, deploy_1121_v2fix) checked intact - unchanged by this zip except the Access tooltip.
 5. Telegram reply flood: button taps are ticked at once (a separate worker answers), the same question/button
    from the same person within 30 s (or while it is being answered) is answered once (voice notes: only while
    the same question is still being answered); the "too many questions"
    message is sent once per 10-minute window, then the bot stays quiet.
 6. Access page: "Telegram connection" panel (running/@bot, last poll, handled, voice, links). WhatsApp moved into
    a collapsed "WhatsApp (later, optional)" section.
 7. Activity log: last 6 hours + "Load older"; full question, voice transcript, full reply, chart sent, ok, time,
    text/voice, for Telegram AND the dashboard Ask bar. People shown by role (e.g. "CFO (#3)"), not name.
    Google Sheet backup via your own Apps Script web app (Owner settings page; see SHEET_BACKUP_GUIDE.md).
 8. Telegram daily brief (morning ~9:00 = yesterday, evening ~19:00 = today), one block per company, one line per
    figure, CC/OD on its own line; note when Tally was last updated before today. /brief on|off|morning|evening|both.
 9. Owner-only Telegram admin (owner Telegram id set on Owner settings): /admin /people /colist /add /assign
    /unassign /remove /status /licence on|off|until YYYY-MM-DD /removecompany. All written to the activity log.
    Licence off: bot replies "service paused, contact administrator", dashboard pages show a notice. No data deleted.
10. Companies page "Remove company" (type the exact Tally name): MIS copy only, Tally never touched, database backup
    app\_backup\db_before_remove_<company>_<time>.db first, taken off every person's access list,
    "Remove and stop syncing" or "Remove data only". Same from Telegram: /removecompany <no.>.

New pages: /owner-setup (Owner settings), /sheet-guide (guide), /sheet-guide/script (the Apps Script).
Original dashboard (/): only the Access button tooltip text changed ("Telegram" instead of "WhatsApp").
