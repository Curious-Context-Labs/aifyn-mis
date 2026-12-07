# WhatsApp through the AiFyn relay – setup (WORKPLAN P3-4)

The code is ready (`cloud/aifyn_cloud/whatsapp.py`, PC side in `app/relay_client.py`) and tested with a fake Graph
API. Nothing works until the steps below are done. The existing "own number" WhatsApp mode on the Access page keeps
working unchanged; this is the second channel of the **AiFyn bot (relay)** mode.

## Steps (Meta WhatsApp Cloud API, direct)

1. **Meta Business account** (business.facebook.com) for AiFyn, and **business verification** (company documents:
   GST / incorporation certificate, website, a phone or e-mail on the company's domain). Takes days to weeks.
2. **Meta developer app** (developers.facebook.com → Create app → type *Business*) and add the **WhatsApp** product.
3. **WhatsApp Business Account (WABA)** and a **phone number** not used on the WhatsApp phone app (a new SIM or a
   landline that can receive an OTP by voice). Set the display name (Meta reviews it).
4. **Permanent token:** Business settings → *System users* → add an admin system user → assign the app and the WABA
   with *full control* → *Generate token* with `whatsapp_business_messaging` and `whatsapp_business_management`, no
   expiry. → Vercel env **`WHATSAPP_TOKEN`**.
5. **Phone number ID:** WhatsApp → API setup → the number's *Phone number ID* (not the number). → **`WHATSAPP_PHONE_NUMBER_ID`**.
   The number itself in international form without "+" (e.g. 9198…) → **`WHATSAPP_BUSINESS_NUMBER`** (used for the
   wa.me JOIN links).
6. **App secret:** App settings → Basic → *App secret*. → **`WHATSAPP_APP_SECRET`** (checks Meta's signature on
   every webhook call).
7. **Webhook:** WhatsApp → Configuration → Callback URL `https://<cloud address>/api/whatsapp/webhook`, Verify token =
   any random string you also put in **`WHATSAPP_VERIFY_TOKEN`**. Subscribe to the **messages** field.
8. **Template for the daily brief:** WhatsApp Manager → Message templates → new template, category *Utility*,
   language *English*, e.g. name `daily_brief`, body `Daily brief for {{1}}: {{2}}`. After approval →
   **`WHATSAPP_TEMPLATE_DAILY_BRIEF`** = the template name. Needed because Meta allows free-form messages only
   within 24 hours of the person's last message; outside it the brief is sent with this template, or not at all
   ("brief not sent: outside 24 h and no template" in the PC's log).
9. Add a payment method in the WABA (Meta bills per conversation).

## Costs (check Meta's current price list for India)

Meta charges per 24-hour conversation, by category: *service* conversations (the person wrote first: questions and
answers) are free up to a monthly allowance and cheap after; *utility* template messages (the daily brief outside the
24-hour window) cost a few rupees each in India. There is no fixed monthly fee for the Cloud API itself.

## Linking people

On the PC, Access page → *AiFyn bot links* gives a one-time code (15 minutes). The person sends `JOIN <code>` to the
AiFyn WhatsApp number (or taps the wa.me link). The cloud links the number to that PC and the PC binds it to the
person, exactly as if they had typed their access code. Numbers are stored in the cloud only as hashes.

## Alternative: a BSP (Gupshup, Interakt, AiSensy)

A Business Solution Provider does steps 1–9 for you with a dashboard and support, and usually adds a monthly fee or
a mark-up per message. What changes in code: only `GraphSender` (the sending class) and the webhook parsing in
`cloud/aifyn_cloud/whatsapp.py` – each BSP has its own send API and webhook format (most mirror Meta's JSON). The
relay queue, linking, 24-hour logic and the PC side stay the same.
