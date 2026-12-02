# CLAUDE.md – AiFyn MIS Tool (repo rules)

Read this, then `docs/ARCHITECTURE.md`, `WORKPLAN.md` and `PROGRESS.md` before doing anything.

## What this is

A local, read-only management MIS for Indian businesses on TallyPrime: dashboard (v2 design), "Ask your books"
Q&A in English / Hinglish, ratios, Telegram briefs. Written by a CA (domain expert, not a software engineer).
**Every feature, screen and question in it is wanted and must keep working.** We are productionizing it:
same behaviour, proper structure. Product and branding: **AiFyn** ("MIS Tool by AiFyn") everywhere.

## Non-negotiable rules

1. **Behaviour must not change** unless a WORKPLAN task says so. The snapshot tests (`app/_tests/snapshots/`,
   once built) are the proof. Never edit a snapshot to make a test pass; if a snapshot must change, the task must
   say why and PROGRESS.md must record it.
2. **No client data in the repo, ever.** No real company, party, ledger, person or phone names, no figures from
   real books, no databases. Tests use synthetic books only. Placeholder names in use: Acme Trading, Alpha Plywood,
   Beta Infra, Gamma Industries, Delta, Epsilon, Zeta, Omega Foods, Client B Beverages, Client C Infra, "Owner Person".
3. **Tally is read-only.** Never send import/alter/delete XML to Tally.
4. **Client data never leaves the client's PC.** Code must not add any outbound network call except those listed in
   `docs/ARCHITECTURE.md`. Logs must never contain amounts, ledger/party names or phone numbers.
5. A figure a source can't provide is "not available" with a reason, never ₹0 (applies to new code; changing
   existing outputs needs a WORKPLAN task).
6. Follow the global guidelines: think before coding, simplest code that works, surgical changes, verify with tests.
   Match the existing style. Don't refactor what a task doesn't ask for.

## Unattended runs (scheduled cloud sessions)

- Work only on branch **`dev`**. Never push to `main`, never merge, never force-push, never rewrite history.
- Take the **first task in WORKPLAN.md that PROGRESS.md does not mark done**. Do one task (or a clearly
  marked part of one) per run, then stop.
- Before committing: run the full test command in WORKPLAN.md. Commit only when it is at least as green as the
  baseline in PROGRESS.md. Small commits, clear messages, ending with the Co-Authored-By line.
- At the end of every run, update **PROGRESS.md**: task id, what changed, test results (counts), what's next, and
  anything uncertain. Push `dev` and make sure one PR `dev → main` exists (open it if missing; update its body
  with a short summary). Do not merge it.
- If a task needs a decision, an account, a secret, a paid service or anything outside this repo, or you are
  unsure what the owner would want: **stop, write it under "Blocked / questions" in PROGRESS.md**, push, and end.
- Don't install system software or change CI secrets. Python packages listed in WORKPLAN.md are allowed.

## Running locally

```
cd app
python3 mis.py --no-browser --no-sync         # serves http://127.0.0.1:8766 (/v2 = new design)
python3 _tests/test_ux.py                     # tests are plain scripts / unittest files
```
Tests that need real books (`MIS_TEST_DB`) skip or fail without one; that is expected and recorded in PROGRESS.md.
