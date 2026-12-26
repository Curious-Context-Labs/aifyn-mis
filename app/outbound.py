# -*- coding: utf-8 -*-
"""The one place that makes HTTP calls to outside this PC (WORKPLAN P2-3).

Every allowed destination is listed in DESTINATIONS (name, host, what is sent, which consent it needs). A call to a
destination whose consent is not ticked is refused before anything is sent. Each call is logged as metadata only
(time, destination, bytes out / in, ok or the error's kind) in a ring buffer of the last 500 calls, shown on the
/transparency page. Never logged: bodies, URLs (bot tokens live in Telegram URLs), names, amounts, phone numbers.

Talking to Tally (localhost) is not here: the Tally connector does that and never leaves the PC.
_tests/test_outbound.py fails if any other module opens a connection itself.
"""
import collections
import datetime as dt
import threading
import urllib.request

import consent

DESTINATIONS = {
    "telegram": {"name": "Telegram Bot API", "host": "api.telegram.org", "consent": "telegram",
                 "sends": "Questions people ask the bot, the answers (figures, party names), charts, daily briefs."},
    "whatsapp": {"name": "WhatsApp Cloud API (Meta)", "host": "graph.facebook.com", "consent": "whatsapp",
                 "sends": "Replies to people who message your WhatsApp number (figures, party names), charts."},
    "sheet": {"name": "Your Google Sheet (Apps Script)", "host": "script.google.com", "consent": "sheet",
              "sends": "Activity log rows: date, time, person, company, question, answer, time taken."},
    "aifyn_licence": {"name": "AiFyn licence service", "host": "AiFyn cloud (config.json aifyn_cloud_url)",
                      "consent": None,
                      "sends": "Licence key and a fingerprint of this PC (a hash; no names). Only when you activate, "
                               "then once a day to renew the licence file."},
    "aifyn_heartbeat": {"name": "AiFyn health check-in", "host": "AiFyn cloud (config.json aifyn_cloud_url)",
                        "consent": "heartbeat",
                        "sends": "Every 6 hours: app version, OS, uptime, number of books, when each last synced, "
                                 "error counts. No names, amounts or phone numbers."},
    "aifyn_updates": {"name": "AiFyn updates", "host": "AiFyn cloud + the package's HTTPS address (Vercel Blob)",
                      "consent": "updates",
                      "sends": "The app's version number and update channel; downloads the new version."},
    "aifyn_relay": {"name": "AiFyn bot relay (Telegram / WhatsApp)", "host": "AiFyn cloud (config.json aifyn_cloud_url)",
                    "consent": "relay",
                    "sends": "Replies to people who message the AiFyn bot (figures, party names), charts, daily briefs; "
                             "collects their questions and voice notes. Deleted by AiFyn once delivered."},
    "aifyn_ai": {"name": "AiFyn AI help (unusual questions)", "host": "AiFyn cloud (config.json aifyn_cloud_url)",
                 "consent": "ai",
                 "sends": "Only a question the built-in rules can't answer, with names, amounts and dates replaced by "
                          "placeholders (PARTY_1, AMOUNT_1), plus a description of the report tables. Never figures "
                          "or results; the query it sends back runs on this PC."},
    "ollama": {"name": "Local AI (Ollama, if switched on in config.json)", "host": "127.0.0.1:11434 (this PC)",
               "consent": None,
               "sends": "The question, to a model running on this PC. Off by default."},
}
MAX_LOG = 500
_LOG = collections.deque(maxlen=MAX_LOG)
_LOCK = threading.Lock()


class NotAllowed(PermissionError):
    """The destination is unknown, or its feature is not ticked in Owner settings → What leaves this PC."""


def _record(dest, out_bytes, in_bytes, ok, error=""):
    with _LOCK:
        _LOG.append({"at": dt.datetime.now().replace(microsecond=0).isoformat(), "dest": dest,
                     "name": DESTINATIONS[dest]["name"], "bytes_out": out_bytes, "bytes_in": in_bytes,
                     "ok": ok, "error": error})


class _Response:
    """Wraps urllib's response: counts the bytes read and logs the call once when closed."""

    def __init__(self, dest, resp, out_bytes):
        self._dest, self._r, self._out, self._in, self._done = dest, resp, out_bytes, 0, False

    def read(self, *a):
        b = self._r.read(*a)
        self._in += len(b)
        return b

    def __getattr__(self, k):
        return getattr(self._r, k)

    def close(self, ok=True, error=""):
        if not self._done:
            self._done = True
            _record(self._dest, self._out, self._in, ok, error)
        self._r.close()

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        self.close(et is None, et.__name__ if et else "")
        return False


def urlopen(dest, req, timeout=30, check_consent=True):
    """urllib.request.urlopen for an allowed destination. `req` is a URL or a urllib Request.
    check_consent=False only for a call that sends no business data (Telegram getMe, to check a token)."""
    d = DESTINATIONS.get(dest)
    if d is None:
        raise NotAllowed(f"unknown destination: {dest}")
    if check_consent and d["consent"] and not consent.allowed(d["consent"]):
        _record(dest, 0, 0, False, "no consent")
        raise NotAllowed(f"{d['name']}: not ticked in Owner settings (what leaves this PC)")
    data = getattr(req, "data", None)
    out = len(data) if isinstance(data, (bytes, bytearray)) else 0
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
    except Exception as ex:
        _record(dest, out, 0, False, type(ex).__name__)
        raise
    return _Response(dest, r, out)


def recent(limit=MAX_LOG):
    """The latest calls, newest first (metadata only)."""
    with _LOCK:
        return list(reversed(_LOG))[:limit]


def public():
    """For /transparency: destinations, consent state per feature, recent calls."""
    c = consent.default().public()
    granted = {f["key"]: f["granted"] for f in c["features"]}
    return {"destinations": [dict(v, key=k, allowed=(granted.get(v["consent"]) if v["consent"] else True))
                             for k, v in DESTINATIONS.items()],
            "consent": c, "calls": recent()}
