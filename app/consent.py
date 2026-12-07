# -*- coding: utf-8 -*-
"""The owner's consent for every feature that sends anything off this PC (WORKPLAN P2-2).

Kept in data/consent.json on this computer:
    {"features": {"telegram": {"granted": true, "at": "2026-12-07T10:00:00", "text_version": 1}, ...},
     "confirmed": true}
Every such feature calls allowed(feature) right before it sends; withdrawing consent stops it at once.

Installs from before this file existed: features that were already switched on keep working (they are written
down as granted with text_version 0 the first time the app starts) and "confirmed" is false, so /v2 shows a
banner asking the owner to look at the tick boxes once. Switching a feature on later needs its tick box.
A fresh install (no consent file and no books) is sent to the first-run setup page (/first-run).
"""
import datetime as dt
import json
import os
import threading

TEXT_VERSION = 1
# feature -> (label, what leaves the PC and where it goes, in plain words)
FEATURES = {
    "telegram": ("Telegram (your own bot)",
                 "Questions people ask the bot and the answers (figures, party names) go through Telegram's servers "
                 "(api.telegram.org) to the phones you connect. Daily briefs and alerts too."),
    "relay": ("AiFyn bot (Telegram / WhatsApp through AiFyn)",
              "Questions and answers pass through AiFyn's message relay (in India) to Telegram or WhatsApp. "
              "AiFyn deletes each message once it is delivered (24 hours at most) and keeps no copy."),
    "whatsapp": ("WhatsApp (your own number)",
                 "Questions and answers (figures, party names) go through Meta's WhatsApp servers "
                 "(graph.facebook.com) to the phones you connect."),
    "sheet": ("Google Sheet backup",
              "The activity log (who asked what, the answer, time) is copied to your own Google Sheet "
              "(script.google.com, your Google account)."),
    "ai": ("AI help for unusual questions",
           "When the built-in rules can't answer, the question is sent to AiFyn with every name and amount replaced "
           "by a placeholder (PARTY_1, AMOUNT_1). The answer is worked out on this PC; the AI never sees your figures."),
    "heartbeat": ("Health check-in",
                  "Every 6 hours: app version, how many books, when each last synced, error counts. "
                  "No names, amounts or phone numbers. Sent to AiFyn so we can spot problems early."),
    "updates": ("Automatic updates",
                "The app asks AiFyn for a newer version (sends only the version number) and downloads it."),
}


def _now():
    return dt.datetime.now().replace(microsecond=0).isoformat()


class Consent:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()

    def exists(self):
        return os.path.exists(self.path)

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        d["features"] = {k: v for k, v in (d.get("features") or {}).items() if k in FEATURES and isinstance(v, dict)}
        d.setdefault("confirmed", False)
        return d

    def _save(self, d):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)

    def allowed(self, feature):
        """True only if the owner ticked this feature's box (or it was on before consent existed)."""
        return bool(self.load()["features"].get(feature, {}).get("granted"))

    def set(self, choices, confirm=True):
        """choices = {feature: bool}. Records the tick boxes; confirm=True also clears the "please confirm" banner."""
        with self._lock:
            d = self.load()
            for k, v in (choices or {}).items():
                if k not in FEATURES:
                    raise ValueError(f"unknown feature: {k}")
                d["features"][k] = {"granted": bool(v), "at": _now(), "text_version": TEXT_VERSION}
            if confirm:
                d["confirmed"] = True
            self._save(d)
            return d

    def grant(self, feature):
        """One feature switched on from its own setup page with its tick box."""
        return self.set({feature: True}, confirm=False)

    def adopt_existing(self, enabled):
        """First start after the update on an install that already has books: features that were already on keep
        working (text_version 0) and the owner is asked to confirm once. Does nothing if the file exists."""
        with self._lock:
            if self.exists():
                return False
            d = {"features": {k: {"granted": True, "at": _now(), "text_version": 0}
                              for k, on in (enabled or {}).items() if on and k in FEATURES},
                 "confirmed": False}
            self._save(d)
            return True

    def needs_confirm(self):
        return self.exists() and not self.load()["confirmed"]

    def public(self):
        d = self.load()
        return {"features": [{"key": k, "label": lab, "text": txt,
                              "granted": bool(d["features"].get(k, {}).get("granted")),
                              "at": d["features"].get(k, {}).get("at"),
                              "text_version": d["features"].get(k, {}).get("text_version")}
                             for k, (lab, txt) in FEATURES.items()],
                "confirmed": bool(d["confirmed"]), "exists": self.exists(), "text_version": TEXT_VERSION}


_DEFAULT = Consent(os.path.join(os.environ.get("AIFYN_DATA_DIR") or
                                os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"), "consent.json"))


def default():
    return _DEFAULT


def use(path):
    """Points the module-level helpers at another file (tests, AIFYN_DATA_DIR later)."""
    global _DEFAULT
    _DEFAULT = Consent(path)
    return _DEFAULT


def allowed(feature):
    """Call this right before sending anything off the PC for `feature`."""
    return _DEFAULT.allowed(feature)
