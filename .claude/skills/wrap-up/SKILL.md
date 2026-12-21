---
name: wrap-up
description: Finish the work on the current feature branch. Run the sign-off checks, present them, and on the user's explicit sign-off tidy plan.md and docs/, run the full suite and squash-merge into main. Run when the user types /wrap-up.
disable-model-invocation: true
---

# Wrap up the current branch

There are two halves: the checks, then (only on explicit sign-off) the merge. Never merge without the user saying so in this conversation. "Looks good" to the checks is not a sign-off to merge unless they say merge.

## 1. Where are we

- Current branch, and that it isn't main. If it is main, stop and say so.
- `git log --oneline main..HEAD` and `git diff --stat main...HEAD`.
- Which track: **feature** if plan.md has a Status block for it, otherwise **quick**.
- Uncommitted changes: commit them first if they belong to the work, or ask if unclear.

## 2. Checks

Run them, and report each as a pass or a fail with the output.

- The test files for what changed, plus `tests/test_layers.py` and `tests/test_guards.py`.
- `.venv/bin/ruff check src tests`
- `.venv/bin/mypy`: no errors in new or changed modules.
- Read the diff against [Rules for new code](../../../docs/architecture.md#rules-for-new-code). List any exception and its reason; raise any that wasn't agreed.
- **Parsers:** run them against the real logs (read-only) and against the copies in `reference/`; show what they found.
- **UI changes:** offscreen screenshots of the changed tabs, light and dark, shown to the user.

Don't paper over a failure. Fix it on the branch and re-run, or report it.

## 3. Ask for sign-off

Present:

- a summary of what the branch does, in a few lines
- the check results
- the **manual checks** for the user to do in the app, as a short checklist. Say which, if any, starts a backup (Run Backup Now). On the feature track, these also go in the Status block.

Then stop and wait. If the user finds problems, fix them on the branch and repeat from step 2.

## 4. Tidy (after sign-off)

On the branch:

- **docs/:** move what's worth keeping into the right page: behaviour, decisions with their reasons, findings (especially anything newly verified about the backup system: update backup-system.md and remove its "to verify" marks).
- **plan.md:** remove the item or the phase's section; put loose ends, including manual checks not done, under Outstanding with today's date; add one row to Done (label, what it added in one sentence, today's date).
- Commit: `<Title>: docs and plan tidied for merge`.

## 5. Merge

1. Run the full suite once in the background, its output to a log in the scratchpad directory (`.venv/bin/python -m pytest -p no:cacheprovider > <log> 2>&1`). Create the log first and give the user `tail -f "<log>"` (full absolute path) to watch it if they want. Don't open a Terminal window. Report the last line when it ends; if it fails, stop.
2. Squash-merge:
   ```
   git switch main
   git merge --squash <branch>
   git commit
   ```
   The message is `<Done-table label>: <what it added>`, then a body covering the changes, tests and decisions, ending with the attribution lines from the system prompt.
3. Confirm `git diff main <branch>` is empty, then `git branch -D <branch>`.
4. Don't push unless the user asks.
5. Offer `/pickup` for the next item.
