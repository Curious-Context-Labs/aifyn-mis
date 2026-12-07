# -*- coding: utf-8 -*-
"""Console fallback for saving the Telegram bot token (input is hidden). Run via 'SET TELEGRAM TOKEN.bat'.
The token goes only into app\\data\\telegram_token.txt on this computer; it is never printed."""
import getpass, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import telegram_bot as TGB

store = TGB.TokenStore(os.path.join(os.environ.get("AIFYN_DATA_DIR") or os.path.join(HERE, "data"), "telegram_token.txt"))
print("MIS Tool - Telegram bot token")
print("Paste the token from @BotFather and press Enter (nothing shows while you paste - that is normal).")
print("Leave it empty and press Enter to cancel. Type REMOVE to delete the saved token.\n")
tok = getpass.getpass("Token: ").strip()
if not tok:
    print("Nothing changed.")
    sys.exit(0)
if tok.upper() == "REMOVE":
    store.clear()
    print("Saved token removed. Restart the MIS (or it stops answering within a few seconds).")
    sys.exit(0)
try:
    store.save(tok)
except ValueError as ex:
    print(ex)
    sys.exit(1)
print("Saved. Checking it with Telegram...")
api = TGB.Api(store.get, lambda: os.environ.get("MIS_TELEGRAM_API") or TGB.DEFAULT_API)
try:
    me = api.call("getMe", timeout=15)
    print("OK - this is @" + me.get("username", "") + ". Start (or restart) the MIS and message your bot on Telegram.")
except Exception as ex:
    print("Saved, but Telegram did not accept it right now:", TGB.scrub(ex, tok))
    print("Check the token in @BotFather, or your internet connection, and run this again.")
