MIS update 1121_tgformat - cleaner Telegram replies on the phone
==================================================================

Needs: deploy_1121_telegram and deploy_1121_stock already installed.
Only the Telegram bot's message layout changes. The dashboards, Ask bar and figures are unchanged.

Install (MIS app folder, e.g. C:\MIS\app):
 1. Close the MIS window.
 2. Make a backup folder  app\_backup\before_1121_tgformat  and copy into it:
      telegram_bot.py   _tests\test_telegram.py   _tests\mock_telegram.py
 3. Copy everything inside this zip's  app\  folder over the app folder (overwrite).
 4. Optional: check MD5s (MD5.txt):  certutil -hashfile telegram_bot.py MD5
 5. Start the MIS again (OPEN MIS.bat).  RESTART IS NEEDED (the bot runs inside the MIS).
    No database change; Telegram links, company choices and the token are kept.

Undo: close the MIS, copy the 3 files back from app\_backup\before_1121_tgformat, start again.

What changes in Telegram
 - One message per answer: bold headline with the figure, a short change line, the company in italics.
 - Lists are "1. name - amount" on one line (long names shortened, max 8 rows, "+N more - see dashboard").
 - No grey code boxes, no "COPY CODE" bars, no long footnotes.
 - Cash: Cash in hand / Banks / CC-OD used (not deducted) / Loans, every account on its own line.
 - Follow-up questions are buttons under the answer; tap one to ask it. /ideas still works.
 - Voice notes: "You asked: ..." is the first line of the answer.
 - Charts: bigger text, a value on every bar, short caption.
