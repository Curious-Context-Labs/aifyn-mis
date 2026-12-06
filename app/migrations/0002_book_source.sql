-- 0002 (WORKPLAN P1-5): where each book comes from and what that source can provide.
-- source:       connector id ('tally' for every book so far)
-- source_ref:   the book's id at the source (for Tally, the company name as Tally reports it)
-- capabilities: comma list of accounts, documents, items, stock (what the source can provide)
-- enabled:      1 = synced and shown
ALTER TABLE companies ADD COLUMN source TEXT NOT NULL DEFAULT 'tally';
ALTER TABLE companies ADD COLUMN source_ref TEXT;
ALTER TABLE companies ADD COLUMN capabilities TEXT NOT NULL DEFAULT 'accounts,documents,items';
ALTER TABLE companies ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1;
UPDATE companies SET source_ref = name WHERE source_ref IS NULL;
