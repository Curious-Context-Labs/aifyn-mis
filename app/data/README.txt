This folder holds runtime data created on the PC that runs the MIS.

This package does NOT include live client data or secrets.

After you start the tool, it will create:
  mis_warehouse.db       SQLite copy of the books (filled by a Tally sync)
  access.db              Access codes and Telegram user links
  owner_settings.json    Owner options (copy from owner_settings.example.json to start)
  telegram_token.txt     Telegram bot token (create with SET TELEGRAM TOKEN.bat)
  whatsapp_private.json  WhatsApp Cloud API secrets (copy from the example; not live yet)

Copy the *.example.json files to the names above and fill in values you receive from the owner.
Never put real tokens, Sheet URLs or passwords into git or email.
