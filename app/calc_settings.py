# -*- coding: utf-8 -*-
"""How figures are worked out: per-client calculation settings (WORKPLAN P2-1).

Kept in data/calc_settings.json on this computer:
    {"defaults": {"overdue_after_days": 90, ...}, "companies": {"<company id>": {"gst_in_sales": "including"}}}
Install-wide defaults, which each company can override. Every default is what the app did before this file
existed, so a missing or empty file changes nothing.

Wired today (changing them moves figures):
- gst_in_sales: "excluding" (default) or "including" - P&L sales (Analytics.pl) add the GST credited in the
  same sales vouchers. Gross / net profit stay worked out on sales without GST.
- overdue_after_days: 90 (default), 30, 60 or 180 - the "overdue" figure on the Customers / Suppliers screens.
- expiry_window_days: 90 (default) - books without the "stock" capability show it as not available.
Stored and shown as "coming soon" (no clean place to hook them in yet, see PROGRESS.md P2-1):
- ageing_method ("fifo" is what every screen does today; "bill_wise" needs bill allocations from the books),
- financial_year_start_month (April is assumed in many places),
- returns_treatment (credit / debit notes are netted off sales / purchases today).
"""
import hashlib
import json
import os
import threading

DEFAULTS = {
    "gst_in_sales": "excluding",
    "overdue_after_days": 90,
    "ageing_method": "fifo",
    "financial_year_start_month": 4,
    "returns_treatment": "netted",
    "expiry_window_days": 90,
}
CHOICES = {
    "gst_in_sales": ("excluding", "including"),
    "overdue_after_days": (30, 60, 90, 180),
    "ageing_method": ("fifo", "bill_wise"),
    "financial_year_start_month": tuple(range(1, 13)),
    "returns_treatment": ("netted", "separate"),
}
WIRED = ("gst_in_sales", "overdue_after_days", "expiry_window_days")
LABELS = {
    "gst_in_sales": "Sales shown excluding or including GST",
    "overdue_after_days": "A bill counts as overdue after (days)",
    "ageing_method": "Ageing method (FIFO: payments clear the oldest bills first)",
    "financial_year_start_month": "Financial year starts in month",
    "returns_treatment": "Credit / debit notes",
    "expiry_window_days": "Stock expiring within (days)",
}
NO_EXPIRY = "not available: these books have no batch/expiry data"


def _clean(key, v):
    """The value if it is allowed for key, else None."""
    if key not in DEFAULTS:
        return None
    if key == "expiry_window_days":
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
        return v if 1 <= v <= 3650 else None
    want = CHOICES[key]
    if isinstance(want[0], int):
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
    return v if v in want else None


class CalcSettings:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._mt = None
        self._d = {"defaults": {}, "companies": {}}

    def load(self):
        """The stored settings (re-read when the file changes); bad or unknown values are ignored."""
        with self._lock:
            try:
                st = os.stat(self.path)
                mt = (st.st_mtime_ns, st.st_size)      # size too: Windows file times are coarse
            except OSError:
                mt = None
            if mt != self._mt:
                d = {}
                if mt is not None:
                    try:
                        with open(self.path, encoding="utf-8") as f:
                            d = json.load(f)
                    except (OSError, ValueError):
                        d = {}
                d = d if isinstance(d, dict) else {}
                out = {"defaults": {}, "companies": {}}
                for k, v in (d.get("defaults") or {}).items():
                    if _clean(k, v) is not None:
                        out["defaults"][k] = _clean(k, v)
                for cid, vals in (d.get("companies") or {}).items():
                    vals = {k: _clean(k, v) for k, v in (vals or {}).items() if _clean(k, v) is not None}
                    if vals:
                        out["companies"][str(cid)] = vals
                self._d, self._mt = out, mt
            return json.loads(json.dumps(self._d))

    def get(self, key, company_id=None):
        """Effective value for one company (its override, else the install-wide default, else today's rule)."""
        d = self.load()
        if company_id is not None and key in d["companies"].get(str(company_id), {}):
            return d["companies"][str(company_id)][key]
        return d["defaults"].get(key, DEFAULTS[key])

    def for_cids(self, key, cids):
        """Value for a combined view: the companies' value when they all agree, else the install-wide default."""
        vals = {self.get(key, c) for c in cids or ()}
        return vals.pop() if len(vals) == 1 else self.get(key)

    def version(self):
        """Short fingerprint of the settings; part of the figures' cache key, so a change shows at once."""
        d = self.load()
        if not d["defaults"] and not d["companies"]:
            return ""
        return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:12]

    def save(self, values, company_id=None):
        """Sets values for the install (company_id None) or one company. A value of None (or "") removes the
        company's override / resets the default. Raises ValueError for an unknown key or a value not allowed."""
        d = self.load()
        tgt = d["defaults"] if company_id in (None, "") else d["companies"].setdefault(str(int(company_id)), {})
        for k, v in (values or {}).items():
            if k not in DEFAULTS:
                raise ValueError(f"unknown setting: {k}")
            if v in (None, ""):
                tgt.pop(k, None)
                continue
            c = _clean(k, v)
            if c is None:
                raise ValueError(f"value not allowed for {k}")
            tgt[k] = c
        d["companies"] = {k: v for k, v in d["companies"].items() if v}
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)
        with self._lock:
            self._mt = None
        return self.load()

    def public(self, companies=()):
        """For the Owner settings page: defaults, overrides, choices, which are wired, and per-company notes."""
        d = self.load()
        notes = {}
        for c in companies or ():
            caps = (c.get("capabilities") or "") if isinstance(c, dict) else ""
            if "stock" not in caps.split(","):
                notes[str(c["id"])] = {"expiry_window_days": NO_EXPIRY}
        return {"defaults": dict(DEFAULTS, **d["defaults"]), "today": DEFAULTS, "companies": d["companies"],
                "choices": {k: list(v) for k, v in CHOICES.items()}, "wired": list(WIRED), "labels": LABELS,
                "notes": notes}
