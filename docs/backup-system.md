# The backup system

The backup, as found in the real files on 2026-11-08, with later findings dated below. Since Phase 6 its scheduled job ships inside the app; since 2026-11-14 its script installs separately in Application Support ([Since Phase 6: the app's job](#since-phase-6-the-apps-job)); everything else stays where it was. Anything marked **(to verify)** is expected but not yet seen; check it before building on it, then update this page.

## Pipeline

Apple Photos → osxphotos → the export folder (by default in iCloud Drive, `# Pictures/iCloud Photos Export`; a drive or another folder if the settings say so).

## Paths

| What | Path |
|------|------|
| Script | `~/Library/Application Support/Bilby Backup/bilby-backup.sh` (the code since 2026-12-21; this Mac still has `Application Support/Photos Backup/` until it moves to Bilby Backup) (source: `src/pbm/backup_system/osxphotos-backup.sh`). Phase 6 until 2026-11-14: `~/Applications/Photos Backup.app/Contents/Resources/osxphotos-backup.sh`; before Phase 6: `~/.local/bin/osxphotos-backup.sh` |
| The job | `~/Applications/Bilby Backup.app/Contents/Library/LaunchAgents/io.github.lemerv.bilby-backup.job.plist`, label `io.github.lemerv.bilby-backup.job` (the code since 2026-12-21; this Mac still runs `local.photos-backup.job` from `~/Applications/Photos Backup.app` until it moves to Bilby Backup), registered with `SMAppService` (built by `config.job_plist`). Until 2026-11-13 the label was `com.local.osxphotos-backup` ([The job's label](#the-jobs-label)). Before Phase 6: `~/Library/LaunchAgents/com.local.osxphotos-backup.plist` |
| Export database | `~/Library/Application Support/Bilby Backup/export.db` (SQLite, WAL: `-wal` and `-shm` beside it) |
| Success marker | `~/Library/Application Support/Bilby Backup/last-successful-backup`, one line: since Phase 7 `YYYY-MM-DD HH:MM` (when the successful run started), before then `YYYY-MM-DD` |
| Destination unavailable | `~/Library/Application Support/Bilby Backup/destination-unavailable`, one line `YYYY-MM-DD`: the day the script last logged a missing export folder (Phase 7, the script's own). A folder backup's removal stop writes `YYYY-MM-DD brake` instead (Phase 11), so the two never silence each other |
| Failed attempts | `~/Library/Application Support/Bilby Backup/failed-attempts` (each added backup's in its own folder), one `YYYY-MM-DD HH:MM` line per finished failed run in the current period: when it started ([Retries after a failed run](#retries-after-a-failed-run-2026-11-17)) |
| Run-again request | `~/Library/Application Support/Bilby Backup/run-now`, one-off labelled `kind=run-again` and `requested=<unix seconds>`; consumed by the script |
| Backup settings | `~/Library/Application Support/Bilby Backup/backup-settings`, optional `key=value` file (Phase 5) |
| Lock file | `~/Library/Application Support/Bilby Backup/backup.lock` (empty, always there) |
| Logs | `~/Library/Logs/Bilby Backup/backup-YYYY-MM-DD_HH-MM-SS.log`, one per run |
| launchd's own logs | `launchd.stdout.log`, `launchd.stderr.log` in the same folder |
| Destination | The script's built-in `DEST`: `~/Library/Mobile Documents/com~apple~CloudDocs/# Pictures/iCloud Photos Export` (a literal `# ` in `# Pictures`). Since Phase 7 the settings' `destination=` replaces it |
| osxphotos | `/opt/homebrew/bin/osxphotos`, version 0.78.0, on Homebrew Python 3.13 |

The script, plist and destination are read from the plist and the script where practical, not copied into code (see [architecture.md](architecture.md#paths-and-configuration)).

## Multiple backups (Phase 8)

The same Photos library can be exported to several destinations. The existing backup
is `main`, named **iCloud Drive** by default. Every existing path in the table above is
unchanged, including its export database and logs. The launcher, plist, label, interval,
lockf and lock file are unchanged too. Added backups have IDs `b2`, `b3`, …, never reused;
removed, deleted and incomplete creation folders reserve their IDs. IDs match `[a-z0-9]+`.

Each added backup keeps these files under `~/Library/Application Support/Bilby Backup/backups/<id>/`:
`backup-settings`, `last-successful-backup`, `destination-unavailable`, `run-now`, and
`export.db`. Its logs are under `~/Library/Logs/Bilby Backup/<id>/`.
The app names databases only; it never opens them or copies exports between folders.

Settings add `name` (1–60 characters on one line, no control characters),
`enabled=yes|no`, `removed=yes|no`, and `volume_uuid` (empty for non-external destinations).
Missing keys preserve main's existing defaults. Settings remain parsed data, never sourced.
New and duplicated backups start off and get a fresh database of their own. Main cannot
be removed.

**Since first launch opens the New Backup screen (2026-12-22),** a new install's main
backup holds only the one-line removed record (`removed=yes`), written once at first launch
when main has no settings file and no marker, and the first backup is `b2`, Photos or
folder, switched on. Why: main was always a Photos backup, so someone without a Photos
library got a backup that failed every day with no explanation. The script needs no
change: `read_settings` then `[ "$REMOVED" = yes ] && exit 0` skips main before any log,
warning, marker, `destination-unavailable` or `failed-attempts`, and the pass's ordering
skips it too (`test_main_as_a_removed_record_is_skipped_quietly_and_others_run`). The app
lists that main nowhere (`config.backups`), like a deleted backup. A main with real
settings (an existing install) carries on as before; nothing migrates.

**Remove deletes the backup's own records (2026-12-15, approved write).**
`service.delete_backup`, only while the job is idle (launchd and the `active` record) and
under the exclusive `flock` on `backup.lock`: it replaces `backups/<id>/backup-settings`
with the single line `removed=yes` (through a private sibling and `os.replace`), unlinks
every other file in `backups/<id>/` (marker, absence day, run request, failed attempts and
the export database with any `-wal`/`-shm`, by name, never opened), and removes
`~/Library/Logs/Bilby Backup/<id>/`. A subfolder there, or a logs folder that is a
symbolic link, is left and reported. It never touches the destination, its mirror, its
`Removed/` folders, `<export folder> Removed/` or the source. Settings are replaced first,
so an interrupted delete leaves a removed backup the script skips; deleting again
finishes it. The question names what is deleted and what stays, Cancel is the default,
and a Photos backup adds that the same folder later means a full re-export.

**The record that keeps the ID** is that one-line settings file
(`settings.DELETED_RECORD`). The installed script (unchanged; identical to the repo's on
2026-12-15) skips it as removed without a warning, and its overlap check reads no
destination from it (`tests/test_multiple_script.py`, `tests/test_folder_backup.py` run
the script against it). The app lists it nowhere (`config.backups` skips it even with
`include_removed`), so it blocks no destination or source.

**Backups removed before this** (`removed=yes` with their records kept) still block
their folders. App Settings › Removed backups lists them with Delete…, the same question;
nothing is deleted automatically.

Destinations cannot equal, contain, or sit inside another backup's destination, including
removed (not deleted) backups, after resolving symlinks. The chooser and Save/Create both
check this. A folder that already holds files (a deleted backup's old export, say) warns,
with Cancel the default, instead of being refused: the export goes in beside the files,
and a photo already there is exported again as a second copy.
A folder backup's source may contain a **Photos** backup's export folder (agreed
2026-12-02, so a folder of projects can be copied with a Photos export inside it):
the copy only reads it, and backups run one at a time under the lock, so the export
is never written while it's copied. Everything else stays refused: a source at or
inside any destination, a source containing a folder backup's destination (two
mirrors could copy each other and nest without end), and a destination overlapping
its own source. The clean-up move's `<export folder> Removed/` may likewise sit
inside a folder backup's source.

The installed script must declare `BACKUPS_DIR=` before the app offers Add, Duplicate
or metadata changes; until then main's settings saves write only the old supported keys.
The update is installed by the user while idle, with no job registration change needed.

### The single pass

At pass start, the script records the clock and removes a stale `active` file. Under the
existing lock it freezes the eligible backup IDs: main and valid, enabled, non-removed
added backups with regular readable settings files, plus any off (`enabled=no`),
non-removed backup with a valid Run Backup Now request (Phase 9c). Invalid IDs/folders/files warn on
stderr. Each turn rereads settings; unreadable or invalid added destinations are skipped
with a warning rather than falling back to main's destination. A backup added during a
pass waits for the next check.

Initial ordering is: fresh requests first, then backups with a success marker, then
backups without one; IDs sort within each group. Each turn reads its own start time for
its schedule, unavailable day and success marker; request expiry keeps the original pass
start even across days. Each turn runs in a subshell so failure,
unavailability and early exit cannot alter another backup's state. The existing export
arguments, filename template, summary policy and sidecar retry stay the same. Each log
adds `Backup: <id> <name>` immediately after `Backup started:`. Two turns starting in the
same second get separate timestamped logs. Each backup retains its own success marker,
unavailable day, retry output, history and missing-count baseline. Pass exit is 1 if
any export failed, otherwise 0; individual logs retain their actual result codes.

During export (including the sidecar retry), the script atomically publishes
`~/Library/Application Support/Bilby Backup/active` with complete `backup=`, `pid=`, `log=` and `started=`
lines. `pid` is the script's PID (Bash's `$$`, shared by its turn subshell), and `started`
is Unix seconds for that export. The record is removed at turn end, including signal
cleanup; an interrupted pass's leftover is removed at the next start. The app trusts a
complete record only while launchd says running and that script PID still exists.
Current progress uses exactly the record's log; a running job without a valid record is
**Checking backups**. Old installed single-backup scripts keep their pre-update display.

After each turn the script rescans frozen members for requests made since pass start,
then the backups that were off at pass start (Phase 9c), so a request made during the
pass runs an off backup too.
A newly queued request goes before remaining scheduled turns. A pending backup uses its
scheduled turn for the request; one already checked gets at most one extra requested turn.
Further requests after that allowance are consumed, so repeated clicks cannot keep the
pass alive indefinitely. Main's paths and complete osxphotos arguments are asserted by
an isolated migration test.

### Requests and drive identity

Requests keep `kind=run-again` and `requested=<unix seconds>`, adding `backup=<id>`.
An old request without `backup=` can target main only. Requests are read as bounded data,
never followed through symlinks, and consumed when handled, even if invalid. Validity's
lower bound is pass start minus 900 seconds; its upper bound is current time plus 60
seconds. A request queued during a 31-hour export therefore remains valid in that pass.
While the job is idle, Run Backup Now writes the selected request and starts the same
job; while another backup runs it writes only the request and displays **Waiting**.
The active backup is refused. A request arriving at pass end can run at the next check.
Removed backups never run, not even for a request (their request is left alone).

**Off backups run only for a request (Phase 9c, asked by the user 2026-11-15).** Turning a
backup off stops its scheduled runs only. An off, non-removed backup joins a pass only
with a valid request (at pass start, or fresh during the pass through the rescan), and
gets that one requested turn, never a scheduled one: a turn for an off backup without a
valid request exits before any log. Validity, consumption, the one-extra-turn allowance
and ordering are the same as for a backup that's on. The run is an ordinary requested
run: its own log with `Requested:`, history row and missing baseline; it writes the
success marker on success (harmless while off, and correct if it's turned on later);
a missing or wrong destination logs **Destination not available** on every request.
An off backup's request that's expired or invalid isn't touched, since it never joins.
The Dashboard says the backup is off and
runs only when you press Run Backup Now; an off backup that has never succeeded asks
first with the same first-export warning as turning it on (`text.FIRST_EXPORT`), Cancel
being the default. While another backup runs, the request shows **Waiting**, as now.
Before 9c (scripts installed up to Phase 9) off and removed backups never ran because
of a request.

For an external disk, read-only `diskutil info -plist` records `VolumeUUID` when selecting
its destination. Before exporting, the script checks the UUID again, bounding diskutil
to about ten seconds. It asks diskutil about the device holding the folder (`stat -f %Sd`,
e.g. `disk5s1`), never the folder itself: diskutil answers only for a disk or mount point and
says "Could not find disk" for a folder inside one (found 2026-11-15, when every export folder
inside a drive was wrongly reported as a different drive). A mismatch or unreadable identity writes **Destination not available:
a different drive is mounted at …**, at most once daily (explicit manual requests still
log their result). No export or success marker follows. Network shares use path checks
only. Real external-disk permissions and diskutil under the background job are still
**(to verify)**.

### Scope and deferred work

Backups run sequentially. Parallel exports, seeding a new backup from another export,
copying between destinations, automatic share mounting, deleting backup data, removing
main and manual backup reordering remain deferred. Stop and Pause are described below.

## The LaunchAgent

`ProgramArguments`: `/usr/bin/lockf -k -t 0 ~/.local/share/osxphotos/backup.lock /bin/bash <script>` (the Application Support script since 2026-11-14; the bundle's script in Phase 6; `~/.local/bin/osxphotos-backup.sh` before). `StartInterval` 900. `StandardOutPath` and `StandardErrorPath` go to the two launchd logs. No `RunAtLoad`. It's loaded at login.

- **`lockf -k -t 0`:** takes the lock without waiting; `-k` keeps the file afterwards. So the file's existence says nothing. A second copy started while one holds the lock exits at once. `man lockf` (read 2026-11-13) says it uses BSD-style `flock(2)` locks and exits 75 (`EX_TEMPFAIL`) when the file is already locked; not yet seen in a real run. So the app's own exclusive `flock` (Phase 6, `service.held_lock`) stops a scheduled run from starting the script while the app changes the job.
- **`StartInterval` firings are missed, not queued:** `man launchd.plist` says an interval that falls while the Mac is asleep is missed, and one that falls while the job is still running is missed too. (Coalescing missed runs into one on wake is `StartCalendarInterval`'s behaviour, not this.) So after waking, the next run comes at the next interval, up to 15 minutes later.
- **`launchctl kickstart`** without `-k` on a running job doesn't start a second one **(to verify: what it prints and its exit status)**. `kickstart -k` kills the running one first, so the app never passes `-k`.
- **Sleep:** `caffeinate -i` stops idle sleep, not lid-close sleep. When the Mac sleeps mid-export, the process is suspended, not killed, and the log just stops growing until it wakes **(to verify)**.

### `launchctl print gui/<uid>/<label>`

Seen while the first export ran, from the old LaunchAgent (label `com.local.osxphotos-backup`; abridged):

```text
gui/501/com.local.osxphotos-backup = {
	active count = 1
	path = ~/Library/LaunchAgents/com.local.osxphotos-backup.plist
	type = LaunchAgent
	state = running
	program = /usr/bin/lockf
	arguments = { … }
	stdout path = …/launchd.stdout.log
	stderr path = …/launchd.stderr.log
	…
	runs = 1
	pid = 90958
	immediate reason = non-ipc demand
	…
```

Verified on 2026-11-08 while a first export ran (recorded in `tests/fixtures/launchctl/running.txt`):

- **Only the service's own fields count:** they're indented one tab. Nested blocks (`resource coalition`, `jetsam coalition`) have fields of the same name, including `state = active`, which say nothing about the job. `pbm.launchd` reads only one-tab fields.
- Running: `state = running` and `pid = 90958`.
- Before the job's first exit: `last exit code = (never exited)`. The app shows that text and treats the code as unknown.
- The interval: `run interval = 900 seconds`. The plist's `StartInterval` is the fallback.
- No next-run time is printed. The app shows the interval and never computes a "next run at".
- Loaded: the command succeeds. Not loaded (verified 2026-11-13 with the Phase 6 spike's job after unregistering it): exit status 113, printing `Bad request.` then `Could not find service "<label>" in domain for user gui: 501`. The app treats a failure mentioning "Could not find service" as not loaded, and any other failure as unknown.
- Idle (verified 2026-11-13): `state = not running`, no `pid`, `last exit code = 0`. The fixtures `idle*.txt` are still derived from the running output; they match these fields.

The `pid` is `lockf`'s; bash, osxphotos and caffeinate are its descendants (seen with `ps`: lockf → bash → Python running osxphotos, with `caffeinate -i` beside it).

## Since Phase 6: the app's job

Agreed with the user 2026-11-13. Phase 6 placed the script and the job's plist inside `~/Applications/Photos Backup.app` (the script moved out on 2026-11-14, [below](#the-script)), and the job is registered with `SMAppService` from the app's own launcher (`--service register`), so macOS lists it under the app in Login Items. The label, `StartInterval` 900, lockf and lock file, launchd logs, state folder, marker, settings and export database are unchanged, so history and `--update` carry on. The only change in the plist is the script's path.

Found with a throwaway job (`local.pbm-spike.job`, StartInterval 10 s, in an ad hoc signed app in the scratchpad; removed afterwards), 2026-11-13:

- **Registering** an ad hoc signed app's job outside `/Applications` needed no approval and no developer account. `launchctl print` then shows `path = (submitted by smd.<pid>)`, `managed_by = com.apple.xpc.ServiceManagement` and the parent bundle id. A Photos prompt during a run names the program that asked (Python 3.13 here), not the app.
- **A registration survives the bundle being replaced at the same path** (renamed out, new one renamed in, as `install-app` does): status stays enabled, the job keeps firing, and it runs the new bundle's script. **Only while the job's program was lockf:** once it's the app's own launcher, a rebuilt bundle can't start until the job is registered again (below, 2026-11-13 22:07).
- **launchd keeps the plist it loaded when the job was registered.** Calling register again while enabled changes nothing; unregister then register loads the new plist, and resets `runs` to 0 and `last exit code` to `(never exited)`. So `install-app` registers again only when the plist changed.
- Running `launchctl kickstart` from the session was blocked by permissions; the user runs it in Terminal when needed.

- **SMAppService's status isn't evidence that the job is registered** (found 2026-11-13, after `install-app` built the bundle without migrating): with the old LaunchAgent loaded under the same label, the app's `--service status` said `status 1` (enabled), though nothing had been registered. `sfltool dumpbtm` (read-only) listed only the old agent ("lockf", legacy agent, enabled, grouped under "Unknown Developer") and no entry for Photos Backup. So status appears to follow the label launchd has loaded. Since register does nothing when status is already enabled, registering can't be trusted to have loaded anything: what counts is `launchctl print` showing `managed_by = com.apple.xpc.ServiceManagement`.

**Migrating a Mac set up before Phase 6** (`service.migrate`, offered by `install-app` as its own question, default no, only while idle): holding the lock, `launchctl bootout gui/<uid> <old plist>`, register the app's job, then wait up to 5 s for `launchctl print` to show the job with `managed_by = com.apple.xpc.ServiceManagement` (`service.app_job_loaded`). Only then are `~/.local/bin/osxphotos-backup.sh` and the old plist removed. If registering fails or the job doesn't appear (or macOS waits for approval in Login Items), the app's job is unregistered, the old agent is bootstrapped again and nothing is removed.

**Migrating a Mac set up before Phase 6, as found on 2026-11-13:** after `migrate`, `launchctl print` showed the job (`type = Submitted`, `managed_by = com.apple.xpc.ServiceManagement`), but `sfltool dumpbtm` (read-only) still listed only the old LaunchAgent's legacy record, under the same identifier, and **after a restart the registration was gone** (`Could not find service`, exit 113). The restart also cleared the old record. Set up again, the job got a proper record of its own (an agent, `0x8`, its parent the app's own record), and it survived the next restart. So a registration persists only when it gets its own record, and the old LaunchAgent's record blocks that until a restart clears it. Migrating such a Mac is therefore: migrate, restart, then Set Up Backup… once more. `migrate` keeps its check that launchd loaded the job; a new Mac has no old agent.

**Setting up** (`service.set_up`, from `install-app` or the window): refused when the export folder is missing, or has files (other than dot files) but no export database, unless the user chooses Start Anyway. Writes the default settings only when there's no settings file, and makes the state folder if it's missing. **Stop Scheduled Backups…** (`service.uninstall`, called Uninstall Backup… until 2026-12-15) unregisters the job; photos, exports, database, logs, marker and settings stay.

## The job's label

**Rule: a job's program is never changed under the same label. A new program needs a new label, and the job under the old label is unregistered.**

Why (found 2026-11-13, [above](#since-phase-6-the-apps-job)): when an app registers a background job, macOS keeps a hidden background-item record for it (`sfltool dumpbtm` lists them, read-only), keyed by the label, holding the program the job was first registered with. launchd only lets that program start the job. Unregistering, registering again and a restart all kept the record (only its generation went up), so once the plist named the app's launcher instead of `/usr/bin/lockf`, every start was killed (`Launch Constraint Violation`). The only ways out are a new label or `sfltool resetbtm`, which resets every app's background items and asks again for each; the user chose the new label.

**Renamed 2026-11-13**, decided with the user, so macOS makes fresh records for both the app and its job:

| What | Before | Since |
|------|--------|-------|
| The app's bundle id | `local.photos-backup-monitor` (still counted as ours, so `install-app` replaces that bundle) | `local.photos-backup` |
| The job's label (and its plist's file name in the bundle) | `com.local.osxphotos-backup` | `local.photos-backup.job` |
| The app's own log | `~/Library/Logs/photos-backup-monitor/app.log` (left as it was) | `~/Library/Logs/photos-backup/app.log` |

Unchanged: the display name Photos Backup, the state folder, settings, marker, lock, the backup's logs in `~/Library/Logs/osxphotos-backup`, launchd's logs, the export and its database, and the script's file name. So history, the schedule's period and `--update` carry on.

**Moving to the new label:** `install-app` sees that the installed bundle still holds its job under the old label and that it's registered or loaded. Holding the lock, and before the new bundle goes in, it unregisters that job through the installed launcher, which has the old plist name built in (`service.retire_earlier`); if it stays registered, nothing is replaced. Then it offers to set up, which registers the new label. A new bundle id means macOS treats the app as new: it may ask again for iCloud Drive (Files and Folders) and list it again in Login Items. The old background-item record is expected to go after a restart, its plist being gone **(to verify)**.

**Script-location history:** before Phase 6, `~/.local/bin/osxphotos-backup.sh`; Phase 6 placed it in the bundle's Resources. Approved 2026-11-14: move it to `~/Library/Application Support/Photos Backup/osxphotos-backup.sh`, separate from backup state. Bundling it meant every script edit changed the cdhash and broke the job's next start. `pbm install-app` atomically installs the external script under the backup lock, never writes in place, and leaves no second copy in Resources. The launcher still starts the job, retaining Photos/iCloud permissions and its inherited dataless-file policy.

## The script

`osxphotos-backup.sh`, in order:

1. Makes the log and state folders if they're missing, and reads the clock once (day, hour, weekday, time).
2. **Reads the settings file** (Phase 7 moved this before the skip check, since the schedule is in it). Warnings about bad lines wait until there's a log, so a skipped check still writes nothing. Then consumes and validates the one-off run-again request ([below](#explicit-run-backup-now-requests-2026-11-14)).
3. **Without a fresh run-again request, if the marker shows a success in the current period, or the first attempt and three retries have already failed in it ([below](#retries-after-a-failed-run-2026-11-17)), exits 0 at once** (Phase 7; before then: "if the marker holds today's date"). The period starts at `start_hour` each day (`daily`) or on `weekday` (`weekly`), or the one before if that's still ahead (`settings.period_start` computes the same; `tests/test_settings.py`'s `PERIODS` drives both). The marker is compared as text, `YYYY-MM-DD HH:MM`; an old `YYYY-MM-DD` counts as that day's 00:00, so the defaults behave exactly as before. Anything else in the marker counts as no success. A scheduled check writes no log. The app writes a request for every Run Backup Now, allowing an explicit repeat after success.
4. **If the export folder isn't a directory** (Phase 7: a drive unplugged, a share not mounted), and the `destination-unavailable` file doesn't already hold today's date, writes today's date there and a short log: `Backup started`, any warnings, `Settings: …`, `Destination not available: <path>`, `Backup finished: …, exit code: 0`. Later scheduled checks that day exit 0 quietly; a valid manual request always logs the absence, including `Requested: …`. No marker, so the backup runs once the folder is back.
5. Starts a log `backup-<date +%Y-%m-%d_%H-%M-%S>.log` and writes `Backup started: <date>`, then any deferred warnings, `Requested: Run Backup Now at <YYYY-MM-DD HH:MM:SS>` for a valid request, and the settings line: `Settings: skip_shared_albums=yes, missing_is_failure=yes, frequency=daily, weekday=sun, start_hour=0, raw_pairs=both, live_videos=yes, bursts=all, edited=both, xmp_sidecar=yes, album_keywords=yes, person_keywords=yes, cleanup=no, albums=0, destination=<path>`, then one `Album: <name>` line per chosen album (Phase 9's keys; Phase 5's script logged only the first two; older logs have no settings line). The destination is always the effective folder, last on the line, written as is.
   **Then tidies that backup's own log folder** (agreed 2026-11-30): gzips each leftover `backup-YYYY-MM-DD_HH-MM-SS.csv` (a stopped or interrupted run's report; regular files only, skipped when a `.csv.gz` of the name exists), and removes its `backup-YYYY-MM-DD_HH-MM-SS.log` files from more than 90 days before the run's start, always keeping its newest 30 and the run's own. Nothing else, and not the other backups' folders (main's folder holds theirs). When it did anything it logs `Tidied: <n> leftover reports compressed, <n> logs from before <date> removed`; a problem is a warning, never a failed run. **History loses the rows for removed logs.** Folder backups tidy the same way. Why: the logs reached nearly 1 GB in a few weeks and nothing removed them; stopped runs' reports stayed uncompressed outside keep-30.
6. Runs `caffeinate -i osxphotos export <dest> --exportdb <db> --filename "{created.strftime,%Y-%m-%d_%H-%M-%S}_{original_name}" --update --ignore-signature --download-missing --use-photokit --not-hidden --not-shared --export-by-date --sidecar xmp --album-keyword --person-keyword --keyword-template "{favorite?Favourite,}" --touch-file --verbose`, its stdout and stderr appended to the log. Phase 5 builds the optional `--not-shared` argument as a Bash array. osxphotos is found on PATH, falling back to `/opt/homebrew/bin/osxphotos` when launchd's PATH omits Homebrew; tests put a stub on PATH and isolate HOME in a temporary directory.
   - `--not-shared` (added 2026-11-10) leaves out photos in shared iCloud albums ("Search for photos not in shared iCloud album", in osxphotos 0.78.0's `cli/cli_params.py`). A shared photo saved into the library is its own library copy and is still exported. It isn't `--not-shared-library`, so an iCloud Shared Photo Library would still be exported. Shared-album photos exported before then stay in the destination: the script doesn't pass `--cleanup`. Why: see [Missing items and shared albums](#missing-items-and-shared-albums).
   - **Phase 9** (2026-11-15) builds `--album`, the skip options and the sidecar options (`--sidecar xmp`, `--album-keyword`, `--person-keyword`, `--keyword-template "{favorite?Favourite,}"`) from the settings as a Bash array, data only, and always adds `--report <log stem>.csv`; the sidecar retry's second pass adds `--append` so a run has one report. With the defaults the options are the same as before Phase 9, in a different order.
   - `--not-hidden` (added 2026-11-13, always on, not a setting) leaves out photos in the Hidden album. osxphotos can't fetch them through PhotoKit, so each hidden photo whose files aren't on this Mac was counted as missing and failed every run. Hidden photos exported before then stay in the destination (no `--cleanup`; the user decided on 2026-11-13 against offering it, see below). Settings shows whether the installed script passes it. Why: see [Missing items: hidden photos](#missing-items-hidden-photos).
7. **Evicted sidecars, retried once**: if osxphotos exited 0 and the log has `Resource deadlock avoided` lines, takes the quoted path from each (`'…'`, or `"…"` when the path holds a single quote). It keeps only regular files, not symlinks, under the destination ending `.xmp`, with no backslash (an escaped repr), `/../` or `/./`. It downloads at most 200 by reading each one (`cat -- <path> > /dev/null`, since 2026-11-13 19:45; `brctl download` before), each read stopped after 120 s so a hang can't hold the lock, then checks `stat -f %Sf` no longer says `dataless`. Each result is logged, a failure with the read's exit code and error message (`read failed, exit code 1: cat: …: Operation not permitted`). Over 200, it logs `More than 200 evicted sidecars; tried only the first 200 (N downloaded)`. While lockf was the job's first program every read was refused ([Whose permissions the job has](#whose-permissions-the-job-has)); since the job runs through the app, osxphotos downloads evicted sidecars itself and this retry is only a fallback. If at least one downloaded, it logs `Retrying after downloading N evicted sidecars` and runs the identical export once more, appending to the same log; that pass's exit code becomes the result. If none downloaded, it logs a warning and doesn't retry. Why: [iCloud Drive and evicted files](#icloud-drive-and-evicted-files).
8. If osxphotos exited 0, checks the last `Processed:` line. **With albums chosen** (Phase 9), no summary or `Processed: 0 ` gives `ERROR: No photos found in the chosen albums or folders; check they still exist in Photos`, result 1: osxphotos prints `Did not find any photos to export` and no summary for an album that doesn't exist (dry run, 2026-11-15), and a renamed album mustn't pass as a backup of nothing. Otherwise none gives `ERROR: Export summary not found`, and a non-zero `missing:` or `error:` gives `ERROR: Export reported missing files or errors`. Either sets the result to 1. Phase 5 permits missing files alone when `missing_is_failure=no`, logging `WARNING: Export reported missing files; missing_is_failure=no`. Errors, a missing summary and osxphotos's own non-zero exit always fail.
9. **Compresses the run's report** (`gzip`, to `backup-<time>.csv.gz`) and keeps that backup's newest 30, removing older files named exactly `backup-YYYY-MM-DD_HH-MM-SS.csv.gz` and nothing else (Phase 9, agreed 2026-11-15). A problem is logged as a warning and never fails the run.
10. Writes `Backup finished: <date>, exit code: <result>`.
11. Only if the result is 0, writes the marker: when this run started, `YYYY-MM-DD HH:MM` (Phase 7; before then today's date). The start, not the finish, so a run that began before a period's start hour doesn't count for the new period. Otherwise it records a failed attempt ([below](#retries-after-a-failed-run-2026-11-17)).

So the script's own exit code already accounts for missing files and errors. The app still reads the summary to show the counts.

### Retries after a failed run (2026-11-17)

**Why:** a backup whose failure doesn't go away by itself ran again at every 15-minute check. Found 2026-11-17: a backup with `missing_is_failure=yes` and a few items that are always missing failed every run, wrote no marker and was started again at the next check: 13 runs in one day, each going through the whole library, keeping the Mac awake (`caffeinate -i`) and adding a log and a report. The user chose: the first attempt and up to 3 retries in a period, then wait for the next period.

**What the script does** (all backups, Photos and folder):
- After a run that ends with `Backup finished: …, exit code: <non-zero>`, it rewrites the backup's `failed-attempts` file (beside its success marker) through a private `mktemp` sibling and `mv -f`: the earlier lines from this period (only whole `YYYY-MM-DD HH:MM` lines among the first 20, each not before the period's start), then this run's start. A symlink there is replaced, never followed. A problem writing it goes to launchd's stderr and never changes the run's result.
- Before running, after the success-marker check: without a fresh Run Backup Now request, if more than `FAILED_RETRIES` (3) of those lines fall in the current period, it exits 0 quietly, writing no log, as a success would.
- Run Backup Now always runs and, if it fails, adds a line too.
- Not counted: a stopped run (`Backup stopped`, Phase 10), a run killed before its `Backup finished` line, an unavailable destination or source, a folder removal stop (exit 0) and a success. A success already ends the period's runs; the file is left as it is, and a new period counts afresh, since only lines from the current period count.
- A failure that would have gone away by itself (a network blip while downloading from iCloud) now waits for the next period after its retries; Run Backup Now retries at once.

**What the app shows:** `config` reads `FAILED_RETRIES` from the installed script (`Config.failed_retries`; `None` if the script can't be read) and names the file (`Config.failed_attempts`). `marker.failures` counts this period's attempts exactly as the script does (shared cases in `tests/test_marker.py`, run through both). A failed backup's status adds "The next check tries again." (no attempt this period), "Attempt n of 4 this period; the next check tries again." or "It has failed n times this period, so it won't try again until the next period. Run Backup Now tries once more." No time is given for the next check, since launchd doesn't expose one.

### Explicit Run Backup Now requests (2026-11-14)

This records the single-backup protocol before Phase 8. Multiple backups add the backup ID and anchor the expiry to pass start, as described above.

After settings and before the period check, the script consumes `$STATE_DIR/run-now`. It reads only a regular file without following a symlink, at most 512 bytes, and removes the request whether fresh, expired or malformed. Labelled `kind=run-again` and `requested=<unix seconds>` permit later `job=<id>` targeting without changing this reader; unknown keys are ignored. This explicit run-again decision is separate from a future “check this job now” request.

A request is valid for 900 seconds, allowing a start missed during sleep or a refused start after a rebuild, without a surprise backup hours later. Up to 60 seconds in the future accommodates clock adjustment. Leading zeroes are stripped and timestamps are bounded to twelve digits before Bash arithmetic to avoid octal interpretation and integer overflow. Invalid requests retain normal scheduled behaviour; their warning is deferred until a log is written. Valid requests skip only the period check: the destination check, outer lock and export/success policy stay in force. When the destination is missing a manual request writes an unavailable log even if today's absence was already recorded, so the user sees why nothing ran. It never writes a success marker in that case.



## Backup settings (Phase 5)

The file belongs to the backup, beside the marker; deleting or rebuilding the app does not change it. Setting the backup up writes the defaults below when there's no file (Phase 6), never replacing one. A missing file retains the existing behaviour:

| Key | Accepted values | Default | Effect |
|-----|-----------------|---------|--------|
| `skip_shared_albums` | `yes`, `no` | `yes` | Pass `--not-shared` when yes |
| `missing_is_failure` | `yes`, `no` | `yes` | When no, missing files alone become a warning and allow the success marker |
| `frequency` | `daily`, `weekly` | `daily` | Phase 7: one backup a day, or a week |
| `weekday` | `mon` … `sun` | `sun` | Phase 7: the day a weekly period starts (ignored when daily) |
| `paused_until` | local `YYYY-MM-DD HH:MM`, or `resume` | absent: not paused | Phase 10: skip scheduled turns before this time, or until Resume; requested runs bypass it and preserve it |
| `start_hour` | `0` … `23`, no leading zero (Bash reads `08` as bad octal) | `0` | Phase 7: the hour a period starts |
| `destination` | an absolute path: not `/`, no trailing `/`, no `//`, no `.` or `..` part, no control characters | the script's `DEST` | Phase 7: the export folder. Text after `=` to the end of the line, spaces and `#` included |
| `raw_pairs` | `both`, `raw`, `jpeg` | `both` | Phase 9: RAW+JPEG pairs only. `raw` passes `--skip-raw-jpeg`, `jpeg` passes `--skip-raw`. A RAW-only or JPEG-only photo is always exported |
| `live_videos` | `yes`, `no` | `yes` | Phase 9: `no` passes `--skip-live` |
| `bursts` | `all`, `selected` | `all` | Phase 9: `selected` passes `--skip-bursts` |
| `edited` | `both`, `original`, `edited` | `both` | Phase 9: `original` passes `--skip-edited`, `edited` passes `--skip-original-if-edited` |
| `xmp_sidecar` | `yes`, `no` | `yes` | Phase 9: `--sidecar xmp` and the keyword options below; `no` passes none of them |
| `album_keywords` | `yes`, `no` | `yes` | Phase 9: `--album-keyword` (with a sidecar) |
| `person_keywords` | `yes`, `no` | `yes` | Phase 9: `--person-keyword` (with a sidecar) |
| `cleanup` | `yes`, `no` | `no` | Phase 9: read and logged only, reserved for the clean-up proposals in plan.md's backlog. Never `--cleanup` |
| `album` | a name, 1–255 characters, not only spaces, no control characters; repeatable | none: the whole library | Phase 9: one `--album NAME` each (`Folder/Album` for an album in a folder); a photo in any of them is exported. Repeated names count once |

The script never sources the file. Keys and values must match exactly (no surrounding spaces or shell quoting); empty lines and lines beginning `#` are ignored. CRLF and a final line without LF work. macOS Bash 3.2 truncates each line at its first NUL byte; the app does the same. Last valid assignment wins; unknown keys, malformed lines and bad values are ignored with their line number logged. An unreadable or non-regular file logs a warning and uses defaults. No content becomes shell code or arbitrary command arguments. Python and Bash parsing are tested against the same cases, including command-like text and NUL bytes.

The app reads and saves on `Background`. It opens settings with `O_NONBLOCK` and checks the opened descriptor for a regular file, so a FIFO reports an error without waiting for a writer. Save keeps unknown lines (including comments and original bytes), replaces known assignments, and collapses duplicate known keys. It re-reads before saving, so newly added unknown lines survive. A private temporary sibling is flushed and atomically renamed over the file; failed saves retain the original and clean up the temporary file. Each saved file has mode `0600`; saving through a symlink replaces the link itself with a regular file, leaving its target unchanged. Save doesn't create the state folder; setting the backup up does, when it writes the defaults (Phase 6).

Settings checks the installed script's `SETTINGS_FILE=` declaration before enabling edits or Save, and saves to the path that line names. Without that evidence it explains that the script does not use these options yet, or support could not be verified. Refresh rereads the script so installation or a downgrade is reflected without reopening the app. The Saved confirmation survives unchanged refreshes until an edit, changed document or changed script support.

Dashboard and History use each log's settings line, never today's file, to describe that run. An old log says settings were not recorded. Exit 0 with missing files is **Completed, n missing**. With a recorded `missing_is_failure=no`, a rise from the last finished run with a missing count is a warning naming both counts and that baseline log. History uses its cached rows and skips interrupted/running rows and finished runs without a missing count (including failed runs without a summary). A failed run with a count can still be the baseline. It waits if an unparsed row could be a more recent baseline. No earlier count means no comparison; equal or lower counts produce no warning. This comparison rule was clarified by the user on 2026-11-11 so repeated failures without summaries do not suppress a later rise. History preserves the selected run by log path as rows arrive and shows both counts in the Missing cell and the selected run's settings and warning below the table. Export errors still show Failed.

Filename template, date layout and export database are shown read-only because changing them can cause a full re-export. Since Phase 7 the schedule and the export folder are edited in Settings ([Destination and schedule](#destination-and-schedule-phase-7)); the job's 15-minute interval stays read-only.

**Phase 9's keys** (2026-11-15) default to the behaviour before them, so an existing backup is unchanged until a setting changes. `album=` lines are rewritten together at the end of the file on each save. There's no `folder=` key: osxphotos applies `--album` and then `--folder` (`photoquery.py`), so with both a photo would have to match both, never either.

**A save writes every key the script reads** (`settings.written_keys`) and leaves other lines as they are. Until 2026-12-21 it wrote only the keys an older installed script read; Bilby Backup has no checks for older scripts.

## Log format

A run's log (abridged):

```text
Backup started: Sun Nov  8 17:16:02 AEDT 2026
osxphotos version: 0.78.0
Python version: 3.13.18 (…)
Platform: macOS-27.0.1-arm64-arm-64bit-Mach-O, 27.0.1
Verbose level: 1
Requesting access to use your Photos library. …
Using system Photos library: ~/Pictures/Photos Library.photoslibrary
Warning: export database '…/.osxphotos_export.db' is in a different directory than export destination '…'
Using osxphotos export database: version 11.1 located at …
Processing database …/Photos.sqlite
Processing persons in photos.
… (more "Processing …" lines while osxphotos loads the library)
Exporting IMG_0001.HEIC (44444444-0000-4000-8000-000000000009.heic) (1854/41000)
Exported IMG_0001.HEIC to …/2024/08/17/2024-08-17_12-00-00_IMG_0001.HEIC
Writing XMP sidecar …/2024-08-17_12-00-00_IMG_0001.HEIC.xmp
Exported new file …/2024-08-17_12-00-00_IMG_0001.HEIC
Touched date on file …/2024-08-17_12-00-00_IMG_0001.HEIC
Touched date on file …/2024-08-17_12-00-00_IMG_0001.HEIC.xmp
Exporting IMG_0002.HEIC (FECBC9E8-….heic) (1855/41000)
```

- **`Requested: Run Backup Now at YYYY-MM-DD HH:MM:SS`** records a fresh manual run-again request in local readable time, after `Backup started:` and deferred warnings, before `Settings:`. It is an informational event. Dashboard and History say “Started by Run Backup Now”; older logs retain their previous presentation.
- **`Backup started:`** is `date`'s default format in local time with the zone's abbreviation (`AEDT`), two spaces before a single-digit day. The log's file name gives the same time in a fixed format, so the file name is the run's start for sorting and history.
- **The total, up front:** after loading the library, osxphotos writes `Exporting 41000 photos to <dest>...` once. It also starts with `Exporting`, so the progress pattern requires the `(n/total)` at the end.
- **Progress:** `Exporting <name> (<uuid>.<ext>) (<n>/<total>)`. The name may contain spaces and brackets, so the line is read from its end: the last `(n/total)`, then the `(uuid.ext)` before it. `n` is the asset being checked, not the count finished. **The line is written for every asset, including ones then skipped as already exported,** so it doesn't mean a file is being written.
- **Edited versions:** `Exporting edited version of <name> (<uuid>.<ext>)`, with no counter, follows an asset that has edits. It isn't progress.
- **New and updated files:** `Exported new file <path>` and `Exported updated
  file <path>` identify changes. `Exported <name> to <path>` records a file write
  before its sidecar; a Live Photo or RAW+JPEG pair can write several files in
  one block. Names and paths may contain ` to `, so the classifier compares the
  complete destination suffix instead of splitting at that text.
- **Metadata updates** (verified 2026-11-18): a `Writing XMP sidecar <P>.xmp`
  line counts when no `Exported … to <P>` came earlier in the current photo
  block and no `Error exporting photo` follows it in that block. Every
  `Exporting ` line starts a block, including edited versions. A new block,
  summary, retry or run end closes it; EOF alone leaves it pending. A sidecar
  line is a write attempt: a run whose sidecar writes were all blocked has
  attempts followed by errors and zero metadata updates. Counts accumulate across retry
  passes, excluding failed writes, and come from the app's existing log pass,
  without changing the script or backup files. `Processed:` does not count them.
- **The `Warning: export database … different directory` line is in every run.** It's expected for this setup and isn't a problem. The errors-only filter shows it as a warning, not an error.
- **Summary**, at the end of every finished run: `Processed: 41000 photos, exported: 0, updated: 0, skipped: 52000, updated EXIF data: 0, missing: 34, error: 1, touched date: 0`, then `Elapsed time: 2:00:09` (or `1 day, 6:59:10`). Read as `key: number` pairs, so a field osxphotos adds or drops doesn't break it. **`exported`, `skipped` and `missing` count files, not photos:** a Live Photo's video and an edited version are files of their own.
- **Skipped parts:** `Skipping missing original photo <name> (<uuid>)`, `Skipping missing live photo for <name> (<uuid>)`, `Skipping missing edited live photo for <name> (<uuid>)`. Each is counted in `missing:`.
- **Export errors:** `Error exporting photo (<uuid>: <name>) as <file>: <reason>`. Each is counted in `error:`.
- **Stop (Phase 10):** `Backup stopped: <date>` is an explicit stopped outcome and its end time, including after a `Processed:` summary. It is informational, not an export error. A partial line does not count. There is no `Backup finished` line or new success marker for a stopped run.
- **Script lines:** `Settings: …` (step 5), `Destination not available: <path>` (step 4), `ERROR: …` (step 8) and `Backup finished: <date>, exit code: <n>`. The `Settings:` and `Destination not available` lines are matched as written, not with the Markdown stripping below, because a path may hold backticks or underscores.
- **A retried run** (step 7) has two passes in one log: the first pass's output and `Processed:` summary; `Downloaded evicted sidecar: <path>` or `WARNING: Could not download evicted sidecar (<reason>): <path>` for each, or `WARNING: Not downloading …` for a path it rejected; `Retrying after downloading N evicted sidecars`; then the second pass's whole output (version lines, `Exporting <total> photos`, progress from 1 again) and its summary. The app takes the result's counts from the last summary, as the script does, but adds `exported`, `updated`, `updated EXIF data` and `touched date` across both passes (files the first pass exported are skipped by the second). Errors from the first pass are kept apart and shown as "First pass: n errors; retried after downloading n evicted sidecars", not as the reason a run failed. During the second pass progress stays where the first pass ended and the Dashboard shows a busy bar, so it never goes back to the start. The retry line usually falls between the 64 KiB head and 256 KiB tail of a big log, so `scan()` looks for it from the end of the head's last whole line onwards, and reads up to 256 KiB before it (for the first pass's summary and errors), never re-reading the head's or tail's lines. Fixtures with the retry line at exact offsets either side of both boundaries match the full parser (2026-12-01). Lines end in LF: no real log had a bare CR (checked 2026-12-01). Reading costs 36 ms for a 66 MB log and 44 ms for a 7.7 MB two-pass log.
- osxphotos may colour or mark up output (Markdown-like `**bold**`, ANSI escapes) in other versions. Parsers strip both before matching and keep the original line for display.
- **Size and pace:** about 6 lines per asset during a first export, about 60 assets a minute. A first export of a library of tens of thousands of photos logs tens of MB and takes more than a day. Later `--update` runs still log every asset checked, even when it is skipped, plus the loading and change lines.
- **No colour or Markdown** in osxphotos 0.78.0's output to a file (no ANSI escapes in the first 17,047 lines). The stripping stays, for other versions.
- **Reading cost (measured):** every line of a 3.1 MB log in 0.17 s; its first 64 KiB and last 256 KiB in 15 ms, giving the same progress and outcome. A 60 MB log takes a few seconds to read whole, so only History does that, once per finished log.


## Run outcomes, as the log shows them

| Log ends with | Process | Outcome |
|---------------|---------|---------|
| `Destination not available: …`, then `exit code: 0` | — | Destination not available (Phase 7): not a failure, nothing exported, no marker; not a baseline for the missing-count warning |
| `Backup finished: …, exit code: 0` | — | Completed (Completed, n missing when the summary has missing files) |
| `Backup finished: …, exit code: n` (n ≠ 0), with or without `ERROR: …` | — | Failed (the summary says why if there is one) |
| `Backup stopped: <date>` | ending or ended | Stopped (Phase 10); no new success marker |
| no `Backup finished` or `Backup stopped` | running, log growing | Running |
| no `Backup finished` or `Backup stopped` | running, log not growing for a while | Running, stalled (asleep, waiting for iCloud downloads or Photos) |
| no `Backup finished` or `Backup stopped` | not running | Interrupted |
| (no log written) | — | the check skipped: a success this period, a missing folder already logged today, or launchd hasn't run it |

For updated scripts, only the active record’s exact log can be Running while launchd runs; all other unfinished logs are Interrupted. Old installed single-backup scripts use their newest log until updated.

## Destination and schedule (Phase 7)

Agreed with the user 2026-11-13. The job still checks every 15 minutes; the script decides which checks back up (steps 2 to 4 of [The script](#the-script)), so launchd isn't touched and nothing is registered again.

- **Schedule:** daily, or weekly on a chosen day, from a chosen hour. A check after the start hour backs up once per period. If the Mac is asleep or off at the start hour, the next check catches up; a failed run retries every check until it succeeds or the next period begins.
- **How osxphotos 0.78.0 stores exported paths** (read from `export_db.py` and `photoexporter.py`, 2026-11-13; osxphotos not run, the database not opened): every path is stored relative to the export folder (`ExportDB._relative_filepath`; its comment: "this allows the entire export tree to be moved to a new disk/location whilst preserving the UUID to filename mapping"). Our database is outside the export folder (`--exportdb`) and `--ignore-signature` is passed, so **an export moved to a new folder carries on with `--update`**. `PhotoExporter._should_update_photo_for_missing` exports any file missing from the destination, so **an empty new folder gets a full export**, and nothing is deleted. A moved export carrying on is **(to verify)** the first time the user moves one.
- **Changing the folder in Settings** (`gui/destination_action`, `service.destination_check`): the folder must be a valid path, there, writable and not inside the state or logs folder. Before any export (no export database), any such folder. After one, the user chooses: **I've Moved the Export Here** (the folder must hold year folders, like `2024`) or **Start a Fresh Export Here** (an empty folder, asked twice, default Cancel; the old export stays). The app never moves, copies or deletes exported files. The choice is saved as soon as it's made (since 2026-11-17; before then, at Save).
- **What a folder is on** (`service.volume_kind`, read-only): iCloud Drive by its path; otherwise the volume from `/sbin/mount` (the longest mount point holding it): no `local` in its options, or `smbfs`/`afpfs`/`nfs`/`webdav`, is a network share; else `diskutil info -plist <mount point>`'s `Internal` says internal or external. **Verified only for the internal disk** (`/dev/disk3s1s1 on / (apfs, sealed, local, …)`, `Internal` true) and iCloud Drive. An external drive and a network share are **(to verify)**.
- **External and network folders:** macOS may ask once, during a background run, whether the app may use files on removable or network volumes **(to verify)**. Settings says so when such a folder is chosen. A share that isn't mounted is "Destination not available": macOS doesn't mount it for the backup.

## The first export

A first export checks and writes every photo: for a library of tens of thousands of photos it takes more than a day (about 60 assets a minute) and logs tens of MB. A first export that ends with any missing item or error fails under the default rules, writes no marker, and so starts a full `--update` pass at each next interval: each one skips what's exported, but still checks every photo.

## Missing items and shared albums

Found 2026-11-10:

- **The missing items are the same each run** (`missing original photo`, `missing live photo`, `missing edited live photo`). Retrying doesn't bring them back.
- **Some are photos in shared iCloud albums.** Photos stores a shared-album photo as `.JPG` under a `.HEIC` original name, and its sidecar's album keyword is the shared album. `--not-shared` was added for this, and missing items fell.
- **A missing Live Photo video can hold a run up for minutes:** the log stops at that photo's `Exporting …` line, with osxphotos's main thread waiting in `NSRunLoop` for PhotoKit (a `sample` of the process), then writes `Skipping missing live photo …` and carries on. The Dashboard's "Running, stalled" covers this.

## Missing items: hidden photos

Found 2026-11-13:

- **Most missing items left after `--not-shared` were hidden photos.** The same `Skipping missing …` lines in every run (compared line for line) matched the Hidden album's items, and spot checks in Photos found them all there.
- **None of them were shared-album photos**; Photos stores them in their own format (HEIC as `.heic`), not the `.JPG` it uses for shared-album photos.
- **Why hidden photos go missing:** when an original isn't on this Mac, `--download-missing --use-photokit` asks PhotoKit for it. osxphotos 0.78.0 looks each asset up with `PHAsset.fetchAssetsWithLocalIdentifiers_options_` and a default `PHFetchOptions` (`photokit.py`, around line 1327), never setting `includeHiddenAssets`, which Apple documents as off by default. So PhotoKit returns nothing for a hidden asset. Read from the source, not tested. The library database still lists hidden photos, so each one got a sidecar.
- **After `--not-hidden`:** no errors, and only a few dozen missing items, all of them edited Live Photo videos (or one photo whose Live Photo video won't play in Photos either), taken to be broken in the library itself. A photo whose original opened in Photos was then exported; PhotoKit's `--download-missing` hadn't fetched it.
- **Decision (2026-11-13):** exclude hidden photos with `--not-hidden`, always on. `--cleanup` was ruled out as too dangerous (confirmed by the 2026-11-15 findings in [What's included, reports and clean-up](#whats-included-reports-and-clean-up-phase-9)): it deletes every destination file not in the run's export set, and still runs after "Did not find any photos to export", so a run that finds no photos would empty the backup. Hidden photos already exported are left to the clean-up proposals (Phase 13). The broken items are left to `missing_is_failure=no`, with the app's warning when the count rises.


## iCloud Drive and evicted files

When the destination is in iCloud Drive, most exported files are evicted to save space (`ls -lO` shows `compressed,dataless`).

- **Evicted files aren't exported again:** an `--update` run skips them.
- **Rewriting an evicted sidecar fails with EDEADLK** (found 2026-11-13): osxphotos rewrites a photo's XMP sidecar when the photo's metadata changes after export. If iCloud Drive has evicted the old sidecar, the write fails: `Error exporting photo (<uuid>: <name>) as <file>: [Errno 11] Resource deadlock avoided: '<dest>/…/<name>.xmp'`, counted in `error:`. The photo isn't recorded as done, so every later run tries again and fails again, and the list grows as more photos change.
- **Eviction can be fast:** a sidecar exported in the morning was dataless an hour later, with plenty of disk space free. Most sidecars are evicted.
- **Once the sidecar is local, the next run rewrites it without error.**
- **`brctl download <path>`** on an evicted sidecar doesn't set Keep Downloaded: `fileproviderctl evaluate <path>` then shows `isDownloaded=1, isKeepDownloaded=0`, so macOS may evict it again later. That's wanted: sidecars aren't kept local for good. On macOS 27.0.1 it **returns at once** (exit 0, file still dataless) and the file arrives a few seconds later. `download` is missing from its usage text but still works.
- **Neither brctl nor a read worked inside the job while lockf was its first program:** brctl failed with `NSCocoaErrorDomain Code=257`, and reads with `Operation not permitted`. See [Whose permissions the job has](#whose-permissions-the-job-has), which also has the fix.
- The script's retry (step 7 of [The script](#the-script)) downloads only the sidecars named in that run's errors, never all of them, and retries once. Since the fix it's only a fallback. A sidecar evicted again between the download and the retry fails the run as before.


## Whose permissions the job has

Found 2026-11-13 in the system log (`log show`, `com.apple.TCC` and the kernel's Sandbox lines):

- macOS checks each file access against a **responsible process**. Every program the job starts inherits the job's first program. With `/usr/bin/lockf` first in `ProgramArguments`, `bash`, `cat` and `brctl` all counted as lockf.
- A read of an evicted sidecar was checked against Full Disk Access (`kTCCServiceSystemPolicyAllFiles`, responsible `/usr/bin/lockf`) and denied: "Platform binary prompting is 'Deny'", so macOS never asks. The kernel logged `System Policy: cat(…) deny(1) file-read-data <path>`.
- **Python was the exception** while the job started lockf: Homebrew's python3.13 was its own responsible process, so osxphotos was checked as python3.13, which held the Photos permission.
- The app held the iCloud Drive permission, but it wasn't in the job's chain, so the job couldn't use it.

**The fix (merged 2026-11-14):** the job starts the app's own launcher, which runs `lockf … osxphotos-backup.sh` beneath it, so the job's file access counts as the app's. What that took:

- **A new label.** Registering again under the same label kept the old background-item record, whose program was `/usr/bin/lockf`, so the launcher's start was killed (`AMFI: Launch Constraint Violation`, `last exit reason = OS_REASON_CODESIGNING`). See [The job's label](#the-jobs-label).
- **Usage descriptions.** Through the app, osxphotos's Photos request counts as the app's, and macOS killed it (`SIGABRT`, namespace `TCC`: "The app's Info.plist must contain an NSPhotoLibraryUsageDescription key"). The app's `Info.plist` carries `NSPhotoLibraryUsageDescription`, and for the destination choices `NSRemovableVolumesUsageDescription` and `NSNetworkVolumesUsageDescription` (`install_app.USAGE`). macOS then asked once for Photos (TCC: `kTCCServicePhotos`, responsible `local.photos-backup`) and once for files managed by iCloud Drive.
- **Downloading evicted files.** With permission granted, reads of evicted sidecars still failed, now with `Resource deadlock avoided`. `man setiopolicy_np`: `IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES` sets whether a process's reads of a dataless (evicted) file make it download; "New processes inherit the policy of their parent process", and the system default is off. Programs started from the login session (Finder, Terminal) inherit it on; a launchd job gets the default, off, so a read fails at once with `EDEADLK`. The launcher's `--backup` turns it on for its own process before starting lockf, so lockf, the script and osxphotos inherit it (agreed with the user 2026-11-13: the whole job, not only the retry). Verified 2026-11-14: osxphotos rewrote every sidecar that had failed (a few seconds each while iCloud downloaded the old copy; the photo files themselves stayed evicted), `error: 0`, exit 0, and the sidecar retry wasn't needed.
- **Registering again after a rebuild** isn't enough on its own: see [The rebuild problem](#the-rebuild-problem).


## The rebuild problem

Found and decided with the user 2026-11-14: live with it, with the app detecting refused starts and offering Fix only when macOS is ready; Developer ID signing stays the option if it becomes a nuisance.

**What macOS checks.** The job's background-item record carries a launch constraint (a "lightweight code requirement", `LWCR` in `launchctl print`), and launchd won't start a program that doesn't satisfy it. Read with `launchctl print` (read-only), 2026-11-14:

| Job | Signed with | Its constraint |
|-----|-------------|----------------|
| `local.photos-backup.job` | the local certificate, no Team ID | `"cdhash" => { "$in" => [ … ] }`: only this exact build |
| A Developer ID app's login-item helper | Developer ID | `signing-identifier` (its bundle id), `team-identifier`, `validation-category` 6 |

So with a Team ID the record names the developer and the program's identifier, and any later build from that team matches; without one it names the build. Apple's [Defining launch environment and library constraints](https://developer.apple.com/documentation/security/defining-launch-environment-and-library-constraints): Team IDs are only in code signed by Apple-issued identities (development, TestFlight, App Store, Developer ID); category 6 is Developer ID, 3 a development identity, 10 "doesn't match any other category". The kernel logged our launcher as `vc: 10`. Not verified: what record a development identity (category 3, a free Apple Account through Xcode) would get.

**What changes the cdhash.** Signing again with nothing changed gives the same cdhash; changing a file in `Resources/` gives a new one (tried on a throwaway ad hoc signed bundle). The test `test_a_rebuild_reports_whether_the_signature_changed` builds the real app with script-only, Info.plist and launcher changes: **script-only edits keep the cdhash**, since the script lives in Application Support (approved 2026-11-14); launcher, `Info.plist` and icon changes still change it. Python code also stays outside the bundle. Permissions follow the launcher as responsible process, not the script's location ([above](#whose-permissions-the-job-has)).

**What happens after such a rebuild:** the next start is refused (`Launch constraint set on <old record> (null)`, AMFI `Constraint not matched`, a "quit unexpectedly" report). After two consecutive refused starts without re-registration between them, macOS invalidates the stale background-item record and creates one for the installed build. launchd keeps the old record's id (`BTM uuid`) until the job is registered again, which then finds the new record.

**Two in a row, with no registration between them: observed three times, not documented by Apple.** From the system log (2026-11-14):

- Registering again right after a rebuild found the stale record; registering before the refusals doesn't repair it.
- In one case launchd made the second attempt itself, off the 15-minute grid; why is unknown.
- **Registering again between the refusals resets macOS's count:** refused → Fix → refused → Fix … repeated with the same stale UUID each time. With no Fix between two refusals, the second showed `last exit code = 78: EX_CONFIG` without a codesigning exit reason, BTM logged `invalidateLaunchItem` and made a new record, and Fix then worked.

So don't register between the two refusals; elapsed time alone is not the signal to repair.

**`sfltool dumpbtm` needs an administrator's password** (authd asks for `system.privilege.admin` each run; from the app it showed a password dialog, which the window's refresh repeated). So the app never runs it; it decides from launchd alone. After one refused start, macOS still hadn't made a new record 100 s later, which fits the record being remade at the next start attempt.

**What the app does** (`service.setup_state`, `service.fix_job`):

- launchd's `last exit reason = OS_REASON_CODESIGNING` means a start was refused. The real output (`tests/fixtures/launchctl/refused.txt`) also has `job state = spawn failed` and no `last exit code`; `runs` counts the refused start.
- **The second refusal looks different:** `last exit code = 78: EX_CONFIG`, `job state = spawn failed`, no exit reason. launchd's `properties` line says `needs LWCR update` from the first refusal on (`needs_update.txt`, `refused.txt`), and not on a healthy job (`through_app.txt`).
- The first refusal (`agent.refused_codesigning`, text `REFUSED`) is the **refused** setup state. Both Dashboard and Settings say **press Run Backup Now once more and click nothing else**; Fix is absent. It appears when macOS is ready, after refresh. Uninstall remains available, but the instructions say to leave it alone.
- Only `needs LWCR update` **without** the codesigning exit reason is the **needs fix** setup state (text `READY`), offering **Fix Backup Job…** on both tabs. These are observed launchd signals; Fix still checks the result for itself.
- Fix asks, then, only while idle and holding the lock, unregisters and registers the job and reads launchd's `BTM uuid`: a different one means launchd took macOS's new record ("Fixed"). A final preflight rejects the first-refusal state even if invoked from a stale button. If the UUID is unchanged, it explains that registering too early resets macOS's count and tells the user to let two starts be refused in a row, clicking nothing else, and wait for Fix to appear. It never tells the user to repeat the early registration loop.
- `install-app` reads the installed and new builds' cdhash (`codesign -dv`, read-only) and says after the swap whether the job's next start will be refused. It registers the job again only when the job's plist changes.

Verified end to end 2026-11-14 (version 0.2.0, changing `Info.plist`): two refusals, a new record, Fix Backup Job… (launchd's `BTM uuid` changed, `needs LWCR update` gone), and the next start passed.

**Updating a released app (Phase 14 step 8, 2026-12-22).** Tried in a second, standard user account on this Mac, not signed into iCloud (so iCloud Drive wasn't tested), backing up its own few photos to a local folder. Releases 0.2.2 and 0.2.3 were built by GitHub's release workflow (ad hoc signed) and downloaded in Safari from the draft releases.

- **Every download is quarantined:** each new version needed Privacy & Security › Open Anyway again.
- **The job:** after installing 0.2.3 over 0.2.2, one Run Backup Now was refused, then Fix Backup Job… appeared and worked; the next run finished (`runs = 1`, `last exit code = 0`, `job state = exited`). Only one start was clicked, so the second refusal was most likely launchd's own interval start (as seen once on 2026-11-14), not verified.
- **Photos access is lost on each update** (0.2.3 → 0.2.4, 2026-12-22): Run Backup Now after the update brought macOS's Photos request again. The scheduled run would have asked with nobody there. Decided (user, 2026-12-22): rather than a release certificate, the app asks up front once an update is finished (`setup.ask_for_access`: `--photos request`, then a look inside the export folder).
- **0.2.4: the reconnect is automatic** and worked without a click: the note appeared and went away by itself.
- **0.2.5: asking up front works** (0.2.4 → 0.2.5, 2026-12-22): after the automatic reconnect, macOS's Photos request appeared; once allowed, Run Backup Now ran without asking again. So the access granted to the window covers the scheduled backup, and releases stay ad hoc signed, with no certificate.

**Developer ID, if chosen later:** enrol (US$99 a year), make a Developer ID Application certificate, sign with it instead of the local one. Expected, from the constraints above: one last refused start and Fix (the signer changes), macOS asking again for Photos and iCloud Drive (the app's designated requirement changes), and no refused starts after rebuilds from then on. Not verified: what happens to new builds if the membership lapses.



## What's included, reports and clean-up (Phase 9)

Found 2026-11-15, with osxphotos 0.78.0, in Terminal.app (VS Code has no Photos access; each command held the backup lock so it couldn't overlap a run).

- **Reports:** one run's `--report` CSV lists every file, skipped ones too: about 15 MB for ~40,000 photos, about 1 MB compressed. Hence compressing and keeping 30.
- **An unknown album** (`--album "No Such Album 7Q"`): osxphotos reads the whole library first (a minute or two), then prints `Did not find any photos to export`, with no `Processed:` line. The script's album guard fails that run.
- **Listing albums** from the app (`osxphotos albums --json`, `pbm.albums`) didn't ask for Photos access; it takes a while, so the picker shows a spinner.
- **A dry run can't preview this backup.** With `--download-missing --use-photokit`, `--dry-run` never fetches originals, so every photo errors (`No such file or directory` in a temporary `osxphotos_export_*` folder) and its counts mean nothing.
- **What `--cleanup` deletes** (read in osxphotos 0.78.0's `cli/export.py` and `photoexporter.py`, 2026-11-30; not tested on a real backup): every file in the export folder that isn't on that run's keep list. The list holds the files exported, skipped or touched in that run and their sidecars, the paths recorded as missing or with errors, the export database, the report and `.osxphotos_keep`.
  - **A run that finds no photos would delete every photo in the backup.** Clean-up still runs after `Did not find any photos to export`, with nothing on the list but the database, report and keep file. A renamed album or a filter that matches nothing would do it.
  - **A failed iCloud download loses that photo's existing copy.** Missing and errored photos are meant to be kept ("better to have old version than none"), but a failed PhotoKit download records its error against the temporary `osxphotos_export_*` path, not the destination, so the photo's files already in the backup aren't on the list.
  - **A real `--update` run with iCloud unreachable wouldn't empty the backup.** A photo already exported and unchanged is skipped before any download (`_needs_download_for_update`) and kept. Only photos that needed downloading that run would lose their copies. `--dry-run` skips that check, which is why the dry run above, every photo failing, would have deleted the whole backup.
  - Whether losing Photos access gives zero photos (and so the first case) or stops with an error isn't known.

  So the backup never passes `--cleanup`.
- **`--cleanup-command` without `--cleanup` only lists** (a throwaway export of a small album with its own database): with `--skip-edited` added, `--cleanup-command "echo {filepath|shell_quote} >> list"` listed the edited photos and their sidecars (a path with spaces quoted correctly) and deleted nothing. That's the basis for clean-up proposals (Phase 13).
- **The clean-up list's command** (2026-11-30, osxphotos 0.78.0's own Python and template code, no library or backup involved): `run_cleanup_command` renders the template with `PhotoTemplate` (`RenderOptions(export_dir, filepath)`) and runs it with `shell=True` from the file's folder, once per file; `--cleanup-command` takes one template per use (`nargs=1`, checked by `TemplateString`), and a failing command logs `Error running command "…"` and, with `--cleanup-command-error continue`, carries on. Rendered and run the same way on 12 throwaway files named with spaces, `'`, `"`, `$HOME`, backticks, `$(id)`, `{title}`, `%s`, `%%`, a backslash, `;`/`&`/`|`, a tab, a newline and decomposed accents:
  - `printf '%s\0' {filepath|shell_quote} >> "$PBM_CLEANUP_LIST"` wrote all 12 paths back exactly, NUL-separated, with nothing injected. The list's path comes from the environment (inherited by osxphotos's shell), so no path passes through the template parser, which treats `{` specially; it worked with a list path containing `{odd}` and `'`.
  - `%` isn't special in a cleanup template: `%%` stays `%%`, so `printf '%%s\0'` wrote the literal `%s` instead of the paths.
  - `echo …` and `printf '%s\n' …` split the newline filename into two entries, so a newline-separated list can't be trusted.
  - Not tested: a real export's run of it (needs Photos access).
- **A metadata change rewrites sidecars only.** In the same export, an unchanged second run wrote nothing; dropping `--album-keyword` rewrote all 40 sidecars (every photo there is in an album) and re-exported no photos. In the full library it would rewrite the sidecars of photos in at least one album.

## Clean-up proposals (Phase 13)

The **Clean up removed photos** switch is off by default for each Photos
backup. When enabled, it gives osxphotos the
[tested clean-up command](#whats-included-reports-and-clean-up-phase-9) and
`--cleanup-command-error continue`. The command appends paths separated by
NUL to `backup-<time>.cleanup.partial` beside that backup's log. The script
empties it before each export pass, including the sidecar retry. Folder
backups produce no list.

A finished run publishes the partial as `backup-<time>.cleanup` only if the
exit code is zero, the final pass has a positive `Processed:` photo count and
`error: 0`, and the log contains no `Error running command` line. The log
records the list's count or why it was discarded. List I/O failures leave the
backup outcome as recorded. A stopped or interrupted run can leave a partial
for the next run to tidy. Each backup prunes its own published lists with
their logs. If a log is removed separately, later runs avoid reusing the
stamp of its leftover list.

The Dashboard takes the newest finished log for the selected Photos backup.
A newer failed or stopped run supersedes the earlier result. The reader
keeps NUL-terminated absolute, normalized paths to visible regular files
inside the currently configured export, checking containment after resolving
directory symlinks. It skips missing files, symlinks, duplicates and malformed
entries. Sizes come from file metadata. The review shows photos, videos,
sidecars, other files and the total size. It warns when listed photos and
videos exceed 1% of the photo count in that run.

osxphotos prints its `Processed:` summary before `Running cleanup command on
<export>` and, with `--verbose`, one `Running command: …` line per listed
file (read in 0.78's `cli/export.py`, 2026-11-30). With more than about 1,300
listed files the summary falls outside the readers' last 256 KB. So, since
2026-12-01 (approved), every Photos run that printed a summary ends with the
script's own copies, just before `Backup finished:`: `First pass summary:
Processed: …` (only after a sidecar retry) and `Final summary: Processed: …`,
the last pass's summary, or no line if that pass printed none. The proposal's
count comes only from `Final summary:`; a log without it offers no proposal.
`scan()` and the full parser take the same totals from these lines, so the
Dashboard and History agree however long either pass's clean-up output was.
An earlier version searched backwards from the last clean-up line instead.
A review found that an export folder named with `warning` or `error` changes
osxphotos's command lines (it prefixes an emoji), and that several byte
boundaries could leave the Dashboard on the wrong pass's count.

After confirmation, the app takes the backup lock, checks that the job is
idle and re-reads the proposal. An unchanged list can be moved using same-volume
renames into the sibling `<export folder> Removed/YYYY-MM-DD HH-MM/`. Each
rename is `renamex_np` with `RENAME_EXCL`: checking and renaming are one step,
so a file that appears at the destination stops the move instead of being
replaced. Tried on disk images (2026-12-01): APFS, HFS+ and FAT support it;
exFAT refuses an existing destination but answers `ENOTSUP` for a free one,
so on exFAT the move checks and then renames, inside the dated folder it has
just made. A date
folder collision adds seconds. A second collision aborts. Files keep their
paths relative to the export. `moved.txt` identifies the source list and run,
then records each moved relative path as one JSON string per line so names
with line breaks stay unambiguous. A failure stops subsequent moves and
reports what was moved; a file moved but not recorded (say, a full disk) is
counted as moved and named in the error. If writing its line fails, closing
the file may still write it, so the error says the line couldn't be
confirmed, not that it's missing. Before creating anything, the move
refuses an export folder whose parent is on another volume (the top of a
drive or share), so no Removed folder is made elsewhere. If `moved.txt`
can't be created, nothing moves and the empty dated folder is removed again
(approved 2026-12-01), only if it and `<export folder> Removed` are still the
folders the move made and checked (same device and inode); `<export folder> Removed` itself stays. Empty source folders are removed up to the export
root. The sibling archives are kept until the user deletes them in Finder.

Script and move behaviour have been checked with temporary folders and stubs.
**To verify:** a real export from Terminal.app against a throwaway album and its own
database, checking that a hidden item or excluded edit is listed, and that a moved file
for an included photo is restored by a later `--update`; and the extra walk time on a
large export.

## Stop and Pause (Phase 10)

The Dashboard controls the selected backup. Stop appears only for the backup identified
as running by launchd and the active record. Stop and Pause while running ask once, with
Cancel as default. The question names the backup and any other backups that may be waiting
(requested, or enabled and due); the active protocol does not expose the pass's frozen
membership or exact remaining order, so these are explicitly candidates. Stop ends the
whole pass. Remaining backups wait for the next background check or Run Backup Now, and
requests not yet handled stay on disk with their original expiry. Such a backup still shows
**Waiting**; while nothing runs, Run Backup Now is enabled for it and writes a fresh request
and starts the job (before 2026-12-22 the button stayed disabled, so it was stuck). The
question says: "Backups waiting behind it don't start until the next background check, or
until you press Run Backup Now."

`controls.stop` alone sends SIGTERM. Its read-only preflight requires launchd loaded/running with a PID, a valid live
active record for this backup, and bounded `ps -ww -p PID -o lstart= -o command=` output.
The command must be exactly `/bin/bash <installed script>` (optionally `--` before the
script), and the process must have started no later than the record (one second of
clock precision allowed). A valid export can take days; freshness means the record belongs
to this live script, rather than an arbitrary age cutoff. The record is read again after
ps, and the entire preflight repeats after confirmation; a different record refuses the
signal. No job signal, `launchctl kill`, `kickstart -k`, process-name kill or launcher
change is involved. Permission/identity failures explain that nothing was stopped.

The script keeps its existing $$ in the active record. Each turn runs asynchronously,
so the parent can forward TERM immediately; long exports, sidecar reads, drive checks
and report compression run under background/wait handling. Dedicated process groups
let the turn terminate a command and its descendants, including osxphotos under real
caffeinate, without relying on lockf to relay a signal. It sends TERM, waits up to three
seconds, then uses KILL only for survivors and reaps its child. The turn writes
`Backup stopped: <date>`, removes active and temporary outputs, and exits 143; the parent
ends the pass. INT/HUP forward their own interruption signal and clean up children,
without writing the stopped line, so their incomplete logs remain Interrupted.
lockf exits and releases the lock. Existing export arguments and databases
are unchanged. A tiny final completion section removes active and ignores TERM before
writing the finish line/marker, so a success marker cannot be followed by a stopped line.
No marker or exported file is removed to implement Stop. An interrupted per-run report
may remain as an uncompressed CSV; Stop preserves it and skips completion-time retention.
Since 2026-11-30 that backup's next run compresses it ([step 5](#the-script)).

Pause offers **1 hour**, **Until tomorrow**, **1 week**, and **Until I resume**.
Tomorrow is the next local calendar day at this backup's `start_hour`. The file stores
an absolute local minute, or `resume`; missing means not paused. The script parses and
round-trips dates, rejects impossible dates and unknown values with the usual warning,
and checks Pause before the period check. Calendar validation uses UTC solely to avoid
rejecting a local daylight-saving gap: the stored value and gate remain local wall time,
and a skipped clock minute ends at the first check after the clock jumps. It never writes settings. Nonempty pause
values are recorded just before destination in `Settings: …, paused_until=…, destination=…`;
older/default logs without the key remain valid. Each backup's gate is independent.

Pause while running requests Stop first, then atomically saves through `settings.save`.
Idle Pause and Resume save at once without a confirmation. Resume removes the key and
lets the ordinary schedule/marker rules decide at the next check; it does not start a run.
Expired pauses are shown as over immediately and dropped by the next supported Save.
Each Settings save (one per change since 2026-11-17) takes the current pause/name/on-off
state from disk, so a form change cannot undo a Dashboard action. The controller and its worker survive
appearance changes, and explicit writes finish before quitting. Older installed scripts
show an install-update note and cannot offer these actions until the user installs.

**Run Backup Now while paused:** an ordinary one-off request bypasses Pause and the period
check; the pause stays. It can queue behind another backup. Off takes display precedence
over Paused; a running requested turn still shows its live evidence, with Resume available
for its underlying pause. Stopped is distinct from Interrupted in status, History and Last
run, and never supplies current progress. Logs lacking either end line remain Interrupted
when no longer running. A stopped run is not a missing-count baseline.

**Previous successes remain evidence.** Stopping a first/due export writes no marker, so
its next scheduled check carries on with `--update`. If a manually repeated export already
had this period's successful marker, Stop retains it: scheduled checks may still skip;
Run Backup Now can carry on the repeat. Off and Pause also keep their ordinary gates.

### What an interrupted export leaves (source review, 2026-11-15)

Read only the osxphotos **0.78.0** Python source. No Photos library or export database
was opened, and no osxphotos command was executed.

- `photoexporter.py:_get_dest_path` (around lines 645–690) first matches the photo's UUID
  in the export database. An existing filename with no matching database record gets an
  available name such as `(1)`; it is neither adopted nor overwritten.
- `_export_photo` (around 1390–1550) copies the file before `create_or_get_file_record` and
  its record updates. `ExportRecord.__exit__` in `export_db.py` commits the record, unless
  explicitly in batch mode. The ordinary CLI photo loop does not enable batch mode;
  history entries have a separate buffer. This supports resuming completed file records,
  while allowing a copy-to-record gap where even a complete file can be unrecorded.
- The CLI defaults `ramdb=False`; only a requested RAM database or a database on a network
  volume forces memory mode (`cli/export.py:force_use_of_ramdb`). This backup's databases
  remain in local state, regardless of the export destination. Normal record commits are
  per file, not a whole-run transaction. Actual durability at TERM still needs the manual
  check; source inspection cannot establish the last durable record after interruption.
- `FileUtilMacOS.copy` in `fileutil.py` uses `NSFileManager.copyItemAtPath…` directly at the
  destination. We assume a partial file can remain. The next update can export a complete
  copy under a new name, retaining the orphan. Existing `--ignore-signature` also means
  update is not an integrity scan of files already recorded in the database. No automatic
  orphan deletion, export database repair or export-option change was added.

The throwaway-album Terminal procedure is [below](#manual-interruption-check-in-terminal).
File-copy interruption and the last durable database record need Photos access in
Terminal, so they haven't been checked.

### Manual interruption check in Terminal

These commands use a new temporary export folder and its own database, never any backup destination/database or job. Set the album to a small album of your own. Start the export and watch until photos are being copied. Press Control-C to leave `tail` (the export is a separate background job), then run the second block promptly while the export is still alive. If the small export finishes first, repeat with another fresh temporary trial. Do not use an empty/missing album or `--dry-run` for this check.

```zsh
PHASE10_TRIAL=$(mktemp -d /private/tmp/photos-backup-phase10.XXXXXX)
PHASE10_ALBUM='Backup Test'
mkdir "$PHASE10_TRIAL/export"
PHASE10_ARGS=(export "$PHASE10_TRIAL/export" --exportdb "$PHASE10_TRIAL/export.db" --album "$PHASE10_ALBUM" --filename '{created.strftime,%Y-%m-%d_%H-%M-%S}_{original_name}' --update --ignore-signature --download-missing --use-photokit --not-hidden --not-shared --export-by-date --sidecar xmp --album-keyword --person-keyword --keyword-template '{favorite?Favourite,}' --touch-file --verbose)
osxphotos "${PHASE10_ARGS[@]}" > "$PHASE10_TRIAL/first.log" 2>&1 &
PHASE10_PID=$!
printf 'Trial folder: %s\nExport PID: %s\n' "$PHASE10_TRIAL" "$PHASE10_PID"
tail -f "$PHASE10_TRIAL/first.log"
```

Only signal the PID if its command still identifies this trial. This signals the throwaway osxphotos process directly, to inspect copy/database behaviour; the app's script-level Stop and child cleanup are covered separately by stub tests. Never substitute the real job/script PID.

```zsh
PHASE10_COMMAND=$(/bin/ps -ww -p "$PHASE10_PID" -o command=)
if [[ "$PHASE10_COMMAND" == *osxphotos* && "$PHASE10_COMMAND" == *"$PHASE10_TRIAL/export"* ]]; then
    kill -TERM "$PHASE10_PID"
    wait "$PHASE10_PID"
else
    printf 'Trial export is already finished or its PID no longer matches. No signal sent.\n'
fi
find "$PHASE10_TRIAL/export" -type f -exec stat -f '%z %N' {} + | sort > "$PHASE10_TRIAL/before.txt"
cat "$PHASE10_TRIAL/before.txt"
osxphotos "${PHASE10_ARGS[@]}" > "$PHASE10_TRIAL/second.log" 2>&1
find "$PHASE10_TRIAL/export" -type f -exec stat -f '%z %N' {} + | sort > "$PHASE10_TRIAL/after.txt"
diff -u "$PHASE10_TRIAL/before.txt" "$PHASE10_TRIAL/after.txt"
grep -E 'Exported|Skipped|Processed:|Error|error:' "$PHASE10_TRIAL/second.log"
```

Run the identical update once more to check that the resumed export is stable. Retain the trial for inspection; no deletion command is supplied.

```zsh
osxphotos "${PHASE10_ARGS[@]}" > "$PHASE10_TRIAL/third.log" 2>&1
grep -E 'Exported|Skipped|Processed:|Error|error:' "$PHASE10_TRIAL/third.log"
printf 'Trial retained at %s\n' "$PHASE10_TRIAL"
```

Look for: already completed files skipped, remaining photos exported, any incomplete/zero-byte file left by TERM, whether the resumed copy uses `(1)` beside an unrecorded file, and whether the third run exports nothing further. Open suspect image/video files in Finder/Quick Look if needed, never the export database. Compare first/second/third logs and file lists to estimate what was durable at Stop; source review predicts per-file record commits but cannot prove the exact last durable record or whether NSFileManager leaves a partial copy on this Mac.

## Folder backups (Phase 11)

A second kind of backup: a folder and everything in it, instead of the Photos
library (merged 2026-11-16). It copies with Homebrew GNU rsync
(`/opt/homebrew/bin/rsync`); [the findings](#why-homebrew-rsync-findings-2026-11-15)
record why macOS's own copier was rejected. See [Implemented behavior](#implemented-folder-backup-behavior-2026-11-15).

**Decisions made with the user (2026-11-15 and 2026-11-16), with their reasons:**

- **Mirror, with old versions kept by default.** `<destination>/<source folder name>/` holds
  only what's in the source. Replaced and deleted files move into
  `<destination>/Removed/<YYYY-MM-DD HH-MM>/` (the run's start), keeping their
  paths relative to the source. This is how folder backup apps (Carbon Copy Cloner,
  ChronoSync) work. Rejected: keeping everything (it grows, and renames
  duplicates); an exact mirror without old versions (it would copy a mistaken
  deletion or ransomware into the backup); Time Machine-style snapshots (hard
  links don't work on iCloud Drive, many USB drives or some network shares). The
  name and time format are meant for the Later clean-up proposals too.
- **Removed folders are kept forever.** The app never deletes anything in them. It
  shows their total size, and the user deletes old ones in Finder.
- **A fixed skip list, not a setting:** `.DS_Store`, `.Spotlight-V100`,
  `.fseventsd`, `.Trashes`, `.TemporaryItems`, `.DocumentRevisions-V100`.
  Everything else is copied, hidden files included.
- **Removal stop (an exact mirror only, since 2026-12-22):** with **Keep deleted
  and replaced files** off, more than the chosen share of the mirror's files deleted
  from the source (`removal_stop`, 5–95% in steps of 5, default 10), or an empty
  source with a nonempty mirror, stops the run with nothing changed. With
  `removal_stop=never` it never stops, not even for an empty source. With the
  switch on it never stops: deleted files go into Removed, so nothing is lost and
  asking only interrupted (user, 2026-12-22, after one deleted file in a small test
  backup stopped a run). It's
  a warning, not a failure, and writes no marker. Edits never count, and a first
  copy never trips it. Run Backup Now can allow removals for one run. The stop is
  logged at most once a day (2026-11-16): checking every 15 minutes added about 96
  warning rows a day to History.
- **Sources:** the Mac's own disk, USB or external drives, and iCloud Drive.
  Network shares are refused, because a disconnected share can look empty and make
  a mirror remove files. A source and destination in the same place are allowed,
  with a warning: the same external drive, both in iCloud Drive, or both on the
  Mac's disk outside iCloud Drive. One failure then loses both copies. Only added
  backups can be folders; main stays a Photos backup.
- **Copier:** the built-in `/usr/bin/rsync` (openrsync) failed the archive and
  deletion checks below. The user approved Homebrew rsync as its replacement.
- **Drives:** Mac filesystems (APFS, including encrypted). FAT32 fails on its
  AppleDouble files, a known limitation ([findings](#why-homebrew-rsync-findings-2026-11-15)).
  Finder-tag preservation was waived. Other metadata, including comments, is kept.
- **Add Backup asks what to back up, with no default** (2026-11-16; see
  [Implemented behavior](#implemented-folder-backup-behavior-2026-11-15)).

**Per-folder retention (Phase 12, agreed 2026-11-29).** The user chose an exact
mirror when **Keep deleted and replaced files** is off. One switch covers both
types of changes because rsync's `--backup` applies to replaced and deleted
files together. The switch appears only in a folder backup's Settings and
saves immediately. New and duplicated backups start with retention on.
Turning it off requires confirmation with Cancel as the default. A mistaken
deletion or ransomware in the source can then propagate to the mirror, and
existing archives stay available in Removed. The removal stop and its one-run
override apply only in this mode; its share is a menu under the switch (5% to 95%, or Never), shown
only while the switch is off (2026-12-22).

### Why Homebrew rsync (findings, 2026-11-15)

Tested on throwaway folders only (a scratch folder, a test folder on a USB drive and
one in iCloud Drive), never on a real backup. The probes and their exact commands,
output and return codes are kept as fixtures in `tests/fixtures/rsync/` (paths and
PIDs sanitized; `check_*.txt` are the probe scripts).

**macOS's own `/usr/bin/rsync` (openrsync, protocol 29) can't do this job:**
- With `--extended-attributes`, a dry run failed (exit 23) on synthetic `._`
  AppleDouble entries and reported no deletions (`layout-*.json`).
- Without metadata, previews and real runs succeeded but never deleted or archived
  files gone from the source, with any `--delete` mode (`hidden-*.json`,
  `deletion-modes.json`). The cause, from Apple's published
  [option parser](https://github.com/apple-oss-distributions/rsync/blob/main/openrsync/main.c):
  with a backup directory the backup suffix is empty, and openrsync adds a protect
  rule for every name ending in that suffix, which protects every name
  (`deletion-isolation.json`, `deletion-filters.json`).
- `--delete-excluded` brings the deletions back but also deletes excluded names such
  as a destination `.DS_Store`, and real archive runs then failed (exit 23,
  `fchownat: Operation not permitted`, `backup_to_dir: … File exists`), also outside
  the sandbox and with `--no-owner --no-group` (`archive-*.json`,
  `delete-excluded-modes.json`). Errors are never suppressed, so it was rejected.

**GNU rsync 3.5.2 (Homebrew) passes.** With `-a --acls --xattrs --whole-file --backup
--delete --backup-dir=<sibling Removed folder>` (GNU's metadata flags; never Apple's
`--extended-attributes` or GNU's `-E`):
- **Archive:** first copy, preview, update and no-change runs all exit 0. Hidden files
  (`.state.json`, `.hidden/`), spaces, `|` and an escaped newline in names work. Every
  replaced and deleted file moves into Removed with its contents and inode, keeping its
  relative path (`gnu-archive-*.json`). The preview lists deletions as `*deleting` lines,
  and the stats separate regular files (`Number of deleted files: 8 (reg: 6, dir: 2)`):
  count files, not directories, and don't split a name on every `|`.
- **iCloud Drive:** unchanged evicted (dataless) files aren't downloaded by a no-change
  run or an update of another file (`gnu-icloud-*.json`, `apfs-icloud-*.json`).
  **Finder tags can be lost** on a file updated in iCloud Drive (rsync warned `Missing
  abbreviated xattr value, com.apple.metadata:_kMDItemUserTags` and exited 0); Finder
  comments survive. Tags are best effort by the user's decision; `--xattrs` stays for
  the rest. Filtering out the tag attribute broke archiving (exit 23), so it wasn't
  adopted (`apfs-usb-runs.json`).
- **USB drives:** APFS (including encrypted) passes all four runs, with no AppleDouble
  files (`apfs-usb-baseline-*.json`). **FAT32 doesn't:** macOS makes physical `._`
  companions there, and reading their extended attributes fails (`llistxattr …
  Operation not permitted`, exit 23, `IO error encountered -- skipping file deletion`;
  `gnu-usb-*.json`). That's a known limitation; `._*` isn't excluded. HFS+ wasn't
  tested.
- **Stop:** SIGTERM mid-file (first copy and replacement) leaves no temporary file;
  a first copy leaves no final file, a replacement keeps the complete old file, and the
  next run completes it (`interruption-runs.json`, `gnu-stop.json`).
- **Changing files:** a file appended to during its copy gave exit 0 with the old
  contents; the next run copied the new version (`gnu-changing.json`). rsync isn't a
  snapshot, so a success doesn't mean every file matches its final state.
- **Cost:** on local APFS, 5 GiB in 16,384 files took 24.5 s to copy, about 1 s for a
  no-change run or a counting dry run (`gnu-stop-timing-runs.json`); not a guarantee
  for a USB drive or iCloud.
- **Progress:** `--progress --outbuf=L --out-format=PBM_FILE|%i|%l|%n%L` prints an
  itemized name, then carriage-return updates with bytes, percent and a final `xfr#`
  count (`gnu-progress-run.json`).

**Permissions:** a test run of the installed app's launcher (its window mode, with all
`PBM_*` paths pointed at scratch) read Desktop, Documents and a USB folder
(`permission-*.json`). Whether a fresh prompt names the app wasn't seen.

### Implemented folder backup behavior (2026-11-15)

Only added backups may have `kind=folder`; main remains Photos. Missing `kind`
means Photos. `source=` and `source_uuid=` are parsed as data. The external
source UUID is recorded when saved and checked against the device holding the
resolved source before each run. The copier is `/opt/homebrew/bin/rsync` (GNU 3.5.2
tested). The folder-only `keep_removed=yes|no` key defaults to yes when it's
missing or unrecognized.

The selected destination contains `<source basename>/`. With retention on,
rsync archives deleted and replaced files under sibling `Removed/YYYY-MM-DD HH-MM/`.
An existing archive for that minute stops a retaining run with a warning and
preserves the previous success marker. Exact mirror mode skips the archive
collision check and creates no Removed folders. Both modes refuse symlinks
for the mirror and Removed paths, and reserve the source basename `Removed`
case-insensitively. Dashboard and History continue to show the metadata-only
size of existing archives in either mode.

Both preview and copy use `-a --acls --xattrs --whole-file --delete`,
`--itemize-changes --stats --outbuf=L`, and `--out-format=PBM_FILE|%i|%l|%n%L`
under `caffeinate -i`. Retention on adds `--backup` and an absolute
`--backup-dir` to both. In exact mirror mode rsync permanently deletes files
removed from the source and overwrites edited files in the mirror. The preview
adds `--dry-run` and the real copy adds `--progress`. There is no checksum
comparison, inplace write,
source removal or destination-content read to compare files. Hidden files such
as `.state.json` and hidden directories are included. The fixed excludes at
every depth are `.DS_Store`, `.Spotlight-V100`, `.fseventsd`, `.Trashes`,
`.TemporaryItems`, `.DocumentRevisions-V100`. Finder tags are best effort by the
user's decision; xattrs remain enabled for other metadata, including comments.

Before the preview, the script validates source/destination existence, identity,
resolved overlap with every configured destination (including removed backups;
a Photos export strictly inside the source is allowed since 2026-12-02),
and state/log protection. Network and unidentified source volumes are refused.
**Add Backup** opens with "What do you want to back up?" and two choices,
*Photos library* and *A folder*, as side-by-side tiles (`ChoiceTile`: icon, title,
one-line explanation, a dot; the chosen one outlined in the accent). Below them,
*Details* holds Name, Back up from, Back up to and Schedule as grouped rows, as in
Settings, with the schedule on one row ("Weekly on Sunday from 00:00"). Nothing is
picked at first, and every row below stays disabled until a choice is made: an
earlier dropdown defaulted to Photos library, which made it easy to create a Photos
backup whose export folder was the folder meant as a source. Both kinds show the same
two rows, *Back up from* (for Photos: "Apple Photos library on this Mac") and *Back up
to*. For a folder, *Back up to* says "Choose the folder to back up first" until the
source is chosen. Changing the kind clears the chosen destination, because the rules
differ. Duplicate Backup keeps the original's kind with the choice shown but disabled.
With an installed script that doesn't support folders, only Photos library is offered,
already picked.

The chooser performs these checks on a worker and warns about a shared failure
risk on the same external drive, the internal disk, or the same iCloud account.
For a first iCloud copy, available Mac disk space must cover source metadata size.
Counts use metadata only and have a deadline. Root symlinks are resolved;
directory symlinks within the source are copied as links, never traversed.

An otherwise identical dry run counts deleted files, excluding directories and
replacements. In an exact mirror (`keep_removed=no`), more than `removal_stop`
percent of existing mirror files (default 10), or an empty source with a nonempty
mirror, logs `Folder brake: removals=N mirror=M limit=P`, finishes as Warning,
and copies nothing without updating the marker. A fresh valid request containing
`allow_removals=yes` overrides this for one run. The app writes it only after
**Allow Removals and Run Once**, with Cancel as default; **Run Backup** simply
previews again. The confirmation warns about permanent deletion in exact
mirror mode and checks the setting again before writing the request. The
field expires with the normal 900-second request and is reset
between backups. The script reads `keep_removed` only when that run's turn
starts, and a request queued behind another backup stays valid for the whole
pass, so the override is bound to the mode it was confirmed for (Phase 12
review, 2026-11-29, approved by the user). The request also carries
`keep_removed=yes|no`, the retention setting the confirmation described; the
script honours `allow_removals` only when it equals the `keep_removed` it reads
for that run. Otherwise, including when the field is missing, it logs
`Allowed removals ignored: confirmed with keep_removed=X, now keep_removed=Y`
(a log note) and the stop applies as normal, so the Dashboard asks again. An
older script ignores the extra request line. In front of that, Settings refuses
to turn retention off while any `allow_removals=yes` request for the backup
exists (turning it on is allowed), so the user gets an explanation instead of a
second stop. That check has no lower time bound; a stale request is removed at
the backup's next turn, so it blocks for at most one pass. The stop
counts deletions only: in exact mirror mode, files rewritten in place are
overwritten without tripping it, and the turn-off confirmation says so. A missing/wrong-drive source logs **Source not available** at
most daily (manual requests always log), reusing the existing per-backup
`destination-unavailable` day record rather than adding another state write.
The removal stop is also logged at most once a day (agreed with the user
2026-11-16): it writes `YYYY-MM-DD brake` to the same record, and later scheduled
checks that day exit quietly before writing a log or previewing. Without this,
every 15-minute check repeated the preview and added a warning row to History
(about 96 a day). Run Backup Now always previews again. If the user restores the
files, the next copy runs at tomorrow's first check, or at once with Run Backup
Now. The plain `YYYY-MM-DD` of a missing folder and `YYYY-MM-DD brake` never
match each other, so neither silences the other.

The active record is published before inventory/preview. Existing child cleanup
stops rsync as well as osxphotos. Missing stats or a nonzero rsync exit fails and
never writes the marker. A successful copy logs authoritative
`Folder summary: copied=N updated=N removed=N skipped=N error=N`. Since the
Phase 12 review, `removed` counts the copy's own `*deleting` file lines rather
than reusing the preview's count, because the source can change between them.
Each run's
`Settings:` line records `keep_removed`. In retaining runs, the old-files count
is updated plus removed. In exact mirror runs, it shows only deleted files
and the updated count represents overwrites. History and Last run use recorded
settings, including the default of yes for older logs that omit the key. The
reader handles CR byte updates and completed `xfr#`
counts, treats preview stats as proposed work, and retains stopped/unfinished
outcomes. Copied files do not imply an iCloud upload. Changing files during a run
is not a consistent snapshot: a subsequent run may be needed, as the experiment
above demonstrates.

All implementation tests use isolated paths and stand-ins, with a separate
real-GNU integration test in pytest's temporary directory.
