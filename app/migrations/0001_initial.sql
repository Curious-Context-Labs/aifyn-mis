-- 0001: the warehouse schema exactly as built by the 29 Nov 2026 code (warehouse.SCHEMA).
-- Every statement is IF NOT EXISTS, so it also runs harmlessly on a database built by that code.
CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, short TEXT,
  books_from INTEGER, last_vch_date INTEGER, alt_vch_id INTEGER DEFAULT 0, alt_mst_id INTEGER DEFAULT 0,
  host TEXT, port INTEGER, last_sync TEXT, last_full_sync TEXT, last_deep_sync TEXT);
CREATE TABLE IF NOT EXISTS groups (
  company_id INTEGER NOT NULL, name TEXT NOT NULL, parent TEXT, primary_group TEXT,
  is_revenue INTEGER, is_debit INTEGER, PRIMARY KEY (company_id, name));
CREATE TABLE IF NOT EXISTS ledgers (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, name TEXT NOT NULL, parent TEXT,
  primary_group TEXT, category TEXT, is_cash INTEGER DEFAULT 0,
  opening REAL DEFAULT 0, tally_closing REAL, tally_closing_date INTEGER,
  master_id INTEGER, alter_id INTEGER, UNIQUE (company_id, name));
CREATE TABLE IF NOT EXISTS vouchers (
  company_id INTEGER NOT NULL, master_id INTEGER NOT NULL, alter_id INTEGER, date INTEGER NOT NULL,
  vtype TEXT, vno TEXT, party TEXT, cancelled INTEGER DEFAULT 0, optional INTEGER DEFAULT 0,
  PRIMARY KEY (company_id, master_id));
