# CLAUDE.md

## What this project is

Bilby Backup: a small PySide6 app for macOS that backs up the user's Apple Photos library and shows what the backup is doing: status, progress, logs and history, and starting a run through launchd. Since Phase 6 the backup is part of the app. The script ([src/pbm/backup_system/bilby-backup.sh](src/pbm/backup_system/bilby-backup.sh)) installs in `~/Library/Application Support/Bilby Backup/`; the job's plist (built by `config.job_plist`) ships inside `/Applications/Bilby Backup.app`, and the job is registered with `SMAppService` as the app's background item. `pbm install-app` installs the app; the app installs its own script (first launch, and Update Backup Script after an update), and the window can set the job up or uninstall it. All of Bilby's own files use its own name, never an earlier app's (user, 2026-12-22): the script, settings, marker, lock and export database in `~/Library/Application Support/Bilby Backup/`, and the backup's logs and the app's log in `~/Library/Logs/Bilby Backup/`. Changing the script or the job changes the real backup, so it needs the user's approval first, with the change explained.

**Status:** see [plan.md](plan.md) for what's built, what's next and what's outstanding. [docs/](docs/) holds what's worth keeping permanently: how the backup system behaves (verified against the real files), how the app works, and decisions with their reasons. Read both before starting any implementation.

## The backup at a glance

launchd (`io.github.lemerv.bilby-backup.job`, the app's registered job, every 900 s) → the app's own launcher (`--backup`) → `lockf -k -t 0 backup.lock` → Application Support's `bilby-backup.sh` → read the settings → skip if the marker shows a success in the current period (daily or weekly, from a start hour), or the first attempt and 3 retries have failed in it → if the export folder isn't there, log it once a day and stop → else start a log, `~/Library/Logs/Bilby Backup/backup-<time>.log`, and tidy that backup's old logs and leftover reports → `caffeinate -i osxphotos export … --update` into the export folder (iCloud Drive unless the settings say otherwise) → check the summary → write the marker (the run's start time) only on success, otherwise add the run's start to `failed-attempts`.

See [docs/backup-system.md](docs/backup-system.md) for every path, the script's exact behaviour and the log format.

## Ground rules

- **Writes to the backup are few, named and guarded (test).** `test_guards.py` records each with its reason:
  - `settings.save` atomically saves the selected backup’s settings file (Phase 8, approved 2026-11-14; main keeps `~/Library/Application Support/Bilby Backup/backup-settings`); `settings.create_backup` exclusively creates a new `backups/<id>/` folder and its settings, never replacing a file (Phase 8, approved 2026-11-14); `settings.create_defaults` writes the defaults only when there's no file, never overwriting one (Phase 6); at first launch `setup.first_launch` has it write main's one-line removed record (`removed=yes`) instead, only when main has no settings file and no marker, so the first backup is an ordinary added one, Photos or folder (approved 2026-12-22).
  - `controls.kickstart` atomically writes the selected backup’s one-off Run Backup Now request (`Config.run_now`), including while another backup runs so it queues (Phase 8, approved 2026-11-14), through a private temporary sibling, removes the sibling, and removes the request if starting the job fails or times out (approved 2026-11-14).
  - `install_app` builds the bundle with the job's plist. `setup.install_script` atomically installs the script outside it in Application Support, only while idle and under the lock (approved 2026-11-14; moved from `install_app` to `pbm.setup`, approved 2026-12-21). `setup.first_launch` installs the script, then writes main's removed record (above); the first backup is made on the New Backup screen, switched on.
  - `service` registers and unregisters the job (through the app's launcher) and holds an exclusive `flock` on `backup.lock`, opened read-only, while it changes the job. Each of these lives only in `service.py`.
  - `controls.kickstart` adds `allow_removals=yes` and the confirmed `keep_removed` to that request only after explicit confirmation (Phase 11, approved 2026-11-15; `keep_removed` since 2026-11-29).
  - Folder backups (Phase 11, approved 2026-11-15): the script runs Homebrew rsync to write the folder mirror and move replaced and deleted files into its sibling `Removed/<run time>/`; with `keep_removed=no` (Phase 12, approved 2026-11-29) rsync deletes and overwrites in the mirror without archiving. The source is never written.
  - After a finished failed run, the script rewrites that backup's `failed-attempts` file through a private sibling and `mv -f` (agreed 2026-11-17).
  - The script tidies its own logs (approved 2026-11-30): once its log has started, each run gzips its backup's leftover `backup-<time>.csv` reports (regular files with no `.csv.gz` of the same name) and removes its `backup-<time>.log` files from more than 90 days before its start, keeping the newest 30 and its own.
  - Photos clean-up (Phase 13, approved 2026-11-30): with `cleanup=yes` the script writes a NUL-separated list to `backup-<time>.cleanup.partial` beside the log, renames it to `backup-<time>.cleanup` only after a clean run, otherwise removes it, and tidies leftover partials and old lists with their logs. On the user's approval in the app, `service.move_removed_photos`, only while the job is idle and under the lock, renames the reviewed files into `<export folder> Removed/<YYYY-MM-DD HH-MM>/` (same volume, never overwriting: an exclusive rename, or check-then-rename on exFAT, which lacks one), records them in `moved.txt`, and removes only folders the move emptied; if `moved.txt` can't be created, it removes the empty dated folder it just made, only if it's still that folder (approved 2026-12-01). Every Photos run copies its summaries (`First pass summary:`, `Final summary:`) just before its finished line (approved 2026-12-01).
  - Deleting a removed backup's records (approved 2026-12-15): `service.delete_backup`, only while the job is idle and under the lock, never main, replaces `backups/<id>/backup-settings` with the one-line `removed=yes` record that keeps the ID, unlinks that folder's other files (the export database by name, never opened) and removes `~/Library/Logs/Bilby Backup/<id>/`. Never the destination, its `Removed` folders or the source.
  - `preferences.save_accent` and `preferences.save_finished` write the app's own preferences file atomically (approved 2026-11-15; the finished version since 2026-12-22); never the backup's files.
  - The launcher touches an empty `last-check` file beside the lock each time the job starts it, so the window can show when the schedule last checked (approved 2026-12-22); never the backup's files.
  - Nothing else ever modifies the Photos library, the export database, exported files, the success marker, the lock file's contents or the logs (apart from deleting a removed backup's own records, above).
