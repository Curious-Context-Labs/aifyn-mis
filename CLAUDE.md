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
- Start with `git pull` on `dev`. Take the **first task in WORKPLAN.md that PROGRESS.md does not mark done**
  (or finish one marked "partial"). **Keep going, task after task, for the whole run.** Don't stop after one
  task. The owner wants the plan finished as fast as possible.
- **After each task** (or a clearly marked part of a big one): run the full test command in WORKPLAN.md. Commit
  only when it is at least as green as the last PROGRESS.md entry. Update PROGRESS.md (task id, what changed,
  test counts, anything uncertain) and push `dev` straight away, so no work is lost if the run ends suddenly. If
  the push is rejected, `git pull --rebase`, re-run the tests and push again. Small commits, clear messages,
  ending with the Co-Authored-By line.
- Make sure one PR `dev → main` exists (open it if missing; keep its body a short summary of what's in it). Never
  merge it.
- **Missing account, token, key, certificate or paid service: never stop.** Code against an environment variable
  or settings key, use a fake in tests, add a row to `docs/NEEDED_FROM_OWNER.md` (what, why, which env var or
  file, how to get it), and carry on. Never create accounts, deploy, or call real external services.
- **A decision only the owner can make:** if one choice is clearly safe and reversible, take it, write it under
  "Decisions taken in the owner's absence" in `docs/PENDING.md`, and carry on. Otherwise write the question under
  "Blocked / questions" in PROGRESS.md, skip that task (or that part), and **move on to the next task that doesn't
  depend on it**.
- When you are running out of context or usage, stop starting new work. Push what is green, and write a handoff in
  PROGRESS.md: exactly where you stopped, what is half-done, and the next step. The next run starts from it.
- Don't install system software or change CI secrets. Python packages listed in WORKPLAN.md are allowed.

## Running locally

```
cd app
python3 mis.py --no-browser --no-sync         # serves http://127.0.0.1:8766 (/v2 = new design)
python3 _tests/test_ux.py                     # tests are plain scripts / unittest files
```
Tests that need real books (`MIS_TEST_DB`) skip or fail without one; that is expected and recorded in PROGRESS.md.
