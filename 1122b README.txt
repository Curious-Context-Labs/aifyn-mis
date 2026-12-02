MIS update 1122b - Activity log (names, answers, Sheet status), dashboard links -> new MIS, one date rule for every answer
=========================================================================================================================

Needs: deploy_1122_night already installed (this zip is built on top of it).

Install (MIS app folder, e.g. C:\MIS\app):
 1. Close the MIS window.
 2. Make a backup folder  app\_backup\before_1122b  and copy into it these existing files:
      mis.py  qa3.py  v2api.py  ops.py  access.py  telegram_bot.py  access.html  companies.html
      owner_setup.html  telegram_setup.html  mis_dashboard_v2.html  SHEET_BACKUP_GUIDE.md  _tests\test_night.py
 3. Copy everything inside this zip's  app\  folder over the app folder (overwrite).
 4. Start the MIS again (OPEN MIS.bat). RESTART IS NEEDED. Then Ctrl+F5 once in the browser.

Undo: close the MIS, copy the 13 files back from app\_backup\before_1122b, start again.

Database changes: NONE (no new tables or columns). data\owner_settings.json gets two harmless keys:
 "hide_names" (default off) and sheet "last_ok" (time of the last successful Sheet backup, so the
 Activity panel can show it after a restart). The old "log_names" key is simply ignored.
The Google Sheet backup keeps working as set up (same address/secret, same 10 columns). Rows sent from now
on show the person as on the People tab in the "Person (role)" column; rows already in the Sheet are not changed.

What changes
 1. Activity log WHO = the person exactly as on the People tab: "Name · note" (e.g. "Asha Rao · CFO").
    Anyone named Owner Person or with the note "Master Code" always shows as "Owner". Same in the Sheet.
 2. Each question row shows: ✓ answered / ✗ failed / no answer, the first 2 lines of the reply, "Show full answer",
    a "chart sent" badge and "Heard: ..." for voice notes. Rows logged before this update show
    "Answer not recorded (logged before 22 Nov update)".
    Telegram time now = from the moment the message was taken up (incl. voice transcription) until the reply and
    chart were sent. It used to time only the calculation (usually cached, so it showed 0.0 s).
 3. Activity header: "Sheet backup: connected · last synced <time> · N pending" or "not connected · How to set up · Set up".
 4. Access, Companies, Telegram setup and Owner settings: "Dashboard" / "Back to dashboard" / "Open in dashboard"
    now open the new MIS (/v2). The original dashboard is still at / (small "Classic dashboard" link).
 5. Dates in every answer (dashboard Ask bar AND Telegram) - one rule, in qa3.resolve_period:
    - a date/period named in the question wins;
    - "today / now / current / latest / as on date / abhi / aaj" = as on TODAY, even when another year is open;
    - otherwise the period opened at the top of the dashboard (Last FY open + "cash balance" = as on 31 Mar);
    - Telegram has no opened year: balances as on today, flows this FY to date. (Root cause of "balance now"
      answering 31 Mar on Telegram: when a company's books stopped before this FY the bot moved the default to
      the last FY with entries. Removed - the "Last entry in Tally" line now shows how far the books go.)
    Each balance answer shows "As on <date>", each flow answer "Period: <from> – <to>", plus
    "Last entry in Tally: <date>" (per company when several) and, when the books stop before that date,
    "Tally entries are up to <date> – figures may not include later transactions."
    On Telegram with 4+ companies the line shows the newest and oldest last entry (to keep one message).
    New question: "last entry date" / "when was Tally last updated" / "kab tak entry hai" -> each company's last
    entry date and when it was last fetched from Tally.
    Original dashboard (/): page unchanged; the date lines appear at the start of the answer's note.
