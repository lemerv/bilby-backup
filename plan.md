# Plan

What's still to do. Durable knowledge lives in [docs/](docs/):

| Doc | Covers |
|-----|--------|
| [backup-system.md](docs/backup-system.md) | The backup being monitored: paths, the LaunchAgent, the script, the log format, run outcomes |
| [architecture.md](docs/architecture.md) | Code layout, rules for new code, reading logs, GUI, testing |
| [new-mac.md](docs/new-mac.md) | Setting up the backup and the app again on a new Mac |

**Keeping it tidy:** while a phase is being built, its section here holds the design and a Status block (tests, checks against real logs, manual checks). When it merges, move what's worth keeping into docs/, put any open loose ends under Outstanding, and reduce the phase to one row in Done.

## Done

Phases 0–13 were built before this repo existed; their behaviour and decisions are in [docs/](docs/).

| Area | What it added |
|------|---------------|
| Status and logs (Phases 1–3) | Readers for the script's logs, the marker and `launchctl print`; the Dashboard, Logs (follow, search, Show filters) and History, refreshed every second on `Background` |
| Controls (Phases 4, 10) | Run Backup Now (`kickstart` without `-k`, expiring requests, queued behind another run), Stop and Pause, Cancel-default confirmations |
| One app (Phase 6, the job through the app) | The script in Application Support and the job registered with `SMAppService`, run by the app's own launcher so Photos and iCloud Drive access count as the app's; rebuild detection and **Fix Backup Job…** ([the rebuild problem](docs/backup-system.md#the-rebuild-problem)) |
| Settings (Phases 5, 7, 9) | Per-backup settings parsed (never sourced) by the script: schedule, destination, what's included, metadata, saved on change; failed-run retries (a first attempt and 3 retries a period) |
| Multiple backups (Phase 8) | Separate destinations, schedules, databases, markers, logs and history under one job; the sidebar with Finder's icons; Remove deletes a backup's own records |
| Folder backups (Phases 11, 12) | rsync mirrors with dated `Removed` folders (or an exact mirror), a removal stop for exact mirrors (its share a setting, 2026-12-22), drive identity and overlap checks |
| Tidying (Phase 13 and after) | Old logs and reports tidied by each run; clean-up proposals moved, on approval, into `<export folder> Removed/` |
| A downloadable app (Phase 14, 2026-12-22) | Bilby Backup as a new, self-contained app: its own Python, osxphotos and rsync, built into an ad hoc signed DMG by `pbm build-app`/`pbm build-dmg` and GitHub's release workflow; `/Applications` only; first launch opens the New Backup screen; updates finish by themselves and ask for access ([decisions](docs/architecture.md#the-downloadable-app-phase-14)) |
| Appearance | Light and dark, seven accent colours ([decisions](docs/gui-restyle.md)) |

## Outstanding

- **The first release, 0.3.0 (from Phase 14, 2026-12-22):** push `main` to `lemerv/bilby-backup` (the user's go, 2026-12-21: once Phase 14 is merged) and see CI pass there; some tests may need marking for GitHub's runners. Run the Release workflow by hand as a dry run, then set the version to 0.3.0 (`pyproject.toml`, `core.VERSION`; now 0.2.10) and tag ([releasing.md](docs/releasing.md)). The repo is private; making it public waits for the user, and so does archiving the old repo. The test releases' drafts and notes files were deleted 2026-12-22; their tags `v0.2.1`–`v0.2.6` are still on GitHub and here.
- **Try the fresh first launch (0.2.10, 2026-12-22):** tried only as an update over an earlier build. In the Bilby Test account: Stop Scheduled Backups…, quit, remove `~/Library/Application Support/Bilby Backup` and `~/Library/Logs/Bilby Backup`, then open Bilby. The New Backup screen opens by itself, with What to expect; Cancel shows No backups yet (Run Backup Now and the Open buttons greyed out); opening again shows No backups yet without the screen; Add Backup… makes a backup switched on, then Set Up Scheduled Backups or Not Now; + makes one switched off, without What to expect; removing every backup brings No backups yet back.
- **Moving this Mac to Bilby Backup (Phase 14 step 9),** on the user's go while the job is idle, from the released app: designed when it comes (Bilby is a separate app and has no code for the old one). Known so far: this Mac runs `local.photos-backup.job` from `~/Applications/Photos Backup.app` with `~/Library/Application Support/Photos Backup/`; before Bilby's script runs here, main's settings need `destination=` for the iCloud Drive folder it uses now (on 2026-12-21 the only active backup without one); main stays as it is (user, 2026-12-22).
- **Docs:** [new-mac.md](docs/new-mac.md) still describes setting up from the checkout; it should say to install from the DMG, with the signing certificate only for development builds.
- `hdiutil attach`/`detach` (used only by `test_build_dmg.py`) print a deprecation warning on this Mac's macOS, pointing to `diskutil image attach`/`eject`. `hdiutil create` (the DMG itself) doesn't. Revisit if a runner's macOS drops them.
- **Retry without its own summary (found 2026-12-01, not changed):** after a sidecar retry, the script judges the run by the last `Processed:` line in the whole log (`grep | tail -n 1`). If the retry pass printed none, that's the first pass's summary. The clean-up check and `Final summary:` already reset at the retry line. Changing the result check changes how runs pass or fail, so it needs the user's decision.
- **UI stalls (found 2026-11-17):** the app's log had three 1.2–1.8 s UI stalls (one with the folder picker open; two while `settings.read` and `logs.find_runs` ran on a background thread, the UI thread idle in `app.py`).
- **Rebuild detection:** two consecutive refusals with no re-registration between them were observed three times, not documented by Apple ([evidence](docs/backup-system.md#the-rebuild-problem)). Still untested: a development identity's (free Apple Account) launch constraint. An untested idea: register under a new job label per rebuild so BTM makes a fresh record.
- **Export databases aren't backed up:** each backup's export database exists only on its Mac (`~/"Library/Application Support/Bilby Backup/export.db"`, and `backups/<id>/` for added backups). If the Mac is lost, each backup starts a full export again, and what that does to existing destination files hasn't been checked. Decide where safe copies go and how often, taken only while idle by copying the files (never opening them).
- **Watch the export databases' size:** in osxphotos 0.78.0's source (`export_db.py`, `photoexporter.py`), `history` gets a row for every file on every run, skipped files included, and nothing deletes from it; `exportdb` has no option to prune it, and `--vacuum` only reclaims freed pages. So each database grows with every run that reaches osxphotos (estimated a few MB per run, not measured). Upstream: [issue #999](https://github.com/RhetTbull/osxphotos/issues/999), [discussion #2045](https://github.com/RhetTbull/osxphotos/discussions/2045). To decide: show each database's size in the app (a file stat only); whether to ask upstream for a history-pruning option. Pruning it ourselves would mean writing to the export database, against the ground rules.
- **Test order:** run with `test_install_app.py` before `test_gui.py`, the first window test aborts (`Fatal Python error: Aborted` in `MainWindow.__init__`): building the app's icon (`install_app.draw_iconset`) makes a `QGuiApplication`, and no `QWidget` can be made after it in that process. The full suite runs them alphabetically, so it passes; fix by making the icon with a `QApplication` when there's none (or in a subprocess).
- **On a new Mac** ([new-mac.md](docs/new-mac.md#still-to-verify)): whether registering asks for approval in Login Items.
- **To verify** in [backup-system.md](docs/backup-system.md) (each marked there): `kickstart` on a running job (output, exit status); lockf's exit status when the lock is held, seen in a real run (75 per `man lockf`); a suspended export across sleep. The synthetic `idle*.txt` fixtures could be replaced by a recorded one. The app reads each defensively: a field that isn't there shows as unknown.
- **Hidden photos already in an export:** check that the first clean-up proposal lists them when the backup uses `--not-hidden`. Record the result in [backup-system.md](docs/backup-system.md#clean-up-proposals-phase-13).
- **Destination checks not yet seen:** whether macOS asks about Removable Volumes or Network Volumes for a background run to an external drive or a share; whether moving an export lets `--update` carry on without exporting everything again ([Phase 7](docs/backup-system.md#destination-and-schedule-phase-7)).

## Phases

Each phase is built on its own branch and merged on sign-off (see [CLAUDE.md](CLAUDE.md#ways-of-working)).

### Later

- Not in the first version, by the spec: Reset, Force Re-export (Stop is Phase 10; Remove deletes records since 2026-12-15).
- An app icon picker: choose the app's icon from a few options in Settings (the seven designs are in `src/pbm/app_icons/`). A new icon in the bundle (or Finder's custom-icon file inside it) changes the app's code signature, so the job's next start is refused and needs Fix Backup Job… afterwards ([The rebuild problem](docs/backup-system.md#the-rebuild-problem)). Safe now: the Dock icon while the app is open, with Finder and Login Items at the next `install-app`. Deferred by the user 2026-11-14.
