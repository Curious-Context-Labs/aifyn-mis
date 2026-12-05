# -*- coding: utf-8 -*-
"""MIS Tool by AiFyn (distribution name ``aifyn-mis``).

The modules in this folder import each other by plain name (``import warehouse``), exactly as when the tool is
started from here with ``py mis.py`` / "OPEN MIS.bat". So that ``import app.mis`` (or ``app.qa3`` …) works the same
way, importing the package puts this folder on ``sys.path``, as ``mis.py`` itself already does. Nothing else runs.
"""
import os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
