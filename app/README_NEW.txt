==========================================================================
 MANAGEMENT MIS  -  version 3
 (live sync with Tally, "Brief" and "Tiles" views, Ask your books)
==========================================================================

Everything runs on THIS computer. No internet, no cloud, no AI company.
The MIS reads Tally (read-only) and keeps a copy of the entries in one
file on this PC:  data\mis_warehouse.db.  The dashboard opens only on this
PC (address 127.0.0.1) - nobody else on the network can see it.


--------------------------------------------------------------------------
 1. START IT
--------------------------------------------------------------------------

  1. Open Tally with the company loaded (any screen is fine).
     One-time Tally setting: F1 (Help) > Settings > Connectivity >
     "TallyPrime acts as" = Server or Both, Port = 9000.
  2. Double-click   OPEN MIS.bat (in the main folder)
     A black window opens and then your browser shows the dashboard.
     Keep the black window open while you use the MIS.

  Python must be installed (it already is, since the old tool worked).


--------------------------------------------------------------------------
 2. HOW IT STAYS UP TO DATE WITH TALLY
--------------------------------------------------------------------------

  * FIRST TIME: the MIS copies every voucher, one month at a time (for
    Acme Trading: about 6 seconds for 21 months). Big months are cut into
    weeks or days automatically so Tally never hangs. If it is stopped
    half-way it simply carries on from the last month next time.
  * AFTER THAT: every 15 minutes it asks Tally "what changed since last
    time?" and copies only new or edited vouchers (usually under a second).
  * ONCE A DAY: it compares the voucher list month by month, so entries
    DELETED in Tally also disappear from the MIS.
  * Tally closed? The MIS keeps showing the last copied figures and the
    chip at the top right says "Tally offline · data of <date, time>".
    It tries again by itself.
  * The chip at the top right also works as a button: click it to check
    Tally right now.
  * Full-Resync-From-Tally.bat copies everything again from scratch. You
    only need it if a figure looks wrong after a big change in Tally
    (for example many ledgers moved to other groups).

  The MIS only READS from Tally. It never creates, changes or deletes
  anything in Tally.

  This package already contains Acme Trading's data up to the copy taken
  on 9 Nov 2026, so the dashboard works straight away. The first sync on
  your PC only fetches what changed after that.


--------------------------------------------------------------------------
 3. TWO VIEWS - SWITCH ANY TIME (top right: "Brief | Tiles")
--------------------------------------------------------------------------

  BRIEF (default) - one calm screen:
    * a question bar ("Ask me anything...")
    * four big numbers: In the bank, Customers owe you, You owe suppliers,
      Sales for the period - each with one plain-English line
    * one chart (Sales / Received / Expenses / Cash) with a one-line
      headline, e.g. "Jul 2026 was your best month..."
    * "Needs your attention": only the alerts that apply (see section 5)
    Click any number or alert: a panel slides in from the right with the
    month-by-month chart, the biggest customers / ledgers, ageing, the
    cash bridge, and down to each ledger's entries.

  TILES - everything at a glance in cards:
    cash (with a 12-month trend), sales, attention list, receivables with
    ageing bar, payables, money received, expenses, and an "answer" tile.
    Click a tile to open it big. Ask questions in the bar at the bottom -
    the answer appears as a tile.

  The MIS remembers which view you used last.

  Top bar: pick the company, and the period - This month, Last month,
  This quarter, This FY, Last FY, or Custom (any From / To dates).
  Balances (cash, receivables, payables) are as on the last day of the
  chosen period (or today).

  The old dashboard is still available at  http://127.0.0.1:8766/old


--------------------------------------------------------------------------
 4. ASK YOUR BOOKS
--------------------------------------------------------------------------

  Type a question in normal English or Hinglish and press Enter, or
  click one of the example buttons. Press "/" to jump to the question bar.

    How much cash do we have?          Kitna paisa hai bank mein?
    Who owes us the most?              Whom do we owe?
    October expenses                   Pichle mahine ka kharcha
    Salary expenses in October         Freight expenses in August
    Sales vs last year                 Sept vs Aug sales
    Receipts from Melek in July        How much did we pay ABIL in May?
    Top customers this year            Profit this FY
    Cash flow last month               GST position

  Dates: today, yesterday, this week, last month, this quarter, last
  quarter, this FY, last FY, FY 2025-26, a month name, a date range.

  Item-wise (billed) sales and purchases - from the items printed on
  invoices, NOT from stock:

    What sold most this FY             What sold least last month
    Top 5 items last FY                Top items by quantity in October
    How much of <item> did we sell in October?
    Which customer bought the most <item>?
    December item sales                Month-wise item sales this FY
    What did we buy most this FY       Purchases of <item> last month
    October mein sabse zyada kya bika

  These come only from Sales + Credit Notes (returns netted off) and
  Purchase + Debit Notes (returns netted off), as billed, before GST.
  Delivery notes, orders, stock journals and physical stock are never
  counted. The MIS does NOT show closing stock, consumption, wastage or
  item-wise profit - those are wrong when stock-out / Bill of Materials
  are not kept in Tally. If a company's invoices have no item lines
  (accounting invoices), the answer says so; it never estimates.
  Item lines are read from Tally at the normal sync. The first sync after
  this update also reads item lines once for months already copied
  (ledger figures are not touched). config.json "sync_items": false
  turns item reading off.

  Every number comes from your Tally entries. If something is not in the
  data the answer says so - it never makes up a number. An optional local
  AI (Ollama) can help understand oddly worded questions; it is OFF and
  not needed.

  Voice (microphone button): hidden on purpose. Chrome's built-in voice
  typing sends your voice to Google, so it is not used. The mic appears
  only if a fully offline speech engine is installed on this PC:
     pip install faster-whisper
  and the "small" model copied into the folder  models\small
  (ask us for the model folder - nothing is downloaded at run time).


