# Architecture

How the code is organised, the conventions every phase follows, and the design choices behind them. Where a rule was learned the hard way, it says why.

## Rules for new code

Each rule is "do this, not that". `tests/test_layers.py` and `tests/test_guards.py` enforce the ones marked **(test)**. If a rule truly doesn't fit, say so to the user and record the exception where the test's allow-list or ceiling lives, with its reason. Allow-lists and ceilings only shrink.

**Structure**
- **Layers (test).** Import only from layers below ([Layers](#layers)). Readers never import each other; they share through the foundation.
- **One of each shared thing.** Before writing a helper, look for it:
  - external commands: `core.run(command, timeout, on_timeout)` **(test: every `subprocess` call has a timeout)**
  - text: `pbm.text` (`plural`, `size_text`, `some`, `duration`, `error_text`) **(test: defined once)**
  - paths and configuration: `pbm.config`, never a literal path elsewhere **(test)**
- **No new module globals that tests patch.** Make it a parameter with a default, or a `PBM_*` environment override (`PBM_LOGS`, `PBM_STATE`, …), so tests point the app at fixtures.

**Safety**
- **Few backup writes, each named (test).** `test_guards.py`'s `WRITES` records each permitted write with its reason:
  - **Approved 2026-12-15:** `service.delete_backup` deletes a removed backup's own records while the job is idle and under the backup lock, never main's: `backups/<id>/backup-settings` replaced by the one-line ID record through a private sibling, the folder's other files unlinked (the export database by name, never opened), and `logs/<id>/` removed with `shutil.rmtree` (never through a symbolic link). Never the destination, its `Removed` folders or the source. [Behaviour](backup-system.md#multiple-backups-phase-8).
  - **Phase 13, approved 2026-11-30:** `service.move_removed_photos` renames reviewed files into a dated folder in the sibling `<export folder> Removed` while the job is idle and under the backup lock. It removes only directories the move emptied and records the moved paths in `moved.txt`. Each rename is exclusive (`renamex_np` with `RENAME_EXCL`), so it never replaces a file; exFAT, which answers `ENOTSUP`, gets check-then-rename (recorded in `test_guards.py`, 2026-12-01). **Approved 2026-12-01:** if `moved.txt` can't be created and nothing has moved, it removes the empty dated folder it just made, only if it's still that folder. The script creates clean-up lists beside its Photos logs and tidies its own partials and lists as it prunes the logs. [Clean-up proposals](backup-system.md#clean-up-proposals-phase-13).
  - **Approved 2026-11-30:** once its log has started, a run gzips its backup's leftover `backup-<time>.csv` reports and removes its `backup-<time>.log` files from more than 90 days before its start, keeping the newest 30 and its own ([why](backup-system.md#the-script)).
  - **Phase 12, approved 2026-11-29:** with `keep_removed=no`, rsync deletes and overwrites files in the selected mirror without archiving them. The source is never a write target.
  - **Agreed 2026-11-17:** after a finished failed run, the script rewrites that backup's `failed-attempts` file (this period's earlier start times plus this run's) through a private sibling and `mv -f`; it never changes the run's result. [Why and how it's read](backup-system.md#retries-after-a-failed-run-2026-11-17).
  - **Phase 11, approved 2026-11-15:** the script invokes Homebrew rsync to write the selected folder mirror and archive replaced/deleted paths in its sibling `Removed/<run time>/`. The source is never a write target. `controls.kickstart` can add `allow_removals=yes` to its existing expiring request only after explicit confirmation. Since the Phase 12 review (2026-11-29) it also writes the confirmed `keep_removed=yes|no`, and the script ignores the override if the backup's setting differs when the run starts.
  - **Phase 8 writes approved 2026-11-14:** `settings.save` atomically saves the selected backup's settings; `settings.create_backup` reserves a new id folder with exclusive mkdir and creates its settings exclusively, never replacing files; `controls.kickstart` writes the selected backup's request even while another runs, to queue it. These writes never touch exports, databases, markers or logs.
  - `settings.save` writes `~/Library/Application Support/Bilby Backup/backup-settings` through a temporary sibling and atomic replacement (Phase 5). `settings.create_defaults` writes the defaults only when there's no file, linking a temporary sibling into place so it never replaces one, and makes the state folder if it's missing (Phase 6).
  - `controls.kickstart` atomically writes the one-off run-again request (`Config.run_now`) through a private temporary sibling, cleans up the sibling, and removes the request on launch failure or timeout (approved 2026-11-14).
  - `install_app` builds the bundle with the job's plist. `setup.install_script` atomically installs the script outside it in Application Support, only while idle and under the same lock (approved 2026-11-14; moved from `install_app` to `pbm.setup`, approved 2026-12-21).
  - `preferences.save_accent` writes the app's own preferences file (the accent colour) beside the installed script, through a temporary sibling and atomic replacement (approved 2026-11-15). Never the backup's files.
- **A job's program never changes under the same label.** A new program needs a new label ([why](backup-system.md#the-jobs-label)). Bilby Backup is a new app with its own label (2026-12-21), and has no code for earlier apps' jobs.
- **Changing what launchd runs is `service` only (test):** registering and unregistering the job (through the app's launcher, `--service`) and the `flock` on `backup.lock`, opened read-only, held while any of that happens. The strings and `fcntl` appear in no other module.
- **Never open the export database** (`export.db`), even read-only: SQLite in WAL mode may create or touch `-shm` for a reader **(test: no `sqlite3` import)**.
- **Stopping a backup is `controls.stop` only (test):** the Phase 10 SIGTERM permission (approved 2026-11-15) is recorded in `test_guards.py` as `SIGNALS`. Stop repeats launchd, active-record and exact-process checks after confirmation; the existing signal-zero probe in `active.read` remains read-only. No job or launcher signal is used.
- **Starting a backup is `controls.kickstart` only (test):** `launchctl kickstart` without `-k`, as an argument list, no shell. Nothing else runs `launchctl kickstart`, `osxphotos` or the backup script. **One recorded exception** (`OSXPHOTOS_COMMANDS` in `test_guards.py`, approved 2026-11-15): `albums.list_albums` runs `osxphotos albums --json` for the Settings tab's album picker. It only lists names and counts, never exports, and touches neither the backup nor its database.
- **Every external command has a timeout (test),** with an error that says what to do.
- **Core modules never `print` or `input()` (test);** they return dataclasses and raise `PbmError`.
- **Tolerate everything a real log can be:** missing, empty, half-written (a line cut off at the end), unreadable, malformed lines, a run that never finished. A reader returns what it knows and marks what it doesn't (`None`, `Unknown`), never raises for bad content.

**GUI**
- **No filesystem reads or commands on the UI thread.** Refreshes, log reads and `launchctl` go through `gui/tasks.Background`. Reads that take milliseconds in a terminal can stall for seconds when the app comes to the front. **One recorded exception** (in `gui/app.py`, 2026-11-15): the accent colour's few bytes are read once at launch, before the first window and the event loop, so the app never opens in the default colour and then changes.
- **Garbage is collected on the UI thread only (test):** `gui/collector` turns Python's own collection off; nothing else calls `gc` ([why](#gui)).
- **No file reads or commands in `gui/` (test):** `open`, `stat`, `exists`, `scandir`, `glob`, `subprocess`, `run` and the like are guarded; the window hands core functions to a `Background` instead.
- **`MainWindow` doesn't grow without limit (test):** each tab is its own module; the window keeps the chrome, the tabs and the refresh timer. Its line ceiling (`MAIN_WINDOW_LINES` in `test_guards.py`) only goes down.

**Quality gates** (before asking for sign-off, see [CLAUDE.md](../CLAUDE.md))
- `ruff check src tests` passes.
- `mypy` reports no errors in new or changed modules.
- `test_layers.py` and `test_guards.py` pass. Lower a ceiling in the same commit when the code drops below it.

## Package

- Package `pbm` in `src/pbm/`, run with `.venv/bin/python -m pbm` (console script `pbm`). Python ≥ 3.12 (Homebrew's 3.13); the system Python is 3.9.
- **Dependencies:** `pyproject.toml` declares PySide6 (lower bound at the version in use) and dev extras (`pytest`, `ruff`, `mypy`). Everything else is the standard library. `requirements-lock.txt` pins the `.venv` as tested; regenerate it with `.venv/bin/pip freeze --exclude-editable > requirements-lock.txt` after upgrading anything.
- The spec's suggested modules map onto the package as: `main.py` → `pbm/__main__.py` and `gui/app.py`; `main_window.py` → `gui/main_window.py`; `backup_monitor.py` → `logs.py`, `launchd.py` and `status.py`; `backup_history.py` → `history.py`; `backup_controls.py` → `controls.py`.

## Layers

Each layer imports only from the layers below it (and from its own layer, in the foundation). `tests/test_layers.py` enforces this.

| Layer | Modules |
|-------|---------|
| Front ends | `gui/`, `__main__`, `install_app`, `build_app`, `self_test`, `setup` (first launch and the script's install, beside `install_app`, whose install it took over) |
| Actions | `controls` (kickstart, guarded Stop, open in Finder), `service` (the job: register, uninstall, fix after a rebuild, the lock; setup state and destination checks, `destination_check` and `volume_kind` for choosing an export folder) |
| Model | `status` (one `BackupStatus` from the readers), `history` (runs from the logs) |
| Readers (read-only, each one source) | `logs` (incremental reading and run-state parsing), `launchd` (`launchctl print`), `marker` (the success marker), `active` (the script’s active record), `albums` (the library's album names, from `osxphotos albums --json`), `proposals` (validating clean-up lists and reading file metadata), `place_icons` (the sidebar's source and destination names and the icons Finder shows for them, from NSWorkspace) |
| Foundation | `core`, `text`, `config` (paths read from the plist and the script, `PBM_*` overrides), `settings` (validated options, schedule and destination, what's included and the metadata, their file, and `period_start`), `log_files` (run discovery and shared log-tail evidence), `accent` (the accent colours, no Qt), `preferences` (the app's own preferences file), `objc` (the Objective-C runtime through ctypes, no PyObjC: the menu bar name, Finder icons) |

Phase 11 adds foundation modules `folders` (metadata-only inventory, overlap and
same-place checks) and `folder_log` (pure GNU rsync line parsing). `logs` retains
incremental log IO and lifecycle state; the pure parser imports no reader. `service`
validates folder sources/destinations and drive identities. `status.Monitor`
caches the read-only Removed size between refreshes, recalculating after a run
or after a minute. Directory symlinks are never followed while counting.

For Photos clean-up, `status.Monitor` reuses finished-run evidence from its
log reader and caches validated proposals by the list identity and export
folder. A fresh review is needed when the list changes. The move action
reads current settings, log evidence and paths again from disk.
`gui/cleanup_review` displays the review and sends the move to a worker.

`gui/source_action` reads the selected folder through `Background` inside the
existing app process, then presents its drive, size and confirmation. The folder
variant reuses Add Backup, destination selection, scheduling, Run Backup Now,
Stop/Pause, Dashboard and History. Photo-only controls are hidden for folder
backups. The MainWindow ceiling is now 226 lines; no layer or write exceptions
were expanded.

`script` stays in the layer table for a future reader of the script's options; the paths it would have read are `config`'s, since every module needs them. The GUI modules: `app`, `main_window` (chrome, tabs, timer), `refresh` (what one refresh reads), `dashboard`, `logs_view`, `history_view`, `settings_view`, `backup_switch` (the on/off switch), `backup_controls` (Dashboard Stop/Pause/Resume), `backup_options`, `selection_options` (what's included and the metadata), `album_picker`, `accent_picker`, `destination_action` (choosing the export folder), `run_action`, plus the ported `theme`, `icons`, `widgets`, `tasks`, `collector`, `watchdog`.

## Core and front end

- **Core modules never `print` or call `input()`.** They return dataclasses. Setup failures raise `PbmError` (`pbm/core.py`). A reader that finds nothing returns an empty or unknown result, not an error.
- **Every status the app shows carries its evidence:** where it came from and when it was read, so the dashboard can say "from the log, 4 s ago" and never shows stale progress as current.

## Paths and configuration

- `pbm.config` is the one place paths are defined. Where practical they're read from the real configuration: the LaunchAgent's label, interval, program arguments (the script path, the lock file) and log paths from the plist (`plistlib`); the destination and export database from the script's `DEST=` and `DB=` lines. The defaults are used only if a read fails, and the Settings/About tab says which.
- **Since Phase 6** the plist is the app bundle's (`config.bundle_paths`, under `Config.app`, default `~/Applications/Bilby Backup.app`). Since 2026-11-14 the script defaults to `~/Library/Application Support/Bilby Backup/bilby-backup.sh` (`config.default_paths`), separate from backup state in `~/Library/Application Support/Bilby Backup`. The job's plist names no paths (Phase 14); `config` reads only its `Label` and `StartInterval`, and takes the script and lock from the launcher's fixed command (`config.job_command`). `config.job_plist()` is the bundle's plist as `install-app` writes it. `Config.launcher` is the app's executable.
- `PBM_*` environment variables override each path, for tests and spikes: `PBM_APP`, `PBM_PLIST`, `PBM_SCRIPT`, `PBM_LOCK`, `PBM_LOGS`, `PBM_STATE` (moves the marker, settings, request, database and added backups with it), `PBM_MARKER`, `PBM_SETTINGS`, `PBM_RUN_NOW`, `PBM_DB`, `PBM_DEST`, `PBM_LABEL`, `PBM_UID`, plus `PBM_LAUNCHCTL` (the command asked; tests use `tests/fixtures/launchctl/fake-launchctl`) and `PBM_STALL_MINUTES` (10 by default).
- `Config.settings` is the path in the installed script's `SETTINGS_FILE=` line, so a save lands where the backup reads; without that line, `backup-settings` in the configured state folder. `PBM_SETTINGS` overrides it, and `PBM_STATE` moves it into that folder. `settings` is foundation so log readers can share `Options` without reading the current settings file. A run's settings come only from its own log. Settings saves re-read the file to preserve current unknown lines, then write a private temporary sibling, flush it and atomically replace the settings file. A missing state folder is an actionable error for Save; setting the backup up makes it (`settings.create_defaults`).
- **Phase 7:** `settings.effective(cfg, options)` is what the script will use (the main backup is always Photos; only a folder backup has `keep_removed`), and `settings.destination(cfg, options)` the folder the next run exports to; status, Run Backup Now and setting up use them. `config` can't read the settings file (`settings` imports `config`), so `Config.destination` stays the script's `DEST=` and the effective folder is worked out in `settings`. `settings.written_keys(cfg)` is every key the script reads.
- **The schedule's rule is written twice,** in `settings.period_start` and the script; `tests/test_settings.py`'s `PERIODS` table drives both (`test_backup_script.py` runs the script with a `date` stub at each time). The marker is compared as text in both, so even a well-formed impossible date behaves the same.
- **No checks for older scripts** (removed 2026-12-21): Bilby Backup assumes the script it ships, so there are no `Config` flags for what an installed script supports. A missing or unreadable script is `Config.script_problem`. Settings reads use a nonblocking open and `fstat` to reject non-regular files without waiting on a FIFO.
- `Config.sources` says where each value came from ("the script's DEST= line", "the plist's StartInterval", "PBM_LOGS", "built-in default"); `Config.problems` lists reads that failed. A missing or broken plist or script never raises.

`Config.run_now` follows the state folder, with an optional `PBM_RUN_NOW` override.

## Reading logs

- **Incremental:** a reader keeps (path, inode, offset, a partial last line) per log, reads only bytes past the offset, and starts again from 0 if the file shrank or its inode changed. A line without its newline is held back until it's complete.
- **Opening the dashboard on a big log:** the current run's state comes from the tail (the last progress line, the summary, `Backup finished`) plus the head (`Backup started`), not the whole file.
- **History** is parsed once per log and cached by (path, size, mtime). The log launchd is running isn't parsed: its row comes from the status Monitor's live state. Parsing stops after 0.5 s a refresh and leaves the rest marked pending, so a big finished log (a first export's) never holds up the dashboard.
- **Photo changes and metadata** share `logs.Classifier`: each `Exporting ` line
  starts a block; candidate metadata writes wait for its end so a later export
  error can exclude them. `RunState` counts confirmed metadata events in its
  existing pass. `Follower.select` retains the same classifier and pending lines
  across chunks and reads, emitting lines in their original order. EOF does not
  close an unfinished block. Head/tail scans discard block context across gaps;
  live counts reflect the observed state until History parses the finished log.
- **Metadata on Last run** comes from History's cached whole-log count, attached
  by `gui.refresh`, since the Monitor's head/tail scan may miss changes in the
  middle. No additional log read is needed. History has a Photos-only Metadata
  column after Updated; Last run says `Metadata updated: N` only for a nonzero
  count. Pending History rows keep the count unknown.
- **Manual-run evidence** comes only from `Requested: Run Backup Now at …`, parsed as an informational event and carried through `RunState`, `RunInfo` and History rows (including live rows). Dashboard Last run, History tooltips and the selected-row note say “Started by Run Backup Now”. Without the line, older logs keep their existing display.
- **Settings evidence** is parsed from the log head and carried through `RunState`, `RunInfo` and History's rows. Absent or malformed settings lines stay unknown; the current settings file never fills that gap. History computes missing-count warnings against the last finished cached row with a missing count, skipping finished rows without one and waiting across pending rows. Failed runs with a count remain valid baselines. `gui.refresh` attaches the last result's warning to the Dashboard snapshot without introducing imports between model modules.
- **Durations** are the finish line's time minus the start line's (the same clock), falling back to the file name's time.

## Status and refreshing

- `status.Monitor` keeps the newest log's `Follower` and `RunState` between refreshes. A log seen for the first time is read from its head and tail (64 KiB and 256 KiB); after that each refresh reads only new bytes. A new newest log, or one that shrank or was replaced, is scanned afresh.
- `status.decide` turns launchd, the newest log, the previous log and the marker into one `BackupStatus` (rules in its header comment and [backup-system.md](backup-system.md#run-outcomes-as-the-log-shows-them)). Not running: the badge is the last run's end (Completed, Failed, Interrupted), Idle only with no logs at all. Launchd unreadable: Unknown. Running with the log not grown for `stall_minutes`: Running, stalled, worded as possibly normal (sleep, iCloud downloads, unchanged files).
- Each part is a `Sourced(value, source, read_at)`; the dashboard and `pbm status` print the sources.
- The window refreshes every second, on Refresh (⌘R), on coming back to the app and on changing tabs: `gui/refresh.Refresher.take` on one `Background` reads status and history together, so the Monitor is only ever used by one thread. A tick that comes while a refresh is still running waits as the one pending refresh, so slow refreshes never pile up. Whether the job is set up is free to read while launchd has it loaded; otherwise it means starting the app's launcher, so that answer is kept for 10 s (`SETUP_SECONDS`) and asked again at once after Set Up or Uninstall, on Refresh and on coming back to the app (from Login Items, say).
- **Settings in words, the log's form kept apart:** `settings.Options.describe()` is the exact `key=value` text of the script's `Settings:` line, which `test_backup_script.py` compares against, so it never changes for display. What people read is `Options.summary()`, one setting a line ("Shared albums skipped", "Daily, from 02:00", "Exports to iCloud Drive › …"), with `settings.folder_text` naming iCloud Drive and `/Volumes` folders the way Finder does (other folders show their path).
- **Last run facts:** `Options.summary_parts()` returns recorded option lines, schedule
  and an unprefixed folder name. `summary()` builds its original sentences from those
  parts for History, running notes and CLI status. Dashboard alone shows separate Settings,
  Schedule and Destination fact rows, hiding the whole row when its category is absent.
  Missing options say “not recorded in this log”; current settings never fill log gaps.
- **The setup callout is shared:** `setup_action.setup_callout` builds the box (the state in words, plus the available action) for the banner above every backup’s tabs and for the app Settings window. App Settings shows its State row when the job is set up.

## Setting up the backup (Phase 6)

`pbm.service` holds the job's lifecycle. Each refresh carries a `service.Setup` (`gui/refresh`): "set up" when launchd has the job loaded, otherwise the launcher's `--service status` decides between "not set up", "needs approval" and "unknown" ("no app" without a launcher). The launcher is asked only when the job isn't loaded, so a normal refresh runs no extra command. After the first start refused for code signing (launchd's `last exit reason`), the state is **refused**, with no Fix button: press Run Backup Now once more and click nothing else. Only `needs LWCR update` without that exit reason becomes **needs fix**, offering Fix. Re-registration between refusals resets macOS's count (observed three times, not documented by Apple). These states are read from launchd alone ([The rebuild problem](backup-system.md#the-rebuild-problem)).

- **The window** (`gui/setup_action`): the Dashboard shows a callout for every state but "set up", with Set Up Backup…, Fix Backup Job… or Open Login Items… where there's something to do. It replaces the old "LaunchAgent isn't loaded" note. Settings has a Backup job section with Set Up Backup… and Stop Scheduled Backups… (called Uninstall Backup… until 2026-12-15, renamed because it read like deleting a backup). Set Up checks first (`service.setup_check`); a destination problem is a warning whose default is Cancel, and only Start Anyway goes on. Uninstall asks first, default Cancel, saying what stays.
- **`pbm install-app`** (`__main__.install_app`, `install_app.backup_changes`): shows what runs the backup now, the script and plist diffs against what will be installed, and refuses while a run is going (or launchd can't say). It asks, builds in a temporary folder, then swaps the bundle in inside `around_swap`, which holds the lock and registers again only when the job's plist changed. It compares the installed and new builds' cdhash and says whether the job's next start will be refused ([The rebuild problem](backup-system.md#the-rebuild-problem)). Afterwards it asks, separately and defaulting to no, whether to set the backup up. A bundle built before Phase 6 isn't asked `--service`: it would open the window.
- **`pbm status`** prints the setup state after the status.

## Run Backup Now

`controls.kickstart` is the only code that names `kickstart`. The window's flow (`gui/run_action`) is background preflight → question → background action with a final re-check. Preflight reads launchd, marker, effective schedule and current installed-script support. It refuses the selected backup while running, or when the job is not loaded or unknown. With an updated script it queues a different backup behind the active one. For a supported script, a success this period asks to back up again, exporting only new or changed photos (about 8½ minutes when nothing is new); the default is **Run Backup**. Until the user installs the updated script, the old “will stop at once” question remains, default **Cancel**, with a line explaining that installing the update permits repeat runs.

After the final re-check, every explicit Run Backup Now atomically writes labelled `kind=run-again` / `requested=<unix seconds>` lines to `Config.run_now`, before the unchanged `launchctl kickstart gui/<uid>/<label>` argument list and timeout while idle; while another backup runs, only the request is written. A private `0600` temporary sibling, flushed and fsynced before `os.replace`, prevents partial reads and persists complete request data before starting the job; no state folder is created by the action. Failed starts or `PbmError` timeouts remove the request before raising. A successful start leaves consumption to the job. The 900-second expiry handles missed starts without leaving a surprise override hours later; the request skips only the period check. Unknown keys leave room for future job targeting, distinct from “check this job now”. The toolbar stays disabled for the selected active backup, or one already queued behind a running backup; a request left Waiting after its run was stopped can be run again while idle. Every action takes a `runner` (default `core.run`) for safe command recording in tests.

- Lines are decoded as UTF-8 with `errors="replace"`, so a bad byte never stops a read. ANSI escapes and Markdown markers are stripped for matching only; the viewer shows the line as written.

## GUI

- **Qt Widgets, restyled to look like a current Mac app.** No QML, no web view.
- **Look in one place:** `gui/theme.py` owns light/dark neutrals, the accent (chosen in App Settings › Appearance from `pbm.accent`'s seven, Tan by default; `theme.set_accent` re-themes every window), contrast derivation, semantic selectors, widget-owned `Appearance` bindings and the application `QPalette` (including Disabled roles). `gui/control_style.py` supplies shared app-owned button, field, combo, checkbox, scrollbar, menu and tooltip styling. Controls use borderless fills, 8px radii and accent fill/ink for default or checked states. Light/dark follows macOS (`colorSchemeChanged` → restyle); window chrome, menu bar and system file pickers remain native.
- **Appearance does no Python filesystem IO:** check/mixed/arrow SVGs are static package data for each mode. Qt resolves their QSS paths; no recolouring cache or new writes. Retained widget bindings refresh icons/badges on an appearance change, without losing input. Palette changes cover unstyled controls too.
- **Keyboard-only focus:** `theme.KeyboardFocus` connects to Qt's focus signal and filters only the focused widget, including repeated mouse clicks without a focus change. No application-wide styling event filter. Re-polish only when a presentation property changes, never on every refresh. Native keyboard navigation and focus policies stay intact.
- **Accessibility:** body, secondary, tertiary and badge text meet 4.5:1; focus meets 3:1 on window/card/field/sidebar. Text on the light-mode accent is white (the user's choice, 2026-11-15): about 2.8:1, below body text's 4.5 (the theme test's floor for accent ink in light mode); dark mode's white accent has dark ink at 4.5 or more. Destructive buttons have explicit red styling and disabled controls retain distinct ink/fill.
- **Status colours** (`theme.STATUS_HUES`): Running blue, Stalled a dark yellow, Completed green, Failed red, Interrupted orange, Stopped/Paused/Idle/Unknown grey. Badges draw the hue as text on a faint fill of the same hue, so they read in both modes.
- **A plain `QWidget` page draws a style-sheet background only with `WA_StyledBackground`** (`widgets.page_layout` sets it); without it the Logs and History tabs stayed white in dark mode. The pane bar sets its own background for the same reason. The central `#windowBody`
  also explicitly paints its themed background, so translucent banners and scroll tracks
  composite onto an opaque surface even when native windows are captured while hidden.
- **Progress bars** use an 8px borderless rounded track and a solid accent-derived fill,
  tuned to at least 3:1 against the track. They retain Qt's indeterminate animation for
  library loading and sidecar retry; percentages/counts remain in the existing labels.
- **The Logs tab** holds at most 10,000 lines (`setMaximumBlockCount`), opens a log
  at its last MiB, and reads on its own `Background`; colours come from a
  `QSyntaxHighlighter` so lines stay as written. Show offers Everything, Changes
  only, New photos, Updated photos, Metadata updates, Missing items, and Errors
  and warnings; Folder backups offer only Everything and Errors and warnings.
  Show combines with Search, scans the whole log on the worker, then follows
  matching new lines with the classifier's block context intact. The note names
  the selection and updates its counts while following. A generation counter
  drops results for a run or filter no longer chosen.
- **Icons** are drawn for the app as SVG (`gui/icons.py`: 24-unit grid, 1.7 stroke, round ends), redrawn in the current text colour.
- **Shared helpers** in `gui/widgets.py`: `heading`, `section`, `muted`, `Callout` (info, warning, danger), `badge`, `Inset` (grouped rows as in System Settings), `table` (styled `#plan`), `sized_once`, `field`, `button_row`, `dialog_layout`, `Switch` (an on/off switch whose knob slides; dark ink for the knob when the track is too light for white), `Spinner` (a turning accent arc for waits with no count), `ChoiceTile` (a checkable card: icon, title, detail, dot; side-by-side tiles in a `QButtonGroup` make one choice, equal widths from their size policy; Add Backup's kind).
- **Settings tab (Phase 9):** the selected backup's on/off switch at the top, saved at once apart from Save (`gui/backup_switch`; Save takes the name and on/off state from the file, never the form). Then *What's included*, *Metadata*, *Results*, *When and where*. The album picker (`gui/album_picker`) offers "All photos in the library" (the default, usable at once) or "Only photos in these albums" with a searchable, ticked list read on `Background`; a spinner fills the list area meanwhile. Chosen albums Photos no longer has stay listed, ticked.
- **Title bar:** `setUnifiedTitleAndToolBarOnMac`.
- **The status bar** is drawn from the theme, because the macOS style left it light in dark mode.
- **Background work** (`gui/tasks`): `Background` runs one check at a time; a request that arrives mid-check runs once afterwards. On quit, a thread still stuck on a slow read is left running (`finish`, `left_running`) and the app exits without destroying it, because Qt aborts on destroying a running `QThread`. A stopped `Background` refuses new work and ignores results that arrive afterwards, so a refresh finishing while quit waits for a settings save can't start a log read or open a dialog.
- **Backup options** (`gui/backup_options`): each change saves at once, on a separate `Background` that also does the settings reads; there is no Save button (since 2026-11-17: the user's untick was never saved because Save and "Unsaved changes" were below the visible part of the tab). Saves never overlap: a change made while one runs is saved once after it, from what's on screen then (counted by edits, so a save can't loop on a read-back difference), and controls stay usable throughout. Refresh results never replace choices not yet saved; rebuilding Settings for a theme change preserves the editor and its worker. An unchanged document preserves the Saved confirmation. Controls require script support. A failed save keeps the choices on screen, shows the error and a Try Again button (hidden otherwise); the next change also tries again. Quit drops the other workers' queued work before waiting for the settings save, and any save queued after it, to finish its atomic replacement; settings reads use the usual bounded wait.
- **Garbage is collected on the UI thread only** (`gui/collector`). Python's cyclic collector runs on whichever thread passes its thresholds; a Qt object in a reference cycle was then destroyed on a background thread, which crashes a test suite now and then. Automatic collection is off while the app runs; a timer collects on the UI thread (and conftest after each test). Don't turn it back on or call `gc.collect()` elsewhere.
- **Refreshes update in place; they don't rebuild.** A refresh every second that replaces widgets or refills whole tables shows as flashing or a hang. The Dashboard keeps a status badge whose kind hasn't changed and only sets its text (replacing it flashed it every refresh). History refills only the rows that changed when the list of runs is the same, usually just the running one. Found 2026-11-13: refilling all 133 rows took about 6 s of the UI thread per refresh while a run was going, so clicking History hung the app.
- **Columns sized to contents are quadratic to fill:** with `ResizeToContents`, every `setItem` re-measures the whole column. Fill inside `widgets.sized_once(table)`, which pauses that and sizes the columns once at the end (134 rows: 5 s to 0.02 s).
- **UI-stall watchdog** (`gui/watchdog`): if the event loop stops for over a second while the app is active, every thread's Python stack goes to stderr once per stall, then how long it lasted.
- **Qt enums by their full names** (`Qt.AlignmentFlag.AlignTop`, `QIcon.Mode.Normal`, `QHeaderView.ResizeMode.Stretch`), not the short forms (`Qt.AlignTop`): PySide6's type stubs only declare the full ones, so mypy stays clean on the GUI.
- **`QShortcut` in PySide6:** a `context=` keyword in the constructor is silently ignored. Call `setContext` instead.
- **Number boxes on macOS** take typed text only on Return, Tab or focus leaving; call `interpretText()` before reading one on a click.

## App bundle

**Since Phase 14** the app is self-contained: `pbm build-app` (`pbm/build_app.py`) builds `dist/Bilby Backup.app` with its own Python, PySide6-Essentials, osxphotos and rsync ([below](#the-downloadable-app-phase-14)), `pbm build-dmg` makes the release's disk image, and `pbm install-app` builds the same bundle and installs it in `/Applications`. Some of the list below describes the bundle as it was before Phase 14 (a `.venv` app in `~/Applications`, the launcher compiled at install time and taking a `lockf` command); where it differs, the Phase 14 section is current. The bundle holds:

- `Info.plist` (name, bundle id `io.github.lemerv.bilby-backup` (Bilby Backup is a new app, 2026-12-21; `local.photos-backup-monitor` is still counted as ours), icon, macOS 13 or later for `SMAppService`), `Resources/launch.py` (imports `pbm.gui.app` and starts it, or shows an alert) and `Resources/AppIcon.icns` (`icons.APP` drawn with `QSvgRenderer` at 16 to 1024 px, packed by `iconutil`).
- **The backup job (Phase 6):** `Library/LaunchAgents/io.github.lemerv.bilby-backup.job.plist` (`config.job_plist`, naming the bundle's final path). The bundle is signed with the certificate `Bilby Backup Local Signing` when the keychain has it as a valid code-signing identity (`security find-identity -v -p codesigning`, read-only; made once by the user, [new-mac.md](new-mac.md#signing-certificate)), so macOS keeps the app's permissions across rebuilds; otherwise ad hoc (`-s -`), and `install-app` says what that risks.
- **`Contents/MacOS/Bilby Backup`:** a small Objective-C launcher, compiled at install time with `xcrun clang` (Foundation and ServiceManagement). With `--backup /usr/bin/lockf …` it is the job's program: it runs the lockf command as its child, passes SIGTERM, SIGINT and SIGHUP on, exits with the child's code (128 + n for signal n), and refuses any command but lockf. Before starting it, it turns on downloading evicted (dataless) iCloud files for itself (`setiopolicy_np`, `IOPOL_MATERIALIZE_DATALESS_FILES_ON`), inherited by lockf, the script and osxphotos; a launchd job starts with it off ([why](backup-system.md#whose-permissions-the-job-has)). If that fails it says so on stderr and runs anyway; the job's plist names it as `BundleProgram`, so macOS counts the backup's file access as the app's. With `--service status|register|unregister` it calls `SMAppService` for the job and prints `status <n>`, with `error <text>` first on failure; `SMAppService` acts for the bundle of the calling process, which is why registering goes through the app's own executable. It loads Homebrew's Python framework through its `opt` path (which survives patch upgrades), sets `__PYVENV_LAUNCHER__` to the `.venv` and runs Python in its own process. It logs to `~/Library/Logs/Bilby Backup/app.log` (moved to `app.log.1` past 5 MB; the folder was `photos-backup-monitor` until 2026-11-13, left as it was) and shows an alert asking for a rebuild if Homebrew Python or the project moves.
- **Why compiled:** macOS names an app after the process's bundle. `.venv/bin/python` is Homebrew's stub, which re-executes Python.app's binary, so a bundle that runs it still shows "Python". A shell script that execs a copy of the interpreter gets the name right, but Accessibility then sees a process "python" with pid 0, and window managers can't manage its windows. The compiled launcher shows the app's name with its real pid. Verified 2026-11-09: the process and `lsappinfo` name were the app's ("Photos Backup Monitor", as it was then called).
- **Built beside the destination, then swapped in;** an app of the same name that pbm didn't make (another bundle id) is never replaced. This and the app's log are app-owned writes, recorded in `test_guards.py`'s `WRITES` (agreed with the user, 2026-11-09). Phase 5 also permits the backup settings file for the reason above.
- **Renamed Photos Backup in Phase 6** (it was Photos Backup Monitor). The package `pbm`, the bundle id and the app's log folder kept their names, so nothing else moves. Bilby Backup (2026-12-21) is a new app: it removes no earlier app and recognises only its own bundle id.
- **Run from Terminal** (`python -m pbm`), the process is Python.app's. `gui/macos.set_app_name` sets the main bundle's `CFBundleName` in memory (through the Objective-C runtime with `ctypes`) before the `QApplication` is made, so the menu bar still says Photos Backup; the Dock may still say Python there.
- **Icon:** the user's own design (2026-11-09): a white six-blade camera aperture inside a circular arrow whose tail fades out, on black. Kept exactly as drawn in `icons.APP`; Qt renders its mask. `theme.app_icon()` sets it as the window icon too.

The backup script lives **outside the signed bundle**, at `~/Library/Application Support/Bilby Backup/bilby-backup.sh`, copied from `config.SCRIPT_SOURCE`. Do not move it back into Resources: script edits there would change the cdhash and invalidate the job's BTM record on every change. Photos/iCloud permissions and downloading evicted files come from the launcher being the job's responsible process, not the script's location. Since Phase 14 the app installs it, not `install-app`: `setup.install_script` (on first launch, and with Update Backup Script when the bundled script differs) creates a private temporary sibling, writes it, makes it executable (`0755`) and atomically renames it into place, only while idle and holding the backup lock. Never write the installed file in place: bash reads incrementally, and an open reader must retain the old inode. A missing script while the job isn't registered is a first launch; a registered job without a readable script gets a callout, and the welcome screen's Continue installs it again.

**First launch (since 2026-12-22)** (`gui/first_launch`, `setup.first_launch`): with no script and no registered job, the window installs the script by itself and, for a main backup never set up, writes main's removed record ([why](backup-system.md#multiple-backups-phase-8)). Then the New Backup screen opens by itself: the same `BackupDialog` as the + button, with `first=True`, which shows what to expect from macOS and creates the backup switched on (`settings.create_backup(..., enabled=True)`; + still makes it off). Then Set Up Scheduled Backups or Not Now, as before. Cancelled, or with every backup deleted, the window shows **No backups yet** and Add Backup in place of the sidebar and tabs; the toolbar's Run Backup Now and Open buttons are off, and the refresh carries main's own status, shown nowhere. After an update, `setup.ask_for_access` asks for Photos only when a Photos backup exists, and looks inside every backup's source and destination folders. Tests install the script by default (`conftest.isolated`), as a real install has it everywhere but at first launch, which would otherwise open the modal New Backup screen in every window test.

### The downloadable app (Phase 14)

Why (user, 2026-12-21): anyone can download Bilby Backup from GitHub as a DMG, drag it to Applications, allow it once and use it, with no Homebrew, checkout or developer tools. Releases are built by GitHub from a tag ([releasing.md](releasing.md)). Decisions, with their reasons:

- **No Developer ID or notarization.** Users allow the app once (Read Me First: Open Anyway, or `xattr -dr com.apple.quarantine`), as RapidRAW does. Releases are signed ad hoc; the local certificate's private key never leaves this Mac. Ad hoc signing loses Photos access on every update; rather than a release certificate, the app finishes an update by itself and asks for access while the user is there ([The rebuild problem](backup-system.md#the-rebuild-problem), user 2026-12-22).
- **The name, checked 2026-12-21:** no Mac app or backup tool is called Bilby (there's a small game, Bilby Blue). `bilby` on PyPI is a physics library, so the Python package stays `pbm` and is never published as `bilby`. There was no trademark search.
- **A whole new app** (user, 2026-12-21 and 2026-12-22): its own bundle id (`io.github.lemerv.bilby-backup`), label (`io.github.lemerv.bilby-backup.job`) and files, all under its own name; no earlier app's names or paths, and the code for earlier apps is removed. How this Mac moves over is designed when that's done (plan.md › Outstanding).
- **Apple silicon only, macOS 13 or later** (`SMAppService`): one arm64 DMG.
- **osxphotos is bundled and pinned,** so every user runs the version that was tested, with nothing to install and no Homebrew upgrade that breaks the backup. The cost: about 145 MB before compression, and a new osxphotos needs a new release (change the pin in `packaging/versions.toml`, run the tests and the parsers against real logs, release).
- **Everything is pinned** in `packaging/versions.toml` and `requirements-app.txt` (pip-compile with hashes). Downloads are cached in `~/Library/Caches/bilby-backup-build/` and checked by SHA-256 on every use; the app is built in a temporary folder and moved into `dist/` (both recorded in `test_guards.py`).
- **The job's plist names no paths,** since a prebuilt DMG can't know the user's home folder: the launcher builds `lockf -k -t 0 <lock> /bin/bash <script>` itself from `$HOME` and accepts no other command, and puts `Contents/Resources/bin` first on `PATH`.
- **`/Applications` only** (`setup.misplaced`): the job names a fixed bundle, and a quarantined app opened from the DMG or Downloads runs from a random read-only copy (App Translocation). Opened anywhere else, it says to move it to Applications and quits.
- **No built-in export folder:** the script's old default was one Mac's own iCloud folder. Now nothing is backed up until the user chooses one; a backup without one logs "no export folder is set" once a day and stops.
- **rsync for folder backups** is the app's own or Homebrew's, never `/usr/bin/rsync` (openrsync can't do the job: [backup-system.md](backup-system.md)).
- **The app installs its own script** (`pbm.setup`): on first launch, and with Update Backup Script when a new version ships a different one; until that click, backups keep the old script.
- **First launch opens the New Backup screen** (2026-12-22, above).

### The self-contained bundle (Phase 14 spike, 2026-12-21)

Checked in a throwaway bundle (`io.github.lemerv.bilby-backup.spike`) before writing `pbm.build_app`:

- **Python:** python-build-standalone `20261215`, `cpython-3.13.18+20261215-aarch64-apple-darwin-install_only_stripped.tar.gz`, checked against the release's `SHA256SUMS`. `lib/libpython3.13.dylib` has the install name `@rpath/libpython3.13.dylib`, so the folder can move. The launcher finds its own path (`_NSGetExecutablePath`, `realpath`), sets `PYTHONHOME` to `Contents/Resources/python`, `dlopen`s the library and calls `Py_BytesMain` with `-I`. Inside the bundle `sys.executable` is the launcher, not a Python, so nothing may run `sys.executable -m …`: the osxphotos wrapper execs `python/bin/python3 -I -m osxphotos` itself.
- **What's kept:** installed with PySide6-Essentials 6.12.0, osxphotos 0.78.0 and pbm it's 527 MB. The app imports only QtCore, QtGui, QtWidgets and QtSvg, which link only to each other, QtDBus, `libpyside6` and `libshiboken6`. Kept: those five frameworks and four modules, the `cocoa` and `offscreen` platform plugins, the `macos` style, the `svg` and `icns` image formats and the `svg` icon engine. Left out: Qt's other frameworks and modules, its tools (Designer, Linguist, Assistant, qml*), QML, translations, metatypes, headers, and from Python pip, `test`, `idlelib`, `tkinter` and Tcl/Tk. That's 217 MB; the app was 237 MB and a ULFO DMG of it **120 MB**. Everything osxphotos depends on stays.
- **Tests:** the suite passes on that Python (916 passed, run from the repo with its `src`), apart from the tests that import `PySide6.QtTest`, which isn't shipped. CI runs on its own Python with the full PySide6.
- **Package data:** `pyproject.toml` must list `backup_system/*.sh` and `app_icons/*.svg`; an installed pbm otherwise has neither.
- **rsync 3.5.2** from `download.samba.org` (SHA-256 `a10d591825251e070f74c98df3daad195def4ed81b4a2de16169026aea33f6c8`, the same as Homebrew's), configured with `--disable-openssl --disable-xxhash --disable-zstd --disable-lz4 --disable-idn --disable-md2man` (configure stops without `--disable-idn`). It links only to `libSystem`, `libiconv` and `libcharset`, keeps ACLs, xattrs and crtimes, and passes `test_folder_integration.py` pointed at it. It has only md5 checksums; the script copies locally with `--whole-file`, so it uses none.
- **Signing:** ad hoc, from the inside out (each `.so` and `.dylib`, the Qt frameworks, `rsync`, `python3.13`, then the bundle) passes `codesign --verify --deep --strict`. Changing any file in Resources needs the bundle signed again.
- **The path-free job:** a plist with only `Label`, `BundleProgram`, `ProgramArguments = ["<name>", "--backup"]` and `StartInterval` registers with `SMAppService` (status 1, nothing to approve) and runs. Launchd gives the job the user's `HOME`, the working folder `/` and `PATH=/usr/bin:/bin:/usr/sbin:/sbin`; the launcher put `Contents/Resources/bin` first, and `command -v` found the bundle's rsync and osxphotos.
- **Photos access is the app's:** the bundled osxphotos run from VS Code's terminal was refused copying `Photos.sqlite`; run by the app opened from Finder, after the user allowed Photos for it, `osxphotos albums --json` listed every album. osxphotos writes `osxphotos_crash.log` into its working folder when it crashes.

## Testing

- `.venv/bin/python -m pytest`. GUI tests use one offscreen `QApplication` (`qapp` in conftest).
- **Real logs, copied:** tests and spikes use copies of real logs in `reference/` (git-ignored, since they name every photo), and cut-down synthetic logs in `tests/fixtures/` for each outcome (completed, failed with errors, missing summary, interrupted, half-written last line, Markdown-styled, empty). Never point a test at the live log folder; set the `PBM_*` paths to temporary ones.
- **`launchctl` in tests** is a stand-in that returns recorded `launchctl print` output (`tests/fixtures/launchctl/`), so tests never query or kick the real agent. It records kickstart, bootout and bootstrap.
- **The app's launcher in tests** is `tests/fixtures/fake-launcher` (`conftest.Backup.install_app()` puts it where `PBM_APP`'s launcher would be). It keeps the registration in `FAKE_SERVICE_STATE` and records `service <verb>`; `Backup.calls()` lists what the stand-ins recorded. The real `--service register` is never run in tests: a test-built bundle has the real bundle id. The install tests run only an unknown mode, which registers nothing.
- **Every test is isolated** (`conftest.isolated`, autouse): all `PBM_*` paths (including `PBM_APP` and the old agent's) point into `tmp_path` and `PBM_LAUNCHCTL` at the stand-in, so a test can't read the live logs or reach the real agent even by accident. The stand-in records kickstarts in `kickstarts.txt`.
- **GUI tests delete their windows** (`test_gui.close`): a closed window left alive is restyled by every later `setStyleSheet`, which made each test slower than the last (1.5 s a window by the end).
- **Dialogs in tests:** `RunAction.asked` holds the open question; a `QTimer` clicks its button by text (`test_gui.answer`).
- **GUI test runs exit without Qt's teardown** (`conftest.pytest_unconfigure`, after the results print, keeping the exit status): background threads still running at teardown made Qt abort. Offscreen scripts that build a window end with `sys.stdout.flush()` and `os._exit(0)` for the same reason (without the flush, their output is lost).
- **Offscreen screenshots** of every tab, light and dark. `grab()` doesn't capture the native title bar; offscreen windows are never active, so default buttons render grey; the offscreen platform doesn't switch colour scheme by itself, even with `styleHints().setColorScheme()`: the screenshot script replaces `theme.is_dark` and sets a dark `QPalette` for the native (Fusion) widgets. Native widget sizes differ under offscreen (Fusion), so measure on the Mac (`QT_QPA_PLATFORM=cocoa`, `WA_DontShowOnScreen`). The palette needs `Disabled` colours too, or disabled buttons look enabled. Screenshots use copies of logs in a temporary folder and the stand-in launchctl and launcher, never the real agent.


## Multiple backups (Phase 8)

`config.Backup` names a backup's settings, marker, absence day, request, database and logs.
`main_backup(cfg)` retains every pre-existing path. `Config.for_backup` supplies a scoped
view to existing editors/readers while retaining the main paths and app-wide state root;
job identity, script, launcher and lock are shared. `config.backups` includes disabled
backups for display and can include removed backups for overlap checks. IDs are validated,
and new IDs count every reserved folder, including removed or incomplete creations.
`PBM_STATE` and `PBM_LOGS` relocate all added paths too. No database is opened.

The `active` reader is read-only, bounded, nonblocking and rejects symlinks, partial records,
invalid IDs/log paths, future timestamps and dead process IDs. An active record is trusted
only while launchd says running. Multi-backup scripts require this record for progress;
a running job without one is checking backups. Older installed single-backup scripts retain
their existing status behaviour until installation; they cannot write the record.
The refresh shares one launchd answer and a total half-second history budget across cached
per-backup monitors/histories. History and missing baselines never cross backup folders.

`controls` writes the selected backup's request and returns without starting the job when
another backup runs. Sidebar mutations reread current settings through `service.update_backup`.
Folder choices and saves use `service.destination_check`, including removed destinations and
resolved symlinks. `volume_info` returns a UUID only for external disks; network shares use
paths only. These are read-only commands through `core.run`; job registration is unchanged.


The sidebar (`gui/backup_list`) draws the shared refresh's snapshots and runs named
settings actions on its own `Background`. Add/Duplicate (`gui/backup_dialog`) use the
guided folder chooser and revalidate the folder on creation. `settings_view` caches one
editor per backup; a save started before switching still finishes. Closing
waits for settings writes, including sidebar writes. The toolbar opens the
selected backup's effective export folder, rather than the script's default.

**Sidebar rows (2026-11-18).** `gui/backup_row` draws each row: status dot and name, the
status, the source and the destination (each with the icon Finder shows, and only the final
folder's name: full paths were too long; the tooltip has them), and the last success. The
item's text keeps every line for VoiceOver. Icons: the Photos app; a folder backup's own
folder; Finder's iCloud Drive item (the iCloud Drive folder's own icon is a plain folder);
the drive under `/Volumes/<name>`; the Mac's disk otherwise; `External.icns` or
`GenericFolderIcon.icns` when the place isn't there now. `place_icons.icon_png` reads each
place once, on the sidebar's own `Background` (about 70 ms for the first, loading AppKit, then
2–5 ms; 128 px PNGs), and the sidebar keeps them. NSWorkspace off the main thread worked
in every test; Apple doesn't state it either way. The sidebar sits in a `QSplitter`
(`#sidebarSplit`, a 5 px transparent handle beside its hairline): 300 px when the window
opens, dragged between 220 and 480. The width isn't remembered between launches; that would
be a new preferences write.

**Sidebar/status polish (2026-11-19).** Rows also show Daily/Weekly and monochrome arrows
leaving/entering a tray before the Finder source/destination icons. VoiceOver text and
tooltips explicitly name Source and Destination. The last-success date adds calendar days
for daily schedules or whole weeks for weekly schedules (today/this week below one unit).
The sidebar omits the time to leave room for the age; its tooltip and the Dashboard retain
the timestamp. Dashboard Last run also adds the schedule's relative age to its finish time.

Unavailable sources/destinations keep their status title but use grey below three missed
periods, amber from three, and red from five, in both the sidebar dot and Dashboard badge.
`BackupStatus.indicator` supplies this presentation independently of the run outcome: an
unavailable History result does not become a failed run. Missing destinations take priority
over an earlier success even within the same period. Off, Pause, queued and running states
retain their own indicators.

`status.missed_periods` counts completed periods after the last-success marker's period,
using the current schedule's start hour and weekly weekday. The current period is still
open and isn't counted. Without a valid success marker it counts from the oldest recorded
attempt's period; without either there is no known missed period. Repeated checks/retries
do not add periods, and a new success resets the count. This derives overdue periods from
existing evidence, not a stored record of missed scheduler invocations: past pauses, off
intervals and previous schedule settings cannot be reconstructed. No new state file is written.

App-wide setup, uninstall, repair and paths live in `settings_window` / `app_settings`,
opened with Cmd-comma. `setup_banner` remains above every tab. `chrome` owns the toolbar
and tab-bar construction; MainWindow's guard ceiling is reduced from 244 to 227 lines.
Old single-backup UI tests use an installed script without the new declaration; dedicated
multiple-backup UI tests exercise the updated script and separate state.


## Stop and Pause (Phase 10)

`settings` owns strict local pause times, the four lengths,
expiry and immediate read/modify/save through its existing writer. `service.save_backup_options`
preserves the current pause as it does the independent name and on/off state. Log options
retain each run's recorded pause; current settings never fill old logs' gaps.

The exact stopped line supplies `logs.Outcome.STOPPED` and an end time; `status` and `history`
carry it through without current progress or missing-count baseline changes. Paused status
uses the settings time only while it is still in effect, yields to Off, and yields to a
requested/running turn. No next-run time is invented.

`gui.backup_controls` owns its Background, menu, single Cancel-default confirmation and
explicit write lifecycle. It checks current evidence before asking and repeats it before
sending TERM. A backup that starts after an idle Pause preflight requires another confirmed
attempt. Resume needs no process query. Dashboard retains the controller through restyling;
MainWindow only passes the selected snapshot and closes/waits for the worker within its
unchanged 227-line ceiling. No new layer or GUI IO exception was needed.

The launcher already spawns lockf and relays signals to that child (it does not exec lockf,
contrary to the handoff's wording). Phase 10 changes neither launcher nor job; signalling the
script still avoids depending on lockf's relay behaviour and preserves the bundle signature.
See backup-system.md for process-group cleanup and the osxphotos interruption limits.
