# Bilby Backup

A Mac app that backs up your Apple Photos library, and folders too, on a schedule, and shows you what each backup is doing.

- **Photos backups** export your library with [osxphotos](https://github.com/RhetTbull/osxphotos) into a folder of your choice: iCloud Drive, an external drive or a folder on your Mac. Each run adds what's new or changed. Files are named by date, with an XMP sidecar holding titles, keywords, people and places.
- **Folder backups** copy a folder to another place and keep the files you replaced or deleted in dated `Removed` folders (or make an exact copy, if you'd rather).
- **On a schedule:** daily or weekly, from an hour you choose. macOS starts the backup in the background whether or not the app is open. If a run fails, it tries again up to 3 times in that period.
- **See what happened:** a Dashboard with live progress, each run's log and a history of every run, with what was copied, what was missing and any errors.
- **Your photos are only read.** Bilby Backup never changes your Photos library or your source folders.

Apple silicon Macs, macOS 13 or later.

> **Status:** the first downloadable release (0.3.0) is being prepared. Until then, build it from source (below). See [plan.md](plan.md).

## Install

1. Download `Bilby-Backup-<version>-arm64.dmg` from [Releases](https://github.com/lemerv/bilby-backup/releases), open it and drag **Bilby Backup** to **Applications**.
2. Open Bilby Backup from Applications.

Bilby Backup isn't notarized by Apple (that needs a paid developer account), so the first time you open it macOS says it can't check it. To allow it, either:

- go to **System Settings › Privacy & Security**, click **Open Anyway** and confirm, or
- paste this into Terminal and open the app again:

  ```
  xattr -dr com.apple.quarantine "/Applications/Bilby Backup.app"
  ```

You only need to do this once for each version.

On first launch, Bilby Backup asks what to back up (your Photos library or a folder) and where. macOS will then ask you to allow it in Login Items (so backups can run in the background) and, at the first backup, for access to Photos or the folder, and to iCloud Drive or your drive.

**Uninstalling:** in the app, choose **Stop Scheduled Backups…**, then delete the app. Your backups, settings and logs stay where they are.

## Building from source

You need an Apple silicon Mac with macOS 13 or later, [Homebrew](https://brew.sh) Python 3.13, osxphotos and rsync, and the Xcode Command Line Tools (`xcode-select --install`).

```sh
brew install python@3.13 osxphotos rsync
```

```sh
git clone https://github.com/lemerv/bilby-backup.git && cd bilby-backup
```

```sh
/opt/homebrew/bin/python3.13 -m venv .venv && .venv/bin/pip install -e '.[dev]'
```

To run the window from the checkout:

```sh
.venv/bin/python -m pbm
```

To build the app and install it in `/Applications` (it shows what will change and asks first; the app installs its backup script on first launch):

```sh
.venv/bin/pbm install-app
```

To build the app and its DMG into `dist/` without installing anything ([docs/releasing.md](docs/releasing.md)):

```sh
.venv/bin/pbm build-app && .venv/bin/pbm build-dmg
```

### Tests

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest
```

```sh
.venv/bin/ruff check src tests && .venv/bin/mypy
```

Tests never touch your real backup: they run in a temporary home folder, with stand-ins for launchctl and the app's launcher.

## How it works

- [docs/backup-system.md](docs/backup-system.md): the backup script, its files and its log format
- [docs/architecture.md](docs/architecture.md): how the code is organised and the rules for new code
- [docs/new-mac.md](docs/new-mac.md): moving to a new Mac
- [docs/releasing.md](docs/releasing.md): making a release
- [CLAUDE.md](CLAUDE.md) and [plan.md](plan.md): how the project is developed, and what's next

## Licence

[MIT](LICENSE). The app uses [osxphotos](https://github.com/RhetTbull/osxphotos) (MIT), [PySide6 and Qt](https://www.qt.io/qt-for-python) (LGPLv3) and [rsync](https://rsync.samba.org) (GPLv3).