--------------------------------------------------------------------------
 5. HOW TO READ THE NUMBERS
--------------------------------------------------------------------------

  * L = lakh, Cr = crore. Detail panels show two decimals.
  * Sales = the sales ledgers, WITHOUT GST. The customer lists show what
    was billed to each customer INCLUDING GST, so they add up to more.
  * Customers owe you = only customers with a debit balance. Money
    customers paid in advance is shown separately ("Advances from
    customers"). Same for suppliers.
  * Ageing (0-30, 31-60, 61-90, 91-180, 180+ days): payments are set
    against the oldest bills first, so what is left unpaid is the newest
    bills.
  * Money received from customers is shown two ways - both are right:
      - "Received from customers" = GROSS: every receipt into bank or
        cash from a customer ledger (Acme Trading this FY: Rs 7.71 Cr).
      - Cash bridge "From customers" = NET: gross minus money paid back
        to customer ledgers (refunds etc.) (this FY: 7.71 - 0.45 =
        Rs 7.26 Cr). Every screen says which one it shows.
  * Cash bridge = how bank + cash moved from the opening to the closing
    of the period, split into customers, suppliers, expenses, advances,
    loans, taxes. Transfers between your own bank and cash accounts are
    left out. It always agrees with the bank and cash ledger balances.
  * Profit is before the closing-stock adjustment (stock is not in the
    books for the period yet), so it can show a loss while trading.
  * "Needs your attention" cards appear only when they apply:
      bank account overdrawn; receivables older than 90 days; payables
      older than 90 days; expenses up more than 40% on the month before;
      months without a sales invoice; a month without customer receipts;
      a loss before stock; customer advances larger than receivables;
      vouchers dated in the future.
  * "Data checks" (bottom of the Brief): every voucher balances, every
    ledger balance equals Tally's own closing balance, no future-dated
    vouchers, every ledger classified. Today 479 of 479 ledgers match;
    two journals are dated in December 2026 (Journal 26 and 472) - Tally
    includes them in its closing balances, the MIS shows today's.


--------------------------------------------------------------------------
 6. PRINT / PDF FOR THE MANAGEMENT MEETING
--------------------------------------------------------------------------

  Click "Print" (top right) > Destination "Save as PDF" > Save.
  Page 1 is the Brief. The following pages are an appendix: position,
  month-by-month table, cash bridge, receivable and payable ageing by
  party, the attention list and the data checks.


--------------------------------------------------------------------------
 7. BIG COMPANIES - WHY IT WILL NOT SLOW DOWN
--------------------------------------------------------------------------

  The MIS does the adding-up when it copies from Tally, not when you look.
  For every ledger it keeps ready-made monthly and daily totals, running
  balances, per-category totals and per-customer billing. A screen then
  reads a few thousand ready-made totals instead of millions of entries.

  Tested with a made-up company of about Rs 1,000 Cr turnover: 11 lakh
  vouchers, 29 lakh entries, 26,000 ledgers, 20,000 customers:
    first copy from Tally ........ about 1.5 minutes (once)
    database file ................ about 600 MB
    each dashboard screen ........ under 1 second
    each question ................ under 0.5 second
    after a sync ................. the dashboard is pre-computed in the
                                   background, so it opens instantly


--------------------------------------------------------------------------
 8. IF SOMETHING GOES WRONG
--------------------------------------------------------------------------

  * "The MIS server is not answering": the black window was closed.
    Double-click OPEN MIS.bat (in the main folder) again.
  * Chip says "Tally offline": open Tally with the company, check the
    port 9000 setting (section 1). The figures shown are the last copy.
  * Figures look wrong after big changes in Tally: run
    Full-Resync-From-Tally.bat once.
  * Files: config.json (settings, e.g. "auto_sync_minutes": 15 and
    "display_name" - optional name in the greeting, empty = neutral), data\mis_warehouse.db (your data -
    keep it private, back it up like any accounts file).
