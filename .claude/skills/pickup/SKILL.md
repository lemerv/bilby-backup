---
name: pickup
description: List what's next in plan.md (the next phase, actionable Outstanding items), let the user choose, re-check the chosen item against the code and the real backup files, brief the plan and start it on a branch. Run when the user types /pickup.
disable-model-invocation: true
---

# Pick up the next piece of work

Show the user the options, help them choose, then get the work started the same way every time. Keep it lean: one round of questions, no long surveys.

## 1. Preflight

Run these together:

- `git status --short`, `git branch --show-current`
- `git branch --no-merged main` (with squash merges, also compare each branch's tip with main's log: a branch whose work is already in main shows as unmerged)
- if a remote is set up (`git remote`), `git fetch -q && git status -sb main...origin/main`

If the tree is dirty, or a feature branch has work that isn't in main, say so in one line each and ask what to do: carry on there, wrap it up first (`/wrap-up`), or park it. Don't start anything new until that's answered.

## 2. List the candidates

Read plan.md in full. Collect:

- **The next phase** under Phases, in order.
- **Outstanding** items that are actionable, not checks or decisions waiting on the user.

Show one compact numbered list:

```
 #  Type     Item                                   Size     Notes
 1  Phase    Phase 1: readers and status            feature
 2  Chore    Copy the first export's log to reference/   quick  once it has finished
```

- **Size:** *quick* (one module and its test) or *feature* (several modules, or a phase).
- **Grouping:** propose a group only when items touch the same code and would conflict on separate branches.

Then ask which one to pick.

## 3. Re-check the chosen item

- Read the code the item names, and check it against the code as it is now.
- Look for later commits that already did it (`git log --oneline -S'<symbol>'`).
- Read the docs/ pages it touches and [Rules for new code](../../../docs/architecture.md#rules-for-new-code).
- **Check the real backup files it depends on** (read-only): the script, the plist, `launchctl print`, the newest log. If they differ from [backup-system.md](../../../docs/backup-system.md), say how.

Report in one line: still valid, changed (say how), or gone.

## 4. Brief, then stop

- **What changes:** behaviour, and the modules it touches.
- **Tests:** which test files and fixtures to add or extend, and which to run (always `tests/test_layers.py` and `tests/test_guards.py` too).
- **Rules:** any Rules for new code concern, or "none".
- **The backup:** confirm the change only reads. Anything that would run `launchctl kickstart` during a check is called out, and only done with the user's go-ahead.
- **Questions:** only ones whose answers change what gets built.

Wait for the user to confirm. Don't create the branch or edit anything before that.

## 5. Start

Once confirmed:

1. Branch from main: `git switch main && git switch -c <type>-<slug>` (e.g. `phase-1-status`, `fix-summary-parse`); pull first if there's a remote.
2. **Quick track:** no plan.md changes yet. Go straight to the fix.
3. **Feature track:** in plan.md, give the item its design from the brief and a `**Status:**` block listing tests, real-log checks and manual checks, all unticked. Commit it on the branch as `<Title>: plan`.
4. Build. Commit small and often, each commit with the tests for what changed passing. Run only the relevant test files. Keep the Status block current.

When the work is ready for sign-off, finish with `/wrap-up`.
