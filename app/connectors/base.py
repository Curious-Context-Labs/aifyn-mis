# -*- coding: utf-8 -*-
"""
connectors/base.py - the contract every data source implements (WORKPLAN P1-6)
==============================================================================
A connector copies books from one source (Tally today; Marg, SAP and others later) into the local warehouse.
The dashboard, Q&A and bots read only the warehouse, so a new source needs no change anywhere else.

Rules every connector follows (checked by _tests/connector_contract.py):
  * Read-only at the source: never create, alter or delete anything there.
  * Writes only into the warehouse tables (see v2_api.md), with the warehouse sign convention
    (amt > 0 = debit, amt < 0 = credit), and rebuilds the summaries for every month it touched.
  * Each book's `companies` row carries source = Connector.source, source_ref = the book's id at the source,
    capabilities = ",".join(Connector.capabilities).
  * full() is resumable and safe to repeat; incremental() copies only what changed; reconcile() removes
    records that were deleted at the source.
  * Client data never leaves the PC: a connector talks only to the source on this PC / office network.
"""

# What a source can provide. A figure that needs a capability the book lacks is "not available", never 0.
CAPABILITIES = ("accounts", "documents", "items", "stock")


class Connector:
    source = ""          # stored in companies.source, e.g. "tally"
    capabilities = ()    # subset of CAPABILITIES

    def __init__(self, wh):
        self.wh = wh

    def discover(self):
        """Books available at the source now: [{"name": ..., "source_ref": ...}, ...]."""
        raise NotImplementedError

    def full(self, only=None, today=None):
        """Copy every book (or only the names in `only`) completely. Resumable; repeating it changes nothing."""
        raise NotImplementedError

    def incremental(self, only=None, today=None):
        """Copy only what changed since the last copy. Returns [(book name, short message), ...]."""
        raise NotImplementedError

    def reconcile(self, only=None, today=None):
        """Compare with the source and remove what was deleted there. Returns [(book name, details), ...]."""
        raise NotImplementedError

    def status(self):
        """{"reachable": bool, "running": bool, "phase": str, "detail": str, "error": str, ...}"""
        raise NotImplementedError
