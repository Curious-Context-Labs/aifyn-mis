-- 0003 (WORKPLAN P4-2): read-only business views for AI-written SELECTs (the only things the query guard lets
-- them read). Views hold no data. Plain-English column descriptions: app/qa_views.py (kept in step by a test).
-- Signs: in journal lines and balances + = debit, - = credit. Elsewhere amounts are positive as named.
-- Dates: `date` = 'YYYY-MM-DD' text, `ymd` = the same date as the integer YYYYMMDD (faster to filter on).
CREATE VIEW IF NOT EXISTS v_companies AS
  SELECT c.id AS company_id, c.name AS company_name, c.short AS short_name,
         CASE WHEN c.books_from > 0 THEN printf('%04d-%02d-%02d', c.books_from / 10000, c.books_from / 100 % 100,
              c.books_from % 100) END AS books_from,
         CASE WHEN c.last_vch_date > 0 THEN printf('%04d-%02d-%02d', c.last_vch_date / 10000,
              c.last_vch_date / 100 % 100, c.last_vch_date % 100) END AS last_voucher_date
  FROM companies c WHERE c.enabled = 1;

CREATE VIEW IF NOT EXISTS v_ledgers AS
  SELECT l.id AS ledger_id, l.company_id, l.name AS ledger_name, l.parent AS group_name,
         l.primary_group, l.category, l.is_cash AS is_cash_or_bank, COALESCE(l.opening, 0) AS opening_balance
  FROM ledgers l;

CREATE VIEW IF NOT EXISTS v_journal_lines AS
  SELECT e.company_id, e.master_id AS voucher_id,
         printf('%04d-%02d-%02d', e.date / 10000, e.date / 100 % 100, e.date % 100) AS date, e.date AS ymd,
         v.vtype AS voucher_type, v.vno AS voucher_no, v.party AS party,
         l.id AS ledger_id, l.name AS ledger_name, l.parent AS group_name, l.category,
         e.amt AS amount, CASE WHEN e.amt > 0 THEN e.amt ELSE 0 END AS debit,
         CASE WHEN e.amt < 0 THEN -e.amt ELSE 0 END AS credit
  FROM entries e JOIN ledgers l ON l.id = e.ledger_id
  JOIN vouchers v ON v.company_id = e.company_id AND v.master_id = e.master_id;

CREATE VIEW IF NOT EXISTS v_sales AS
  SELECT e.company_id, e.master_id AS voucher_id,
         printf('%04d-%02d-%02d', e.date / 10000, e.date / 100 % 100, e.date % 100) AS date, e.date AS ymd,
         v.vtype AS voucher_type, v.vno AS voucher_no, v.party AS party, -SUM(e.amt) AS amount,
         COALESCE((SELECT -SUM(t.amt) FROM entries t JOIN ledgers tl ON tl.id = t.ledger_id
                   WHERE t.company_id = e.company_id AND t.master_id = e.master_id AND tl.category = 'tax'), 0) AS gst_amount
  FROM entries e JOIN ledgers l ON l.id = e.ledger_id AND l.category = 'sales'
  JOIN vouchers v ON v.company_id = e.company_id AND v.master_id = e.master_id
  GROUP BY e.company_id, e.master_id;

CREATE VIEW IF NOT EXISTS v_purchases AS
  SELECT e.company_id, e.master_id AS voucher_id,
         printf('%04d-%02d-%02d', e.date / 10000, e.date / 100 % 100, e.date % 100) AS date, e.date AS ymd,
         v.vtype AS voucher_type, v.vno AS voucher_no, v.party AS party, SUM(e.amt) AS amount,
         COALESCE((SELECT SUM(t.amt) FROM entries t JOIN ledgers tl ON tl.id = t.ledger_id
                   WHERE t.company_id = e.company_id AND t.master_id = e.master_id AND tl.category = 'tax'), 0) AS gst_amount
  FROM entries e JOIN ledgers l ON l.id = e.ledger_id AND l.category = 'purchase'
  JOIN vouchers v ON v.company_id = e.company_id AND v.master_id = e.master_id
  GROUP BY e.company_id, e.master_id;

CREATE VIEW IF NOT EXISTS v_receipts AS
  SELECT e.company_id, e.master_id AS voucher_id,
         printf('%04d-%02d-%02d', e.date / 10000, e.date / 100 % 100, e.date % 100) AS date, e.date AS ymd,
         v.vtype AS voucher_type, v.vno AS voucher_no, l.id AS ledger_id, l.name AS received_from,
         l.parent AS group_name, l.category, -e.amt AS amount
  FROM entries e JOIN ledgers l ON l.id = e.ledger_id AND l.is_cash = 0
  JOIN vouchers v ON v.company_id = e.company_id AND v.master_id = e.master_id
  WHERE e.amt < 0 AND EXISTS (SELECT 1 FROM entries c JOIN ledgers cl ON cl.id = c.ledger_id
                              WHERE c.company_id = e.company_id AND c.master_id = e.master_id AND cl.is_cash = 1);