CREATE INDEX IF NOT EXISTS ix_v_date  ON vouchers(company_id, date);
CREATE INDEX IF NOT EXISTS ix_v_alter ON vouchers(company_id, alter_id);
CREATE TABLE IF NOT EXISTS entries (
  company_id INTEGER NOT NULL, master_id INTEGER NOT NULL, ledger_id INTEGER NOT NULL,
  date INTEGER NOT NULL, amt REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_e_vch    ON entries(company_id, master_id);
CREATE INDEX IF NOT EXISTS ix_e_ledger ON entries(company_id, ledger_id, date);
CREATE INDEX IF NOT EXISTS ix_e_date   ON entries(company_id, date);
CREATE TABLE IF NOT EXISTS bills (
  company_id INTEGER NOT NULL, party TEXT, name TEXT, bill_date INTEGER, amount REAL, credit_period TEXT);
CREATE INDEX IF NOT EXISTS ix_b ON bills(company_id, party);
-- pre-aggregated summaries (rebuilt per month after every sync)
CREATE TABLE IF NOT EXISTS sum_month (
  company_id INTEGER NOT NULL, ledger_id INTEGER NOT NULL, ym INTEGER NOT NULL,
  dr REAL, cr REAL, n INTEGER, PRIMARY KEY (company_id, ledger_id, ym));
CREATE INDEX IF NOT EXISTS ix_sm_ym ON sum_month(company_id, ym);
CREATE TABLE IF NOT EXISTS sum_day (
  company_id INTEGER NOT NULL, ledger_id INTEGER NOT NULL, d INTEGER NOT NULL,
  dr REAL, cr REAL, n INTEGER, PRIMARY KEY (company_id, ledger_id, d));
CREATE INDEX IF NOT EXISTS ix_sd_d ON sum_day(company_id, d);
-- cash flow: for every voucher that touches cash/bank, the cash effect of each
-- NON-cash ledger in it (+ = money came in, - = money went out). Contra entries
-- (bank<->cash) have no non-cash side, so they correctly drop out.
CREATE TABLE IF NOT EXISTS cash_day (
  company_id INTEGER NOT NULL, ledger_id INTEGER NOT NULL, d INTEGER NOT NULL,
  inflow REAL, outflow REAL, n INTEGER, PRIMARY KEY (company_id, ledger_id, d));
CREATE INDEX IF NOT EXISTS ix_cd_d ON cash_day(company_id, d);
CREATE TABLE IF NOT EXISTS cash_month (
  company_id INTEGER NOT NULL, ym INTEGER NOT NULL, ledger_id INTEGER NOT NULL,
  inflow REAL, outflow REAL, n INTEGER, PRIMARY KEY (company_id, ym, ledger_id));
-- party billing: for vouchers with a Sales (kind 'S') or Purchase ('P') line, the
-- amount on each party / cash / bank line (+ = debit). Feeds "top customers".
CREATE TABLE IF NOT EXISTS party_day (
  company_id INTEGER NOT NULL, kind TEXT NOT NULL, d INTEGER NOT NULL, ledger_id INTEGER NOT NULL,
  amt REAL, n INTEGER, PRIMARY KEY (company_id, kind, d, ledger_id));
CREATE TABLE IF NOT EXISTS party_month (
  company_id INTEGER NOT NULL, kind TEXT NOT NULL, ym INTEGER NOT NULL, ledger_id INTEGER NOT NULL,
  amt REAL, n INTEGER, PRIMARY KEY (company_id, kind, ym, ledger_id));
-- running totals per ledger at the end of every month it moved in, so a
-- balance "as of" any date is one index lookup per ledger instead of a scan
CREATE TABLE IF NOT EXISTS bal_month (
  company_id INTEGER NOT NULL, ledger_id INTEGER NOT NULL, ym INTEGER NOT NULL,
  cum_dr REAL, cum_cr REAL, PRIMARY KEY (company_id, ledger_id, ym));
-- totals per category per month (sales, expenses, ...) and cash effect per category per month
CREATE TABLE IF NOT EXISTS cat_month (
  company_id INTEGER NOT NULL, ym INTEGER NOT NULL, category TEXT NOT NULL, is_cash INTEGER NOT NULL,
  dr REAL, cr REAL, cash_in REAL, cash_out REAL, PRIMARY KEY (company_id, ym, category, is_cash));
-- data-health counters per month (unbalanced vouchers), refreshed with the summaries
CREATE TABLE IF NOT EXISTS chk_month (
  company_id INTEGER NOT NULL, ym INTEGER NOT NULL, unbalanced INTEGER, PRIMARY KEY (company_id, ym));
-- covering indexes: date-range queries read only the index, never the table
CREATE INDEX IF NOT EXISTS ix_sm_cov ON sum_month(company_id, ym, ledger_id, dr, cr, n);
CREATE INDEX IF NOT EXISTS ix_sd_cov ON sum_day(company_id, d, ledger_id, dr, cr, n);
CREATE INDEX IF NOT EXISTS ix_cd_cov ON cash_day(company_id, d, ledger_id, inflow, outflow, n);
CREATE TABLE IF NOT EXISTS month_state (
  company_id INTEGER NOT NULL, ym INTEGER NOT NULL, vouchers INTEGER, entries INTEGER,
  status TEXT, synced_at TEXT, ms INTEGER, bytes INTEGER, chunking TEXT,
  PRIMARY KEY (company_id, ym));
CREATE TABLE IF NOT EXISTS sync_log (
  id INTEGER PRIMARY KEY, company_id INTEGER, ts TEXT, kind TEXT, detail TEXT,
  ms INTEGER, bytes INTEGER, vouchers INTEGER);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
-- billed item lines (from the inventory lines ON INVOICES, never a stock position).
-- kind 'S' = Sales (+) and Credit Note (-, sales return); kind 'P' = Purchase (+)
-- and Debit Note (-, purchase return). qty/amt are signed accordingly; amt is the
-- item value on the bill (before GST). Delivery/receipt notes, orders, stock
-- journals, physical stock etc. are never stored here.
CREATE TABLE IF NOT EXISTS inv_lines (
  company_id INTEGER NOT NULL, master_id INTEGER NOT NULL, date INTEGER NOT NULL, kind TEXT NOT NULL,
  item TEXT NOT NULL, qty REAL, unit TEXT, amt REAL, party TEXT, vtype TEXT);
CREATE INDEX IF NOT EXISTS ix_il_vch  ON inv_lines(company_id, master_id);
CREATE INDEX IF NOT EXISTS ix_il_date ON inv_lines(company_id, kind, date);
CREATE INDEX IF NOT EXISTS ix_il_item ON inv_lines(company_id, kind, item, date);
-- months whose invoices were read from Tally WITH their item lines (so "no item
-- lines" can be told apart from "item lines not fetched yet")
CREATE TABLE IF NOT EXISTS inv_months (
  company_id INTEGER NOT NULL, ym INTEGER NOT NULL, synced_at TEXT, PRIMARY KEY (company_id, ym));
-- closing stock values per company per date (normally month-ends). Tally's
-- trial balance does not carry closing stock, so values come either from a
-- manual entry on the dashboard (source 'manual') or from a separate request
-- for the Stock-in-Hand group's closing balance (source 'tally'). One row per
-- source, so removing a manual value falls back to the Tally value.
CREATE TABLE IF NOT EXISTS closing_stock (
  company_id INTEGER NOT NULL, as_of INTEGER NOT NULL, source TEXT NOT NULL, value REAL NOT NULL,
  note TEXT, updated_at TEXT, PRIMARY KEY (company_id, as_of, source));
CREATE TABLE IF NOT EXISTS vtypes (
  company_id INTEGER NOT NULL, name TEXT NOT NULL, parent TEXT, base TEXT, accounting INTEGER,
  PRIMARY KEY (company_id, name));
