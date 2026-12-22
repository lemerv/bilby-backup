# Setting it all up on a new Mac

How to set up Bilby Backup on another Mac: the app, its external script and scheduled job, and every backup’s export database. Rewritten for Phase 6 on 2026-11-13; none of it has been run on a second Mac yet, so check each step as you go and fix this page if anything differs.

## What lives where

| Piece | Where it lives on the old Mac | Where its safe copy is |
|-------|-----------------|---------------------|
| The exported photos | iCloud Drive, `# Pictures/iCloud Photos Export`, unless the settings' `destination=` names another folder (Phase 7) | iCloud, and any backup you keep of iCloud Drive; a drive or share of your own if you moved the export there |
| The app, with the job inside | `~/Applications/Bilby Backup.app` | Rebuilt from this repo by `pbm install-app` ([src/pbm/backup_system/](../src/pbm/backup_system/) holds the script; `config.job_plist` builds the job) |
| The installed script | `~/Library/Application Support/Bilby Backup/bilby-backup.sh` | Installed from this repo, outside the signed bundle |
| Backup options, schedule and export folder | `~/Library/Application Support/Bilby Backup/backup-settings` | Copy it by hand if wanted (check its `destination=` exists on the new Mac). Setting up writes the defaults when there's none |
| The export database | `~/Library/Application Support/Bilby Backup/export.db` (and `-wal`, `-shm`) | **Nowhere else.** Copy it across by hand (below) |
| This app's code | this repo | GitHub |

**Phase 8:** every added backup has its own settings and export database under
`~/Library/Application Support/Bilby Backup/backups/<id>/`. While the job is idle, copy each database and
any `-wal` / `-shm` siblings, plus its settings, keeping these IDs and folder paths.
Migrate each database to the new Photos library separately using step 5 below with that
database’s path. Check every destination exists and matches its intended drive. Copy
removed and deleted backups' `backups/<id>/` folders too (a deleted one holds only its
one-line settings file): their IDs must not be reused. Delete removed backups' records
first (App Settings › Removed backups) to bring less across. No automatic database backup
is provided. Main keeps its original path.

Not worth moving: the success marker and the lock file (the script and lockf make them), the logs (history only).

## Why the export database matters

`--update` uses it to know what has already been exported, so a run only exports what's new or changed. Without it, the first run on the new Mac starts over on the whole library (many hours for a large library), and what it does with the files already in the destination hasn't been checked. So setting up refuses to start the schedule when the export folder has files but there's no export database, unless you choose to start anyway.

osxphotos tracks photos by the Photos library's own IDs, which needn't be the same in the new Mac's library. osxphotos 0.78.0 has a command for this (read in its source, `cli/exportdb.py` and `export_db_utils.py`, not yet run): `osxphotos exportdb --migrate-photos-library <library> <database>` matches each photo in the database to the new library by its iCloud ID and original file name, falling back to a signature, and updates the IDs. It saves a backup of the database first, and `--dry-run` reports the matches without changing anything.

## On the old Mac, before moving

