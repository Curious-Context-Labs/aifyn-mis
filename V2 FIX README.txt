MIS update 1121_v2fix - new dashboard: clean toolbar, every period names its year, one cash figure
==========================================================================================

Needs: deploy_1121_stock and deploy_1121_tgformat already installed.

Install (MIS app folder, e.g. C:\MIS\app):
 1. Close the MIS window.
 2. Make a backup folder  app\_backup\before_1121_v2fix  and copy into it:
      mis.py  qa3.py  ux.py  telegram_bot.py  mis_dashboard.html  mis_dashboard_v2.html
    (_tests\test_v2_consistency.py is new - nothing to back up; delete it on undo.)
 3. Copy everything inside this zip's  app\  folder over the app folder (overwrite).
 4. Optional: check MD5s (MD5.txt):  certutil -hashfile mis_dashboard_v2.html MD5
 5. Start the MIS again (OPEN MIS.bat).  RESTART IS NEEDED (mis.py, qa3.py, ux.py and the Telegram bot changed).
    No database change. Then press Ctrl+F5 once in the browser so it loads the new page.

Undo: close the MIS, copy the 6 files back from app\_backup\before_1121_v2fix, start again.

What changes
 - Top bar: a solid strip of its own, nothing paints over the buttons any more. One row from about 1366 px wide,
   two clean rows on smaller screens; the Tally status text shortens with "..." (full text on hover).
 - Period list shows the dates: "Last FY (2025-26)", "This FY (2026-27)", "Last month (Oct 2026)" ...
   Tiles say "Sales - FY 2025-26", comparisons say "vs FY 2024-25", or "no FY 2024-25 data" when the books start later.
 - Cash & bank tile for a past period shows the balance on that date ("at 31 Mar 2026 - today Rs 9.6 L");
   the briefing and the runway are labelled as today. CC/OD is never deducted from cash & bank.
 - Cash runway: bars hang below a zero line when cash runs short, so a growing gap no longer looks like rising cash;
   the headline says how much short and by when. Figures are in one unit (Rs lakh / crore) so nothing is cut.
 - Briefing names the months ("by this date in September") instead of "last month".
 - Ask answers, Present mode, Print and Telegram name the year too ("FY 2025-26", "FY 26-27 to 20 Nov").
 - Original dashboard: same year-named period list; nothing else changed.

Files and MD5
 05aa4c83627114430ea2b2d6449d560b  app\mis.py
 9376e70ae0fd9f765c13814d15252e90  app\qa3.py
 dc74ccd0f32b00d8920e301c83f52a67  app\ux.py
 ee062edc9d1e9aebeaa97eb787a12130  app\telegram_bot.py
 237c17d286fda3f5acaac2f833cfd7f9  app\mis_dashboard.html
 e303d18da71728894757a2b62d9b1954  app\mis_dashboard_v2.html
 0a4e82f2b053d5ceb0b95bb778e5af7c  app\_tests\\test_v2_consistency.py
