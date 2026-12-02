MIS update 1122e - Fixed deposits shown BESIDE Cash & bank (+ "Cash, bank & FDs" total)
=======================================================================================

Needs: deploy_1122d installed (this zip is built on top of it).

Install (MIS app folder, e.g. C:\MIS\app):
 1. Close the MIS window.
 2. Make a backup folder  app\_backup\before_1122e  and copy into it these existing files:
      analytics.py  qa3.py  mis_qa.py  telegram_bot.py  mis.py  ops.py  ux.py  mgmt.py
      mis_dashboard_v2.html  mis_dashboard_classic.html
      _tests\test_night.py  _tests\test_cash_bank.py  _tests\test_telegram.py
 3. Copy everything inside this zip's  app\  folder over the app folder (overwrite).
 4. Start the MIS again (OPEN MIS.bat). RESTART IS NEEDED.

Undo: close the MIS, copy the 13 files back from app\_backup\before_1122e, start again.
Database changes: NONE. Nothing is written to Tally. Google Sheet script: no change (stays v3).
The original dashboard (/) file is not changed.

What changes
 1. Cash & bank is UNCHANGED: cash in hand + bank accounts in credit. CC / OD and loans are still never netted.
 2. New "Fixed deposits" figure, always shown separately next to it, plus "Cash, bank & FDs" (cash & bank + FDs).
    FDs = ledgers under Deposits (Asset) or Investments (and their sub-groups) whose NAME says FD / FDR /
    fixed deposit / term deposit (also "FD5030..." with no space). Only debit balances count.
    Not FDs: security, rent, EMD, earnest money and tender deposits; interest / TDS / accrued-interest ledgers.
    Lien-marked: an FD whose name says margin / lien / BG / LC is listed with a lock and the total says
    "of which lien-marked ₹X".
    FD ledgers in CREDIT are not counted; the answer says how many there are so they can be checked in Tally.
    FD-named ledgers kept by the accountant under Bank Accounts stay in Cash & bank (no double count).
 3. FDs are no longer inside "Loans, advances & deposits given" / "Investments" (they moved to the FD figure,
    so nothing is counted twice; those answers say so).
 4. Where it shows: v2 Today page (Cash & bank tile), cash runway (FDs named as a further buffer, NOT counted),
    cash forecast tile and its "explain", Cash & bank / Fixed deposits drill-downs, "In the bank" tiles, print
    appendix, classic (/old) position table, Telegram "cash today" (FD block after "= Cash & bank", first 8 FDs)
    and FD questions ("fixed deposits", "FDR", "margin money", "term deposits", "how much money in FD"),
    daily brief morning/evening (Fixed deposits + Cash, bank & FDs lines). Company tags when 2+ companies.

Checks after install
 - Telegram: "cash today" -> after "= Cash & bank" a "Fixed deposits" block and "= Cash, bank & FDs".
 - Telegram: "fixed deposits" -> list by company, total in the first line.
 - v2 Today page: Cash & bank tile second line "FDs ... separate - cash, bank & FDs ...".
