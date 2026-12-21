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
| Folder backups (Phases 11, 12) | rsync mirrors with dated `Removed` folders (or an exact mirror), a 10% removal stop, drive identity and overlap checks |
| Tidying (Phase 13 and after) | Old logs and reports tidied by each run; clean-up proposals moved, on approval, into `<export folder> Removed/` |
| Appearance | Light and dark, seven accent colours ([decisions](docs/gui-restyle.md)) |

## Outstanding

- **Retry without its own summary (found 2026-12-01, not changed):** after a sidecar retry, the script judges the run by the last `Processed:` line in the whole log (`grep | tail -n 1`). If the retry pass printed none, that's the first pass's summary. The clean-up check and `Final summary:` already reset at the retry line. Changing the result check changes how runs pass or fail, so it needs the user's decision.
- **UI stalls (found 2026-11-17):** the app's log had three 1.2–1.8 s UI stalls (one with the folder picker open; two while `settings.read` and `logs.find_runs` ran on a background thread, the UI thread idle in `app.py`).
- **Rebuild detection:** two consecutive refusals with no re-registration between them were observed three times, not documented by Apple ([evidence](docs/backup-system.md#the-rebuild-problem)). Still untested: a development identity's (free Apple Account) launch constraint. An untested idea: register under a new job label per rebuild so BTM makes a fresh record.
- **Export databases aren't backed up:** each backup's export database exists only on its Mac (`~/.local/share/osxphotos/.osxphotos_export.db`, and `backups/<id>/` for added backups). If the Mac is lost, each backup starts a full export again, and what that does to existing destination files hasn't been checked. Decide where safe copies go and how often, taken only while idle by copying the files (never opening them).
- **Watch the export databases' size:** in osxphotos 0.78.0's source (`export_db.py`, `photoexporter.py`), `history` gets a row for every file on every run, skipped files included, and nothing deletes from it; `exportdb` has no option to prune it, and `--vacuum` only reclaims freed pages. So each database grows with every run that reaches osxphotos (estimated a few MB per run, not measured). Upstream: [issue #999](https://github.com/RhetTbull/osxphotos/issues/999), [discussion #2045](https://github.com/RhetTbull/osxphotos/discussions/2045). To decide: show each database's size in the app (a file stat only); whether to ask upstream for a history-pruning option. Pruning it ourselves would mean writing to the export database, against the ground rules.
- **Test order:** run with `test_install_app.py` before `test_gui.py`, the first window test aborts (`Fatal Python error: Aborted` in `MainWindow.__init__`): building the app's icon (`install_app.draw_iconset`) makes a `QGuiApplication`, and no `QWidget` can be made after it in that process. The full suite runs them alphabetically, so it passes; fix by making the icon with a `QApplication` when there's none (or in a subprocess).
- **On a new Mac** ([new-mac.md](docs/new-mac.md#still-to-verify)): whether registering asks for approval in Login Items.
- **To verify** in [backup-system.md](docs/backup-system.md) (each marked there): `kickstart` on a running job (output, exit status); lockf's exit status when the lock is held, seen in a real run (75 per `man lockf`); a suspended export across sleep. The synthetic `idle*.txt` fixtures could be replaced by a recorded one. The app reads each defensively: a field that isn't there shows as unknown.
- **Hidden photos already in an export:** check that the first clean-up proposal lists them when the backup uses `--not-hidden`. Record the result in [backup-system.md](docs/backup-system.md#clean-up-proposals-phase-13).
- **Destination checks not yet seen:** whether macOS asks about Removable Volumes or Network Volumes for a background run to an external drive or a share; whether moving an export lets `--update` carry on without exporting everything again ([Phase 7](docs/backup-system.md#destination-and-schedule-phase-7)).

## Phases

Each phase is built on its own branch and merged on sign-off (see [CLAUDE.md](CLAUDE.md#ways-of-working)).

### Phase 14: Bilby Backup, a downloadable app (DMG)

**Why (user, 2026-12-21):** so anyone can download the app from GitHub as a DMG, drag it to Applications, allow it once and use it. They shouldn't need Homebrew, this checkout or Apple's developer tools. Releases come from a tag pushed to GitHub, with nothing built by hand.

**Decided (user, 2026-12-21):**
- **No Developer ID or notarization.** Users allow the app once (below), as RapidRAW does.
- **The app is renamed Bilby Backup** ("Bilby" in the Dock and menus). The name was checked on 2026-12-21: there's no Mac app or backup tool called Bilby; there's a small game, Bilby Blue, and a physics library that holds `bilby` on PyPI, so the Python package stays `pbm` and is never published as `bilby`. There was no trademark search.
- **A new public repo, `lemerv/bilby-backup`, set up from scratch** in a new folder, `~/VSCode/bilby-backup`, with no development history (below). This folder and its private repo stay exactly as they are. Once the new repo works, the old GitHub repo is archived: read-only and private, not deleted.
- **Apple silicon only:** one arm64 DMG, macOS 13 or later (`MACOS_MIN`, for SMAppService).
- **osxphotos is bundled** (proposed 2026-12-21; the user wasn't sure, so this is the default unless changed). Mac apps normally carry everything they need. A pinned osxphotos means every user runs the version that was tested, with nothing to install and no Homebrew upgrade that breaks the backup. The cost: about 145 MB before compression, and a new osxphotos needs a new release.
- **This Mac moves to the released Bilby Backup** once a release works, as a one-off migration, only with the user's go while the job is idle. `pbm install-app` stays for development builds.

#### Dependencies

What the app and the backup use today, and where each comes from in the DMG:

| Needed for | Today | In the DMG |
|---|---|---|
| Python 3.13 | Homebrew's framework, loaded by the launcher | A relocatable Python from [python-build-standalone](https://github.com/astral-sh/python-build-standalone) (pinned release and SHA-256) in `Contents/Resources/python/` |
| PySide6 6.12.0 | `.venv` (1.2 GB with Addons and WebEngine) | Only `PySide6-Essentials` (QtCore, QtGui, QtWidgets and QtSvg are all the app imports), installed into the bundled Python |
| osxphotos 0.78.0 | Homebrew (`/opt/homebrew/bin/osxphotos`), used by the script and by `pbm.albums` | Installed into the bundled Python from a hash-pinned lock file (`requirements-app.txt`, `pip --require-hashes`), run through a small wrapper `Contents/Resources/bin/osxphotos` (`exec …/python3 -I -m osxphotos "$@"`) |
| rsync 3.x, for folder backups | Homebrew (`/opt/homebrew/bin/rsync`; macOS's own is openrsync) | Built from the pinned rsync source tarball (SHA-256) during the release, without openssl, xxhash, zstd or lz4, so it links only to system libraries; ACL and xattr support on. In `Contents/Resources/bin/rsync`, with its GPL licence and a link to the exact source |
| The launcher | Compiled by `install-app` with the Command Line Tools | Compiled during the build (GitHub's runner has Xcode), so users need no developer tools |
| lockf, bash, caffeinate, launchctl, mount, security | macOS | macOS (unchanged) |

Pinned versions live in one place, `packaging/versions.toml` (Python build, rsync, osxphotos, PySide6), read by the build. Upgrading osxphotos means changing the pin, running the tests and the parsers against the real logs, then making a release.

Licences shipped in `Contents/Resources/licences/`: Python (PSF), PySide6 and Qt (LGPLv3: shipped as separate, replaceable libraries, with a link to their source), osxphotos (MIT), rsync (GPLv3). The app's own licence is set when the repo goes public (MIT proposed).

#### The bundle

- **One build, two uses.** A new `pbm.build_app` builds the self-contained bundle into a folder: the launcher, the bundled Python with pbm, PySide6-Essentials and osxphotos, rsync, the script, the job's plist and the licences, signed from the inside out (every `.so` and `.dylib`, then the bundle). The release workflow runs it, and so does `pbm install-app`, which then installs that bundle. So a development build is exactly what ships, and Homebrew Python, the `.venv` link and `__PYVENV_LAUNCHER__` all go away.
- **The launcher loads Python from inside the bundle** (`Contents/Resources/python/lib/libpython3.13.dylib`, with `PYTHONHOME` set to it and `-I`), in its own process as now. Its iCloud evicted-files policy and signal handling stay as they are.
- **The job's plist no longer holds the user's paths.** Today `config.job_plist` writes the lock, the script and launchd's log paths into it for this Mac's home folder, which a prebuilt DMG can't know. The plist becomes the same for everyone: `BundleProgram`, `ProgramArguments = ["Bilby Backup", "--backup"]`, `StartInterval`, and no `StandardOutPath` or `StandardErrorPath`. With `--backup` and no other arguments, the launcher builds the command itself from the user's home folder: `lockf -k -t 0 <state>/backup.lock /bin/bash "<Application Support>/Bilby Backup/osxphotos-backup.sh"`. It appends its own stdout and stderr to `~/Library/Logs/osxphotos-backup/launchd.std{out,err}.log`, the same files as now. It accepts no other command, which is tighter than today's "lockf only". `PlistFacts` and the Settings tab take these paths from `config` rather than from the plist.
- **Bundled tools come first.** Before starting lockf, the launcher puts `Contents/Resources/bin` at the front of `PATH`. The script then finds the bundled osxphotos through its existing `command -v osxphotos`. **Script change (needs the user's approval):** `FOLDER_RSYNC` becomes `command -v rsync` filtered to the bundle's or Homebrew's (never `/usr/bin/rsync`), keeping `/opt/homebrew/bin/rsync` as the fallback. The "Install Homebrew rsync" error is reworded. `config.osxphotos` (used by `pbm.albums`) becomes the bundle's wrapper.
- **The app finds itself.** It reads its own bundle path at runtime (`NSBundle.mainBundle` through the launcher, or `sys.executable`), rather than `config.APP_FOLDER` (`~/Applications`). The DMG installs to `/Applications`, and so does `install-app`.
- **The new name and identifier:** `Bilby Backup.app`, bundle `io.github.lemerv.bilby-backup`, job `io.github.lemerv.bilby-backup.job`. `local.photos-backup` was for a local build only, and the label change makes macOS create fresh background-item records ([The job's label](docs/backup-system.md#the-jobs-label)). The app's own files follow the name: the script and preferences go in `~/Library/Application Support/Bilby Backup/`, and the app's log in `~/Library/Logs/bilby-backup/`. The backup's own state keeps its paths: settings, marker, lock, logs (`~/Library/Logs/osxphotos-backup/`), export database and exports. Only the bundle, the job's label and the app's own files change.
- **This Mac's migration** (step 9, on the user's go while the job is idle): unregister `local.photos-backup.job` (`service.retire_earlier`, extended), install the script and copy the preferences into `Bilby Backup/`, register the new job, check that a run starts (Run Backup Now, with its own go), then remove `~/Applications/Photos Backup.app` and the old `Application Support/Photos Backup/`. The old app log folder is left in place.
- **Size:** measured in the spike; aiming for under 250 MB as a compressed DMG (ULFO). Qt frameworks the app doesn't load (QtQml, QtQuick, QtNetwork if unused) are left out.

#### Signing

- The local certificate's private key never leaves this Mac and is never put in CI. Releases are signed **ad hoc** by default.
- **Spike:** in a second user account on this Mac, install release N, allow it, grant Photos and iCloud Drive, set up the job, then install N+1. Record whether the permissions survive the update and what the job does. Then try the same with a self-signed release certificate stored in GitHub Secrets (`RELEASE_CERT_P12`, `RELEASE_CERT_PASSWORD`, imported into a temporary keychain on the runner). Use the certificate only if it keeps the permissions across updates where ad hoc doesn't. Record the results in [backup-system.md](docs/backup-system.md#the-rebuild-problem).
- Either way there's no Team ID, so the first start after an update is refused and the existing **needs fix** flow handles it ([The rebuild problem](docs/backup-system.md#the-rebuild-problem)). After an update, the app says this before the next start rather than after.

#### Installing and first launch

- **The DMG** holds `Bilby Backup.app`, an `Applications` link and `Read Me First.txt`. Read Me First says plainly that the app isn't notarized by Apple and why, then gives the steps:
  1. Drag Bilby Backup to Applications.
  2. Open it. macOS will say it can't check it. Either go to System Settings › Privacy & Security, click **Open Anyway** and confirm, or paste this into Terminal and open it again:
     ```
     xattr -dr com.apple.quarantine "/Applications/Bilby Backup.app"
     ```
  The same text goes in the README and in every release's notes, as RapidRAW does ([its release notes](https://github.com/CyberTimon/RapidRAW/releases/latest)); Greycard did the same before it was Developer ID signed ([its Mac page](https://github.com/jessolmstead/greycard/blob/master/docs/testing-on-a-mac.md)).
- **If it's opened from the DMG or Downloads,** the app says to move it to Applications first and quits. A quarantined app is run from a random read-only location, and the job must name a fixed bundle.
- **First launch** (no installed script): a setup screen, in the window and not a series of dialogs, explains what will happen and asks before doing it. It installs the script into Application Support (the same private sibling and atomic rename, under the lock, as `install_app` now), creates the default settings (`settings.create_defaults`, unchanged), then offers **Set Up Scheduled Backups** (`SMAppService`, which may send the user to Login Items to approve). Photos and iCloud Drive requests appear when the first backup needs them. The setup screen says to expect them. These writes move from `install_app` into a new `pbm.setup`. `test_guards.py` records the move, which the user approves.
- **No built-in export folder** (user, 2026-12-21). Today the script's `DEST` and `config`'s default are one Mac's own folder (`iCloud Drive › # Pictures › iCloud Photos Export`), left over from when the script was a personal backup; a new user's first backup would go there. Instead, first launch asks where to back up (iCloud Drive, a drive or a folder, with the folder checks Settings uses), and nothing runs until one is chosen. `settings.create_defaults` writes the chosen `destination=`. **Script change (needs the user's approval, with the rsync change):** with no `destination=` the script logs that no export folder is set and stops, as for a missing folder, rather than falling back to `DEST`. An existing main backup whose settings have no `destination=` (one set up before Phase 7) gets that line written once, during the migration, so it keeps its folder.
- **After an update** (the bundled script differs from the installed one): the Dashboard says the backup script has changed in this version and offers **Update Backup Script**, which installs it the same way and only while the job is idle. Until the user clicks it, the old script keeps running. That click is the user's approval for their own Mac.
- **Uninstall** stays as now (Stop Scheduled Backups…). Read Me First says that deleting the app leaves the backups and settings in place.

#### GitHub workflows

Both pin their actions by commit SHA and run on `macos-15` (Apple silicon; free for public repos).

- **`.github/workflows/ci.yml`**, on every push and pull request: Python 3.13, `pip install -r requirements-lock.txt -e .`, then `ruff check src tests`, `mypy`, and `pytest` with `QT_QPA_PLATFORM=offscreen`. Tests already isolate HOME in a temporary folder. Any test that needs this Mac's real launchd, Photos or logs is marked and skipped in CI, and the spike lists them. On `main`, it also builds the bundle (no DMG, no publish) and runs its self-test, so packaging problems show up before a release. Permissions: `contents: read`.
- **`.github/workflows/release.yml`**, on pushing a tag `v*.*.*` (and `workflow_dispatch` for a dry run that uploads the DMG as a workflow artifact only):
  1. Checks the tag matches `version` in `pyproject.toml`, and that `release-notes/<version>.md` exists.
  2. Runs the same checks as CI.
  3. Builds the bundle (`pbm.build_app`, downloads cached and verified by SHA-256), signs it, and runs the self-test: `"Bilby Backup.app/Contents/MacOS/Bilby Backup" --self-test` imports PySide6 offscreen, runs the bundled `osxphotos --version` and `rsync --version`, checks the bundled script matches the repo's, and `codesign --verify --deep --strict`.
  4. Makes `Bilby-Backup-<version>-arm64.dmg` with `hdiutil` (the app, the Applications link and Read Me First), and its `.sha256`.
  5. Creates a **draft** GitHub release `v<version>` with the notes file plus the standard install text (`packaging/release-notes-footer.md`), and attaches the DMG and checksum. Permissions: `contents: write`, for this job only.
- **Releasing** ([docs/releasing.md](docs/releasing.md), new): bump `version` in `pyproject.toml`, write `release-notes/<version>.md`, commit to main, then
  ```
  git tag v0.3.0 && git push origin v0.3.0
  ```
  When the workflow finishes, check the draft and download the DMG to try it, then click **Publish release**. Nothing is published without that click. The first public release is 0.3.0.

#### The new repo

Set up before any Phase 14 code, so the phase is built there. Nothing here changes this folder or its repo.

1. **A clean copy.** Create `~/VSCode/bilby-backup` and copy this folder's working tree into it, leaving out `.git`, `.venv`, caches, `handoff-phase-13.md`, `spikes/` and `reference/`. `reference/` holds real logs, photo names and screenshots of this Mac. `test_logs.py` already skips its real-log tests without it, and `tests/fixtures/rsync/gnu-stop-timing-runs.json` gets checked for anything it took from there.
2. **Tidy what becomes public.** From the first commit, everything in the new repo is public, plan.md and CLAUDE.md included. In the copy, replace this Mac's specifics (the home folder, drive and folder names, photo names and IDs) with neutral examples (`~`, "an external drive", `IMG_0001.HEIC`). Shorten plan.md's Done table and Outstanding to what's still useful. Add `LICENSE` (MIT) and a README for users: what it does, install, the Gatekeeper step, building from source. The user reads the result before the first commit.
3. **A fresh history.** `git init` there, with the author `lemerv` and GitHub's noreply email (no personal address), and one first commit: "Bilby Backup: first public commit".
4. **On the user's go:** create `lemerv/bilby-backup` as a public repo (`gh repo create`) and push. The full test suite and CI must pass there.
5. **Keep the old history.** Write a `git bundle` of this repo next to this folder, as a single-file copy. Then, on the user's go, archive `lemerv/photos-backup-monitor` on GitHub (archived, still private, not deleted).
6. **Claude's memory and settings** for the new folder start empty. Copy the two memory notes (plain explanations, short answers) and the project's `.claude/` settings, if any, into the new project.

#### Build order on the branch

In `~/VSCode/bilby-backup`, after The new repo above.

1. **Spike (scratchpad):** python-build-standalone with PySide6-Essentials and osxphotos in a throwaway bundle; the launcher loading it; `osxphotos albums --json` and the app's window running from it; rsync built without the optional libraries passing `test_folder_backup`; the path-free plist registered from a throwaway job; the DMG size. Results go to docs/ before the real code.
2. `packaging/versions.toml`, `requirements-app.txt`, and `pbm.build_app`, with `install-app` built on it.
3. The launcher: bundled Python, fixed `--backup` command, its own log files, `PATH`, `--self-test`, finding its own bundle.
4. **The script's changes** (shown to the user for approval first): rsync from the bundle, and no built-in export folder.
5. The rename to Bilby Backup: the app's name, bundle ID, label and its own files' paths (`config`), the window title, icons' names and the docs.
6. `pbm.setup`: first launch (asking where to back up), Update Backup Script, the move-to-Applications check, and the migration from `local.photos-backup` in `~/Applications`.
7. The workflows, Read Me First, `docs/releasing.md` and the README's install section; a `workflow_dispatch` dry run.
8. The signing spike in a second user account; then the first draft release, tried in that account.
9. On the user's go, while the job is idle: this Mac migrates to the released Bilby Backup in `/Applications` (above).

**Docs to update:** [new-mac.md](docs/new-mac.md) (install from the DMG; the signing certificate is only for development builds), [architecture.md › App bundle](docs/architecture.md#app-bundle), [backup-system.md](docs/backup-system.md) (the job's label, plist and program, where osxphotos and rsync come from), CLAUDE.md (where the script and job come from, the new guarded writes), and a new `docs/releasing.md`.

**Status:** design written 2026-12-21, waiting for the user's confirmation. Still to confirm: osxphotos bundled (the default above), MIT for the app, and approval of the script changes in step 4 (rsync, and no built-in export folder). Creating the public repo, its first push and archiving the old repo each wait for the user's go.

### Later

- Not in the first version, by the spec: Reset, Force Re-export (Stop is Phase 10; Remove deletes records since 2026-12-15).
- An app icon picker: choose the app's icon from a few options in Settings (the seven designs are in `src/pbm/app_icons/`). A new icon in the bundle (or Finder's custom-icon file inside it) changes the app's code signature, so the job's next start is refused and needs Fix Backup Job… afterwards ([The rebuild problem](docs/backup-system.md#the-rebuild-problem)). Safe now: the Dock icon while the app is open, with Finder and Login Items at the next `install-app`. Deferred by the user 2026-11-14.
