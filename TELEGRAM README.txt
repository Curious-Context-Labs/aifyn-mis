MIS Tool - Telegram demo bot
============================

Demo in 3 lines
1. Open the MIS. On the Access page, give a person an access code (pick their companies).
2. On Telegram, open your bot, press Start and send the code (for example /code ABCDE-23456).
3. Ask by typing or by voice note ("Cash and bank balance", "Alpha ka cash kitna hai"). Use /company to pick a company, /ideas to tap a question and /logout to unlink.

One-time setup on this PC
- Token: create a bot with @BotFather on Telegram (/newbot), copy the token, then paste it at
  http://127.0.0.1:8766/telegram-setup (Save, then Test) or run "SET TELEGRAM TOKEN.bat".
- Voice notes and charts: run "INSTALL TELEGRAM VOICE.bat" once. It needs the internet and downloads about 0.6 GB:
  faster-whisper and matplotlib (~150 MB) plus the Whisper "small" model (~464 MB) into app\models\small.
  After that, voice works fully offline. Without it, the bot asks people to type.
- Restart the MIS after installing voice.

Notes
- No inbound port and no public URL. The PC only makes outbound HTTPS calls to api.telegram.org.
- The token is stored in app\data\telegram_token.txt. It is never shown or logged. Remove it on the setup page.
- Only people with a valid access code get figures, and only for their own companies. Group chats never get figures.
