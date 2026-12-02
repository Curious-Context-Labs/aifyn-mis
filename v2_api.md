# New MIS design (/v2): data contract

The new dashboard reads **only** the endpoints below. Each one is source‑neutral: it works the same whether
the books come from Tally, SAP, Marg, Zoho or a spreadsheet export. All text in the replies is in plain
accounting words (`app/v2api.py` rewords any source‑specific text: Tally → "the books", voucher → document,
Stock‑in‑Hand → stock in hand, Sundry Debtors/Creditors → trade receivables/payables).
The original dashboard (`/`, `/api/*`) is unchanged.

To plug in another accounting system, an adapter only has to fill the **warehouse tables** at the end.
Everything else is computed from them.

## Conventions
* `c` = company ids, comma separated (`3`, `3,2`) or `all`. Every reply that mixes companies tags each
  row with `company_id`.
* Money is in rupees (float, 2 dp); **+ = debit** (asset / expense side). Dates are ISO `YYYY-MM-DD`.
* Read only: every endpoint is `GET` (no writes to the books). Errors come back as `{"error": "…"}`.
* `asof` = the last date with entries (data can be stale; `stale_days` says by how much).
* Replies are cached in memory per (companies, day); a repeat call takes a few ms.

## Endpoints

| Endpoint | Used on | Main fields |
|---|---|---|
| `GET /api/v2/meta` | everywhere | `companies[{id,name,short,books_from,last_sync}]`, `today`, `data_from`, `data_to`, `fy_start`, `source` (name of the source system, from `config.json` → `source_name`, default "Tally"), `sync{running,phase,…}`, `checks[]` |
| `GET /api/v2/overview?c&from&to` | Today KPIs | `period{from,to,asof}`, `kpi{sales,profit,collections,…: [current, previous]}`, `positions{cash_bank,od,receivables,customer_advances,payables,supplier_advances,…: {total,count,items[]}}`, `monthly[12]{label,sales,…}` |
| `GET /api/ux/brief?c` | Today briefing | `asof`, `stale_days`, `lines[5]{key: sales\|overdue\|cash\|expense\|ratios, tone: good\|bad\|note, text, proof}` – `proof` is what "See more" opens (`{open:{type,…}}` panel or `{view,tab,mgr}` screen) |
| `GET /api/ux/alerts?c&since` | Alerts, "since you last looked" | `alerts[{id, kind: overdue\|ratio\|entry, sev: red\|amber\|info, title, detail, proof, amount}]`, `snapshot` |
| `GET /api/ux/movers?c` | Performance | `customers[]`, `expenses[]` – `{id,name,company_id,cur,prev,change}` last 30 days vs the 30 before |
| `GET /api/ux/parties?c&side=rec\|pay` | Customers / Suppliers first view, Today cards | `total`, `count`, `overdue` (over 90 days), `overdue_pct`, `buckets[5]{k: 0-30\|31-60\|61-90\|91-180\|180+, amount, pct}`, `days[6]{label,balance,base,days}` (days to collect / to pay), `next4{weeks[4]{label,from,to,amount}, total, top[]}`, `top5{share, rows[]}`, `advances{total,count,rows[]}`, `rows[≤200]` (largest parties), `rows_total`, `method` |
| `GET /api/ux/parties/list?c&side&q&sort&dir&offset&limit&tab=owe\|adv` | "See all customers / suppliers" | server‑side search / sort / paging (fast with 20,000 parties): `matched`, `sum_bal`, `sum_overdue`, `rows[{id,name,company_id,group,bal,overdue,oldest_bucket,oldest_days,last_cash,days_to_pay,trend[12]}]`; `sort` ∈ name, bal, overdue, oldest_days, last_cash, days_to_pay, trend |
| `GET /api/ux/party?c&side&id` | Party side panel | `name`, `bal`, `advance`, `buckets{}`, `overdue`, `last_cash`, `days_to_pay`, `bills[≤40]{date,billed,open,days}` (oldest bills settled first), `months[12]{label,billed,settled,cash}`, `entries[12]{date,type,no,amount,dir}` |
| `GET /api/v2/mgmt?c&mode&month&cmp` | Performance | `headline{periods{cur,ly,prev}}` (P&L + cash per period), `trend[12]`, `cost_mix{total,segments[]}` |
| `GET /api/v2/mgmt/is?…` / `bs?…` | Statements | `lines[]` (sections → groups → ledgers, two period columns), `memo[]` / `liabilities[]`, `assets[]`, `total`, `difference` |
| `GET /api/v2/mgmt/stock?c&fy` | Statements → Stock values | month‑end closing stock per company and where it came from |
| `GET /api/v2/mgmt/ratios?c&mode&month&cmp` | Ratios | `sections[]`, `ratios[{key,sec,label,cur,cmp,fmt,light: green\|amber\|red\|null,cap_cur,na_cmp,…}]`, `notes[]` |
| `GET /api/v2/mgmt/forecast?c` | Cash + what‑if | `opening`, `weeks[8]{label,from,to,collections,payments,closing}`, `months[]`, `whatif{days,fixed_daily,parties{in,out},other}` (what the what‑if sliders recompute on the page) |
| `GET /api/v2/list?c&kind` · `/api/v2/ledger?id&from&to` · `/api/v2/drill` · `/api/v2/bridge` | "See more" panels | lists of accounts, one account's entries, a figure's make‑up, the cash bridge |
| `GET /api/v2/ask?q&c` | Ask bar | `headline`, `rows[]`, `totals`, `followups[]` |

## What an adapter must fill (SQLite warehouse, `app/warehouse.py`)

Core tables – one row per company / account / document / line:

| Table | Meaning | Key columns |
|---|---|---|
| `companies` | one per legal entity | `id, name, short, books_from, last_sync` |
| `groups` | chart‑of‑accounts tree | `company_id, name, parent, primary_group, is_revenue, is_debit` |
| `ledgers` | accounts (customers, suppliers, banks, expenses …) | `id, company_id, name, parent (group), opening (+ = debit), category, is_cash` |
| `vouchers` | documents (invoices, receipts, journals …) | `company_id, master_id, date (YYYYMMDD int), vtype, vno, party, cancelled` |
| `entries` | document lines | `company_id, master_id, ledger_id, date, amt (+ = debit)` |
| `vtypes` | document types and their base type (Sales, Purchase, Receipt, Payment, Journal, Contra, Credit/Debit Note) | `company_id, name, base, accounting` |
| `bills` *(optional)* | agreed credit days per party | `company_id, party, name, bill_date, amount, credit_period` |
| `closing_stock` *(optional)* | month‑end stock values | `company_id, as_of, source, value` |

Then call `Warehouse.reclassify(cid)` (maps every account to a category: bank, cash, od, debtors, creditors,
sales, purchase, dexp, iexp, …) and `Warehouse.rebuild_summaries(cid, months)` – this fills the derived
tables `sum_day`, `sum_month`, `cash_day`, `cash_month`, `party_day`, `party_month`, `bal_month`,
`cat_month`, `chk_month`. Nothing else is source‑specific.

Missing modules are fine: no inventory → stock shown as not known; no bills → ageing uses oldest‑bills‑first
on the ledger; no bank accounts → cash shows ₹0 with a note; an empty database shows a "No books here yet"
first step.