CREATE VIEW IF NOT EXISTS v_payments AS
  SELECT e.company_id, e.master_id AS voucher_id,
         printf('%04d-%02d-%02d', e.date / 10000, e.date / 100 % 100, e.date % 100) AS date, e.date AS ymd,
         v.vtype AS voucher_type, v.vno AS voucher_no, l.id AS ledger_id, l.name AS paid_to,
         l.parent AS group_name, l.category, e.amt AS amount
  FROM entries e JOIN ledgers l ON l.id = e.ledger_id AND l.is_cash = 0
  JOIN vouchers v ON v.company_id = e.company_id AND v.master_id = e.master_id
  WHERE e.amt > 0 AND EXISTS (SELECT 1 FROM entries c JOIN ledgers cl ON cl.id = c.ledger_id
                              WHERE c.company_id = e.company_id AND c.master_id = e.master_id AND cl.is_cash = 1);

CREATE VIEW IF NOT EXISTS v_ledger_balances AS
  SELECT l.id AS ledger_id, l.company_id, l.name AS ledger_name, l.parent AS group_name, l.category,
         COALESCE(l.opening, 0) AS opening_balance, COALESCE(l.opening, 0) + COALESCE(m.moved, 0) AS closing_balance
  FROM ledgers l LEFT JOIN (SELECT ledger_id, SUM(amt) AS moved FROM entries GROUP BY ledger_id) m
    ON m.ledger_id = l.id;

CREATE VIEW IF NOT EXISTS v_party_balances AS
  SELECT ledger_id, company_id, ledger_name AS party, group_name,
         CASE category WHEN 'debtors' THEN 'customer' ELSE 'supplier' END AS party_type,
         closing_balance AS balance,
         CASE WHEN closing_balance > 0 THEN closing_balance ELSE 0 END AS they_owe_us,
         CASE WHEN closing_balance < 0 THEN -closing_balance ELSE 0 END AS we_owe_them
  FROM v_ledger_balances WHERE category IN ('debtors', 'creditors');

CREATE VIEW IF NOT EXISTS v_outstanding_bills AS
  SELECT b.company_id, b.party, l.id AS ledger_id,
         CASE l.category WHEN 'debtors' THEN 'customer' WHEN 'creditors' THEN 'supplier' ELSE 'other' END AS party_type,
         b.name AS bill_ref,
         CASE WHEN b.bill_date > 0 THEN printf('%04d-%02d-%02d', b.bill_date / 10000, b.bill_date / 100 % 100,
              b.bill_date % 100) END AS bill_date,
         b.bill_date AS bill_ymd, b.amount AS amount, b.credit_period,
         CASE WHEN b.bill_date > 0 THEN CAST(julianday(date('now', 'localtime')) - julianday(printf('%04d-%02d-%02d',
              b.bill_date / 10000, b.bill_date / 100 % 100, b.bill_date % 100)) AS INTEGER) END AS age_days
  FROM bills b LEFT JOIN ledgers l ON l.company_id = b.company_id AND l.name = b.party;

CREATE VIEW IF NOT EXISTS v_item_lines AS
  SELECT i.company_id, i.master_id AS voucher_id,
         printf('%04d-%02d-%02d', i.date / 10000, i.date / 100 % 100, i.date % 100) AS date, i.date AS ymd,
         CASE i.kind WHEN 'S' THEN 'sale' ELSE 'purchase' END AS kind, i.vtype AS voucher_type,
         i.item AS item, i.qty AS quantity, i.unit, i.amt AS amount, i.party
  FROM inv_lines i;

CREATE VIEW IF NOT EXISTS v_expenses AS
  SELECT e.company_id, e.master_id AS voucher_id,
         printf('%04d-%02d-%02d', e.date / 10000, e.date / 100 % 100, e.date % 100) AS date, e.date AS ymd,
         CASE l.category WHEN 'dexp' THEN 'direct' ELSE 'indirect' END AS expense_type,
         l.parent AS expense_head, l.id AS ledger_id, l.name AS ledger_name, e.amt AS amount
  FROM entries e JOIN ledgers l ON l.id = e.ledger_id AND l.category IN ('dexp', 'iexp');
