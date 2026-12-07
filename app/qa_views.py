# -*- coding: utf-8 -*-
"""The business views AI-written SQL may read (WORKPLAN P4-2), with a plain-English description of every column.

The views themselves are created by migrations/0003_business_views.sql and hold no data. These descriptions (never
any data) are what the PC sends to the AiFyn cloud with a masked question; a test keeps them in step with the views.
Bump VIEWS_VERSION whenever a view or a description changes (the cloud caches SQL per version).
"""

VIEWS_VERSION = 1

CATEGORIES = ("bank, cash, od (bank OD / CC), debtors (customers), creditors (suppliers), sales, purchase, "
              "dexp (direct expenses), iexp (indirect expenses), dinc (direct income), iinc (other income), "
              "tax (duties & taxes, GST, TDS), loans, capital, fixed (fixed assets), invest, adv (loans & advances "
              "given), deposits, stock, cur_assets, cur_liab, suspense, misc_asset, branch, pl, unknown")

_CID = "Company (book) id; see v_companies"
_VID = "Voucher id (unique within a company)"
_DATE = "Voucher date as 'YYYY-MM-DD'"
_YMD = "Voucher date as the number YYYYMMDD (use for date-range filters, e.g. ymd BETWEEN 20261001 AND 20261031)"
_VT = "Voucher type as named in the books (e.g. Sales, Purchase, Receipt, Payment, Journal, Credit Note)"
_VNO = "Voucher number"

