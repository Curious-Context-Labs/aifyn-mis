# -*- coding: utf-8 -*-
"""Logging that never writes bodies, phone numbers or tokens (WORKPLAN P2-4).

Request logs carry only method, path template, status and time. Every message also passes through scrub(), which
masks bearer tokens / secrets, long digit runs (phone numbers, chat ids, amounts) and e-mail addresses."""
import logging
import re

_RULES = [
    (re.compile(r"(?i)(bearer\s+)[^\s,;]+"), r"\1***"),
    (re.compile(r"\bbot\d+:[A-Za-z0-9_-]{20,}"), "bot***"),                      # Telegram bot token in a URL
    (re.compile(r"(?i)\b(token|secret|password|key|signature)(\"?\s*[:=]\s*\"?)[^\s,;\"&]+"), r"\1\2***"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "***@***"),
    (re.compile(r"\+?\d[\d\s-]{5,}\d"), "***"),                                  # phone numbers, ids, amounts
]


def scrub(text):
    s = str(text)
    for rx, rep in _RULES:
        s = rx.sub(rep, s)
    return s


class ScrubFilter(logging.Filter):
    def filter(self, record):
        record.msg = scrub(record.getMessage())
        record.args = ()
        return True


def get_logger(name="aifyn"):
    log = logging.getLogger(name)
    if not any(isinstance(f, ScrubFilter) for f in log.filters):
        log.addFilter(ScrubFilter())
    if not log.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
        log.propagate = False
    return log
