# Demo guide: MIS Tool by AiFyn

The demo uses **synthetic books**, three made-up companies with about 2.5 years of entries: Acme Trading Private
Limited, Alpha Plywood and Beta Infra. No Tally, no internet and no client data are needed. "Today" is fixed at
**20 Nov 2026**, so every screen has fresh-looking figures.

## Start it

```
python -m pip install -r requirements.txt   # once
python tools/demo.py              # Mac / Linux (Python 3.10+)
DEMO.bat                          # Windows: double-click
```

The browser opens at http://127.0.0.1:8790/v2. Stop with Ctrl+C. The first line is needed only once per
computer; Python 3.10+ must be installed.
`python tools/demo.py --rebuild` starts again from fresh books.

Screens captured from the demo are in `docs/demo/` (01-today.jpg … 12-original-dashboard.jpg). Use them as a backup if a
live demo isn't possible.

## A 10-minute walk-through

| # | Show | Say |
|---|---|---|
| 1 | **Today** (`/v2`) | "This is the owner's morning view: sales, profit, cash and bank, and who owes us. It covers all companies together or one at a time (Company button, top left)." |
| 2 | Type in the **Ask** bar: `Profit this FY` | "Plain questions, plain answers. It also shows how the number was worked out." |
| 3 | Ask in Hinglish: `aaj ki sale kitni hui`, `is mahine ka profit`, `pichle mahine ki collection` | "English and Hinglish both work." |
| 4 | **Performance** | Revenue, gross profit, EBITDA and net profit against last year; MoM / QTD / YTD / TTM switch; margins. |
| 5 | **Cash** | 8-week cash forecast built from what customers owe, what we owe suppliers and regular payments. CC/OD is shown separately. |
| 6 | **Customers** / **Suppliers** | Ageing buckets (0–30 … 180+), days to collect / pay, biggest parties, advances. Click "See all" for the list. |
| 7 | **Ratios** | Schedule III ratios, banking ratios (current ratio, DSCR, MPBF – Tandon II) and management ratios, each with its formula and ledgers. |
| 8 | **Statements** | Income statement and balance sheet you can drill into, down to the ledger and the entries. |
| 9 | **Companies** page | Each Tally company is fetched one by one, read-only. Tally is never changed. |
| 10 | **Access** page → "Try a message" | Telegram (and later WhatsApp): each person gets an access code and sees only the companies they're given. |
| 11 | **Owner settings** | Licence switch, daily brief time, activity log, optional Google Sheet backup, and the owner's name, which is never shown in logs. |

## Questions that answer well (tested on the demo books)

English: `Cash and bank balance` · `Who owes us` · `Whom do we owe` · `Sales today` · `Collection today` ·
`Sales last month` · `Nov vs Oct sales` · `October expenses` · `Salary expenses in October` · `Top 5 expenses in August` ·
`Profit this FY` · `Cash flow last month` · `Overdue receivables` · `Advances from customers` · `Delta Traders balance` ·
`What sold most this FY` · `Top 5 items last month` · `How much Plywood 18mm did we sell in October` ·
`What did we buy most this FY` · `EBITDA last quarter` · `Gross margin trend` · `Cash forecast next month` ·
`Current ratio last FY` · `DSCR` · `MPBF` · `GST payable` · `Loans outstanding`

Hinglish: `aaj ki sale kitni hui` · `kitna paisa bank mein hai` · `is mahine ka profit` · `pichle mahine ki collection`

**Avoid in a live demo.** The rule-based engine misreads these today; the planned AI fallback in Phase 4 is meant for
them:
- `Who owes us more than 1 lakh for over 60 days?` gives the total owed and ignores the filters.
- `kisko paise dene hain` gives the cash balance instead of the list of suppliers we owe.
- `today's sale and collection` gives collections only. Ask `Sales today` and `Collection today` separately.
- Stock questions (`stock of Plywood 18mm`) aren't supported: Tally books give billed items, not stock positions.

## Talking points

- **Your data never leaves your computer.** The books are copied from Tally into one file on the owner's PC and every
  answer is worked out there. Nothing is stored in any cloud.
- **Read-only.** It only ever reads from Tally and never writes back.
- **Works offline.** If Tally is closed, it shows the last copied figures and says when they were taken.
- **Built by a CA, engineered for production.** Every screen and question from the original tool is kept and
  protected by 87 recorded snapshots and more than 20 test files. These run on Windows and Linux for every change.
- **More than Tally later.** Data sources plug in through one contract (Tally today; Marg, SAP and others next), so
  the screens, questions and bots work the same whatever the source.

## Roadmap, if they ask

1. Windows installer with signed automatic updates, licence and health check-in (no business data).
2. Telegram and WhatsApp through one AiFyn bot, with voice notes transcribed on AiFyn's server (not stored).
3. AI fallback for unusual questions. Only a masked question (names and amounts replaced) leaves the PC; the AI writes
   a query, and the PC checks it and runs it locally. The AI never sees the figures.
4. Later: Marg and other connectors, and access from the office network.
