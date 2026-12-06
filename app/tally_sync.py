# -*- coding: utf-8 -*-
"""The Tally sync engine moved to connectors/tally/sync.py (WORKPLAN P1-6).
This name stays so every existing `import tally_sync` keeps working: it IS that module (same object)."""
import sys

from connectors.tally import sync as _sync

sys.modules[__name__] = _sync