VIEWS = {
    "v_companies": ("The companies (books) on this PC.", {
        "company_id": _CID,
        "company_name": "Company name",
        "short_name": "Short name shown on the dashboard",
        "books_from": "First date of the books as 'YYYY-MM-DD'",
        "last_voucher_date": "Date of the latest voucher as 'YYYY-MM-DD'",
    }),
    "v_ledgers": ("Every ledger (account) with its group and category.", {
        "ledger_id": "Ledger id",
        "company_id": _CID,
        "ledger_name": "Ledger name",
        "group_name": "The group the ledger sits under (e.g. Salary A/c, Sundry Debtors)",
        "primary_group": "The reserved top-level group (e.g. Indirect Expenses, Sundry Creditors)",
        "category": "Kind of ledger, one of: " + CATEGORIES,
        "is_cash_or_bank": "1 for cash, bank and bank OD / CC ledgers, else 0",
        "opening_balance": "Opening balance at the start of the books (+ = debit, - = credit)",
    }),
    "v_journal_lines": ("Every ledger line of every valid accounting voucher (cancelled and optional vouchers are "
                        "left out). The lines of one voucher add up to zero.", {
        "company_id": _CID, "voucher_id": _VID, "date": _DATE, "ymd": _YMD, "voucher_type": _VT, "voucher_no": _VNO,
        "party": "Party named on the voucher (may be empty)",
        "ledger_id": "Ledger id of this line",
        "ledger_name": "Ledger name of this line",
        "group_name": "Group of the ledger",
        "category": "Category of the ledger (see v_ledgers.category)",
        "amount": "Amount of the line: + = debit, - = credit",
        "debit": "Debit amount (0 for a credit line)",
        "credit": "Credit amount, positive (0 for a debit line)",
    }),
    "v_sales": ("One row per voucher with a sales line: the sales value of that voucher, excluding GST. Credit notes "
                "(sales returns) come out negative. SUM(amount) over a period = sales for the period.", {
        "company_id": _CID, "voucher_id": _VID, "date": _DATE, "ymd": _YMD, "voucher_type": _VT, "voucher_no": _VNO,
        "party": "Customer named on the voucher",
        "amount": "Sales value excluding GST (negative for returns)",
        "gst_amount": "GST and other duties on the same voucher",
    }),
    "v_purchases": ("One row per voucher with a purchase line: the purchase value of that voucher, excluding GST. "
                    "Debit notes (purchase returns) come out negative.", {
        "company_id": _CID, "voucher_id": _VID, "date": _DATE, "ymd": _YMD, "voucher_type": _VT, "voucher_no": _VNO,
        "party": "Supplier named on the voucher",
        "amount": "Purchase value excluding GST (negative for returns)",
        "gst_amount": "GST and other duties on the same voucher",
    }),
    "v_receipts": ("Money received into cash or bank: one row per non-cash ledger credited in a voucher that touches "
                   "cash/bank. Receipts from customers have category 'debtors'. Transfers between cash and bank "
                   "accounts are not receipts.", {
        "company_id": _CID, "voucher_id": _VID, "date": _DATE, "ymd": _YMD, "voucher_type": _VT, "voucher_no": _VNO,
        "ledger_id": "Ledger the money came from",
        "received_from": "Name of the ledger the money came from (customer, income, loan ...)",
        "group_name": "Group of that ledger",
        "category": "Category of that ledger (see v_ledgers.category)",
        "amount": "Amount received, positive",
    }),
    "v_payments": ("Money paid out of cash or bank: one row per non-cash ledger debited in a voucher that touches "
                   "cash/bank. Payments to suppliers have category 'creditors'. Transfers between cash and bank "
                   "accounts are not payments.", {
        "company_id": _CID, "voucher_id": _VID, "date": _DATE, "ymd": _YMD, "voucher_type": _VT, "voucher_no": _VNO,
        "ledger_id": "Ledger the money went to",
        "paid_to": "Name of the ledger the money went to (supplier, expense, tax, loan ...)",
        "group_name": "Group of that ledger",
        "category": "Category of that ledger (see v_ledgers.category)",
        "amount": "Amount paid, positive",
    }),
    "v_ledger_balances": ("Current balance of every ledger (opening balance + every voucher line so far).", {
        "ledger_id": "Ledger id", "company_id": _CID, "ledger_name": "Ledger name", "group_name": "Group of the ledger",
        "category": "Category of the ledger (see v_ledgers.category)",
        "opening_balance": "Opening balance (+ = debit, - = credit)",
        "closing_balance": "Balance now (+ = debit, - = credit)",
    }),
    "v_party_balances": ("Current balance of every customer and supplier ledger.", {
        "ledger_id": "Ledger id", "company_id": _CID, "party": "Customer or supplier name",
        "group_name": "Group of the ledger",
        "party_type": "'customer' (Sundry Debtors) or 'supplier' (Sundry Creditors)",
        "balance": "Balance now (+ = debit, - = credit)",
        "they_owe_us": "Amount the party owes us (debit balance), else 0",
        "we_owe_them": "Amount we owe the party (credit balance), else 0",
    }),
    "v_outstanding_bills": ("Pending bills per party as the books' bill-wise details report them, with their age.", {
        "company_id": _CID, "party": "Party name", "ledger_id": "Ledger id of the party (may be empty)",
        "party_type": "'customer', 'supplier' or 'other'",
        "bill_ref": "Bill reference / number",
        "bill_date": "Bill date as 'YYYY-MM-DD'",
        "bill_ymd": "Bill date as the number YYYYMMDD",
        "amount": "Pending amount of the bill (+ = receivable / debit, - = payable / credit)",
        "credit_period": "Credit period written on the bill (e.g. '30 Days'), may be empty",
        "age_days": "Days from the bill date to today",
    }),
    "v_item_lines": ("Billed item lines from sales and purchase invoices (not stock positions). Returns come out "
                     "negative.", {
        "company_id": _CID, "voucher_id": _VID, "date": _DATE, "ymd": _YMD,
        "kind": "'sale' (sales invoices and credit notes) or 'purchase' (purchase bills and debit notes)",
        "voucher_type": _VT, "item": "Item (stock item) name", "quantity": "Quantity (negative for returns)",
        "unit": "Unit of quantity", "amount": "Item value on the bill before GST (negative for returns)",
        "party": "Party on the bill",
    }),
    "v_expenses": ("Expense lines (direct and indirect expenses) by expense head.", {
        "company_id": _CID, "voucher_id": _VID, "date": _DATE, "ymd": _YMD,
        "expense_type": "'direct' or 'indirect'",
        "expense_head": "The group the expense ledger sits under (e.g. Salary A/c, Office Expenses)",
        "ledger_id": "Expense ledger id", "ledger_name": "Expense ledger name",
        "amount": "Expense amount (+ = expense booked, - = reversed)",
    }),
}


def describe():
    """The view descriptions as plain data (what goes to the cloud with a masked question)."""
    return {"version": VIEWS_VERSION,
            "views": [{"name": n, "description": d, "columns": [{"name": c, "description": t} for c, t in cols.items()]}
                      for n, (d, cols) in VIEWS.items()]}
