MIS update 1121_stock - closing stock entered in the original view now drives the new dashboard
==================================================================================================

Needs: update deploy_1121_telegram installed first (this mis.py builds on it).

Install (MIS app folder, e.g. C:\MIS\app):
 1. Close the MIS window (Ctrl+C in the black window, or close it).
 2. Make a backup folder  app\_backup\before_1121_stock  and copy these current files into it:
      mis.py  mgmt.py  qa3.py  ratios.py  mis_dashboard.html  mis_dashboard_v2.html
 3. Copy everything inside this zip's  app\  folder over the app folder (overwrite).
 4. Check the MD5s in MD5.txt if you like:  certutil -hashfile mis.py MD5
 5. Start the MIS again (OPEN MIS.bat).  RESTART IS NEEDED (Python files changed). Then Ctrl+F5 in the browser.

No database change. Stock values already entered are kept and used as they are.

Undo: close the MIS, copy the files back from app\_backup\before_1121_stock, start again.

What changes for you
 - Profit on the new dashboard (Today tile, Statements, Ask bar, Telegram) now uses the closing stock you
   entered in the original view whenever stock is known at the start and end of the period
   ("after stock"); when stock is only known to an earlier month-end it says "after stock to 31 Oct".
 - Stock values table in the new view (Statements > Stock values) is visible again; entries there and
   in the original view are the same data.
 - A company with no entries this FY (e.g. Veya, books till 31 Mar 2026) opens on FY 25-26 and says
   "books till 31 Mar 2026" instead of showing Rs 0 everywhere. Same in the original view and Telegram.