1. Wait until no backup is running: the app's Dashboard shows it isn't, or `launchctl print gui/$(id -u)/io.github.lemerv.bilby-backup.job` shows `state = not running`. The export database mustn't be copied mid-export.
2. Copy `~/Library/Application Support/Bilby Backup/export.db` (and the `-wal` and `-shm` files beside it, if they're there) somewhere the new Mac can reach: iCloud Drive, a NAS or a USB drive.
3. Push this repo: `git push`.

## On the new Mac

1. **iCloud and Photos.** Sign in to iCloud, open Photos and turn on iCloud Photos, and let the library finish syncing. The script passes `--download-missing`, so the originals needn't all be downloaded first; it's just slower if they aren't. iCloud Drive must be on and synced, as the destination is in it: setting up refuses to start while the export folder isn't there.

2. **Tools.** The Command Line Tools (for git, and to build the app), Homebrew, Python and osxphotos:

   ```sh
   xcode-select --install
   ```

   ```sh
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```

   ```sh
   brew install python@3.13 osxphotos gh
   ```

   The script finds osxphotos on PATH and falls back to `/opt/homebrew/bin/osxphotos`, where Homebrew puts it on Apple Silicon. launchd's PATH omits Homebrew, so scheduled runs use that fallback. Homebrew installs the current osxphotos, which may be newer than 0.78.0; read its changelog for changes to the export database.

3. **This repo.**

   ```sh
   gh auth login
   ```

   ```sh
   mkdir -p ~/VSCode && gh repo clone lemerv/bilby-backup ~/VSCode/bilby-backup
   ```

4. **The export database.** Make its folder, then put the database from the old Mac (and its `-wal` and `-shm`, if any) into it:

   ```sh
   mkdir -p ~/"Library/Application Support/Bilby Backup"
   ```

5. **Migrate the export database to the new library,** first as a dry run, then for real if the matches look right (nearly every photo matched):

   ```sh
   osxphotos exportdb --migrate-photos-library ~/Pictures/"Photos Library.photoslibrary" --dry-run ~/"Library/Application Support/Bilby Backup/export.db"
   ```

   ```sh
   osxphotos exportdb --migrate-photos-library ~/Pictures/"Photos Library.photoslibrary" ~/"Library/Application Support/Bilby Backup/export.db"
   ```

   If the library is somewhere else, use its path instead.

6. **Signing certificate.** <a id="signing-certificate"></a>A certificate of your own, made once, that `pbm install-app` signs the app with. macOS remembers the app's permissions (iCloud Drive, used by the backup's job) by the app's name and this certificate, so they survive every rebuild. Without it the app is signed ad hoc, a new identity each build, and the job's iCloud Drive reads may be refused after a rebuild with no prompt. Nothing leaves the Mac; it's not an Apple developer certificate.

   Make it in a temporary folder:

   ```sh
   cd "$(mktemp -d)" && printf '[req]\ndistinguished_name = dn\nx509_extensions = ext\nprompt = no\n[dn]\nCN = Bilby Backup Local Signing\n[ext]\nbasicConstraints = critical,CA:false\nkeyUsage = critical,digitalSignature\nextendedKeyUsage = critical,codeSigning\n' > cert.cnf && /usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -config cert.cnf -keyout key.pem -out cert.pem && /usr/bin/openssl pkcs12 -export -inkey key.pem -in cert.pem -name "Bilby Backup Local Signing" -passout pass:pbm -out cert.p12 && pwd
   ```

   Put it in the login keychain, letting codesign use it:

   ```sh
   security import cert.p12 -k ~/Library/Keychains/login.keychain-db -P pbm -T /usr/bin/codesign
   ```

   Trust it for code signing (macOS asks for your password or Touch ID):

   ```sh
   security add-trusted-cert -p codeSign -k ~/Library/Keychains/login.keychain-db cert.pem
   ```

   Check it's there, then delete the temporary folder:

   ```sh
   security find-identity -v -p codesigning
   ```

   ```sh
   rm -rf "$(pwd)" && cd ~
   ```

   The list should show `"Bilby Backup Local Signing"` as a valid identity. It lasts 10 years. Tried 2026-11-13 up to the trust step in a throwaway keychain (LibreSSL 3.3.6): the signed requirement is `identifier "…" and certificate leaf = H"…"`, the same for every build signed with it.

7. **The app and the backup.**

   ```sh
   cd ~/VSCode/bilby-backup && /opt/homebrew/bin/python3.13 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/pbm install-app
   ```

   It builds `~/Applications/Bilby Backup.app`, shows what it will install and asks first. Then it asks whether to set up the backup: that writes the default settings if there are none and registers the job (the same 15-minute schedule, lock, logs and state folder as before). The first run comes within 15 minutes. If macOS asks to allow Bilby Backup in Login Items, allow it (the app's Dashboard has a button for that). You can also say no and set it up later from the app's Dashboard.

8. **Open the app** from `~/Applications` and drag it to the Dock.

9. **Watch the first run** in the app. If the database was migrated well, it should export only what's new since the old Mac's last run, not the whole library. **macOS asks for Photos access for Bilby Backup** (the job runs through the app’s launcher): choose Allow All Photos. The run waits for the answer. Note here what was asked.

## Folder backups (Phase 11)

Install Homebrew GNU rsync before using folder backups:

```sh
brew install rsync
```

The script expects `/opt/homebrew/bin/rsync`; the built-in `/usr/bin/rsync` failed
the archive/deletion checks and is not a substitute. GNU 3.5.2 was tested on this
Mac with local, APFS encrypted USB and iCloud Drive folders.

Retain each folder backup's settings (`kind`, `source`, `source_uuid`, destination,
schedule and on/off state), marker and ID under `backups/<id>/`, together with
the destination's named mirror and all `Removed` folders. Folder backups have no
export database. Removed backups reserve their IDs and destinations until their records
are deleted; deleted backups reserve only their IDs.
Choose the source again if its path or volume identity changed; saving records
the actual external volume UUID. Reformatting a drive changes that identity.

Unlock and mount encrypted external drives before the scheduled run. The app
does not unlock or mount them; an unavailable source waits without recording a
success. Choose a protected source while the app is open and allow macOS folder
access. Fresh prompt attribution and later background-job access still need a
manual check on the new Mac. Finder tags are best effort; APFS was tested, while
FAT32 has a known AppleDouble compatibility failure.

## Still to verify

- The whole of this page on a real second Mac, step by step.
- The `--migrate-photos-library` run and its matches.
- Whether registering on a fresh Mac asks for approval in Login Items (it didn't on the development Mac, ad hoc signed, outside `/Applications`; with the signing certificate, still to see).
- Whether a Homebrew upgrade of Python 3.13 makes macOS ask for Photos access again (a background run then waits until it's answered).
