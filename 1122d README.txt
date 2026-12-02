MIS update 1122d - Google Sheet: separate "Person" and "Role" columns (Apps Script version 3)
=============================================================================================

Needs: deploy_1122c installed (this zip is built on top of it).

Install (MIS app folder, e.g. C:\MIS\app):
 1. Close the MIS window.
 2. Make a backup folder  app\_backup\before_1122d  and copy into it these existing files:
      ops.py  sheet_backup_script.gs  SHEET_BACKUP_GUIDE.md  _tests\test_night.py
 3. Copy everything inside this zip's  app\  folder over the app folder (overwrite).
 4. Start the MIS again (OPEN MIS.bat). RESTART IS NEEDED.
 5. Update the Google Sheet script once (steps below). Until then the MIS keeps sending the version-2 layout
    (one "Person (role)" column) - nothing breaks.

Undo: close the MIS, copy the 4 files back from app\_backup\before_1122d, start again
(_tests\sheet_backup_script_v2.gs is a new test file; it can stay). If the Sheet script was already updated to v3,
it also accepts rows from the older MIS (they are split into Person and Role), so the Sheet stays consistent.

Database changes: NONE.

Update the Google Sheet script (2 minutes, once)
 1. Open the backup Sheet > Extensions > Apps Script.
 2. Select all the code, delete it, paste the new script (app\sheet_backup_script.gs, or
    http://127.0.0.1:8766/sheet-guide/script). Put YOUR existing secret back on the line
        const SECRET = 'CHANGE-ME-to-your-own-long-secret';
 3. Save.
 4. Deploy > Manage deployments > pencil (Edit) > Version: New version > Deploy.
    The URL stays the same - nothing to change in the MIS.
 5. Optional: Owner settings > Send test row - it appears on top with Person and Role.
    No rebuild needed: the script converts the existing rows by itself on the first row it receives.

What changes
 1. Sheet columns are now: Date | Time | Person | Role | Company | Channel | Question | Heard (voice) | Answer |
    OK | Time taken (s) | Feedback   (was one "Person (role)" column with "Name · note").
    Person / Role = name and note as on the Access page's People tab. Owner -> Person "Owner", Role "Owner"
    (never the owner's name). Dashboard questions -> Person "Dashboard (this PC)", Role blank. Message from
    someone not on the People tab -> "Unknown sender". With "Hide people's names" on -> Person "(name hidden)".
 2. Apps Script version 3: on the first row it receives it converts the existing sheet in place - inserts the
    Role column and splits each "Name · note" into Person and Role. Dates, times and the order of the rows (newest
    on top) are not touched. A version-1 sheet is converted all the way. Rows sent by an older MIS (v2 or v1
    layout) are converted before they are written, so columns never shift.
 3. The MIS detects the script version (ping) and sends the matching layout: v3 = Person/Role, v2 = "Person (role)",
    v1 = old single Time column. "Rebuild Sheet from MIS log" works with v2 and v3.
 4. Access > Activity panel: unchanged (still shows "Name · note" in one column).
