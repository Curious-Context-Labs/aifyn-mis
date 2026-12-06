# -*- coding: utf-8 -*-
"""TallyPrime connector (WORKPLAN P1-6): the existing sync engine (sync.py, moved from tally_sync.py) behind the
connector contract in connectors/base.py. Read-only: only Export requests are ever sent to Tally."""
from connectors.base import Connector
from connectors.tally import sync as S


class TallyConnector(Connector):
    source = "tally"
    capabilities = ("accounts", "documents", "items")

    def __init__(self, wh, cfg=None, client=None, engine=None, log=print):
        super().__init__(wh)
        self.engine = engine or S.SyncEngine(wh, cfg, client=client, log=log)

    def discover(self):
        return [dict(c, source_ref=c["name"]) for c in self.engine.companies_in_tally()]

    def full(self, only=None, today=None):
        return self.engine.backfill(today=today, only=only)

    def incremental(self, only=None, today=None):
        return self.engine.incremental(today=today, only=only)

    def reconcile(self, only=None, today=None):
        return self.engine.deep_check(today=today, only=only)

    def status(self):
        return dict(self.engine.status, reachable=self.engine.tally_up())
