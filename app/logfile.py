# -*- coding: utf-8 -*-
"""The log file of an installed MIS: pythonw.exe has no console, so what the app would print goes to
<data folder>/logs/mis.log on this PC (never sent anywhere). Tokens and runs of 5+ digits (amounts, phone numbers)
are masked. At 2 MB the file becomes mis.old.log and a new one starts."""
import datetime as dt
import os
import re
import threading

MAX_BYTES = 2_000_000


def mask(s):
    s = re.sub(r"\d{5,15}:[A-Za-z0-9_-]{30,64}", "***", s)      # Telegram bot token
    return re.sub(r"\d[\d,]{3,}\d(?:\.\d+)?", "#", s)


class LogFile:
    encoding = "utf-8"

    def __init__(self, folder):
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, "mis.log")
        self._lock, self._line_start = threading.Lock(), True
        self._f = open(self.path, "a", encoding="utf-8", errors="replace")

    def write(self, s):
        with self._lock:
            if self._f.tell() > MAX_BYTES:
                self._f.close()
                os.replace(self.path, os.path.join(os.path.dirname(self.path), "mis.old.log"))
                self._f = open(self.path, "a", encoding="utf-8", errors="replace")
            for part in mask(s).splitlines(True):
                if self._line_start:
                    self._f.write(dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S "))
                self._f.write(part)
                self._line_start = part.endswith("\n")
            self._f.flush()
        return len(s)

    def flush(self):
        pass

    def isatty(self):
        return False