- **Never without the user's explicit go at that moment:** moving this Mac to Bilby Backup, running `pbm install-app` on the user's Mac, or anything that starts a real run. Only while the job is idle.
- **Never open the export database,** not even read-only. It's SQLite in WAL mode, written during an export, and a reader can create or touch its `-shm` file.
- **After an update the app finishes by itself (user, 2026-12-22):** when a new version first opens, and while launchd shows a refused start, `setup.finish_update` asks `controls.start_check` for an ordinary start (no Run Backup Now request, so the once-a-day check still applies), lets macOS refuse it twice, then `service.fix_job` registers the job again. No click. Then, since macOS forgets an ad hoc signed app's permissions when its signature changes (seen 2026-12-22), it asks for Photos access through the launcher (`--photos request`) and looks inside the export folder, so macOS asks while the user is there.
- **One way to start a backup:** `launchctl kickstart gui/<uid>/io.github.lemerv.bilby-backup.job`, without `-k` (which would kill a running export). Only `pbm.controls` runs it **(test)**. Never run `osxphotos` or the script directly, and never bypass the once-a-day check without an explicit user decision.
- **Status comes from evidence, not guesses:**
  - The lock file always exists. It never means a backup is running.
  - Running comes from `launchctl print` (state and pid), plus the script’s valid `active` record to identify the backup and its exact log once multiple backups are supported. No record while launchd runs means “checking backups”.
  - Exit code 0 isn't the whole story: read the `Processed:` summary for missing files and errors.
  - Files written locally aren't the same as uploaded to iCloud. Never claim the upload.
  - Progress from a log whose run has ended is history, never shown as current.
  - Don't invent a next-run time; launchd doesn't expose one.
- **Logs can be large and are being written while read.** Read them incrementally (from a saved offset) or from the tail, never whole on every refresh. A run may end without its last lines (sleep, a kill, a crash).
- **The UI thread never reads files or runs commands.** Background checks through `gui/tasks.Background`.
- Verify assumptions against the real files and command output; record what's found in docs/. No speculative troubleshooting.
- For Terminal commands given to the user: copy-paste-ready, no comments inside code blocks.
- **Code structure:** read [Rules for new code](docs/architecture.md#rules-for-new-code) before writing any code.

## Ways of working

For each phase:

1. **Read [plan.md](plan.md) and the relevant [docs/](docs/) first.** Set out what will be built and ask any clarifying questions. Wait for the user to confirm before starting.
2. **Build on a new feature branch** (e.g. `phase-1-status`), not on main. Build the real thing; the branch is the safety net.
3. **Commit often on the branch:** small commits, each with the tests for what changed passing. Keep plan.md's Status block for the phase current on the branch.
4. **Check before asking for sign-off:**
   - the relevant tests pass, including `tests/test_layers.py` and `tests/test_guards.py`
   - `ruff check src tests` passes, and `mypy` shows no errors in new or changed modules
   - the change follows [Rules for new code](docs/architecture.md#rules-for-new-code); any exception was raised with the user and recorded with its reason
   - offscreen screenshots (light and dark) are done, and the parsers have run against the real logs
   - plan.md lists the manual checks for the user to do in the app
5. **Merge only on the user's explicit sign-off.** Before merging, tidy up on the branch:
   - Move what's worth keeping into docs/: behaviour, decisions with their reasons, findings.
   - Put any open loose ends under plan.md's Outstanding.
   - Reduce the phase in plan.md to one row in its Done table.

   Then run the full test suite once, squash-merge into main as one commit (`Phase N: …`, with a full message), and delete the feature branch.

Plan-only and docs-only changes between phases go straight to main as their own `Plan: …` commit.

`/pickup` lists what's next and starts it; `/wrap-up` runs the checks and, on sign-off, merges.
