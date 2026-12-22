
## Installing

Apple silicon Macs, macOS 13 or later.

1. Download `Bilby-Backup-{version}-arm64.dmg` below, open it and drag **Bilby Backup** to **Applications**. It only runs from Applications.
2. Open Bilby Backup. Bilby Backup isn't notarized by Apple (that needs a paid developer account), so the first time, macOS says it can't check it. To allow it, either:
   - go to **System Settings › Privacy & Security**, click **Open Anyway** and confirm, or
   - paste this into Terminal and open the app again:

     ```
     xattr -dr com.apple.quarantine "/Applications/Bilby Backup.app"
     ```

You only need to do this once for each version. To check the download, compare its SHA-256 (`shasum -a 256` in Terminal) with the `.sha256` file.

**Updating:** quit Bilby Backup, drag the new version to Applications and replace the old one. If this version has a new backup script, the Dashboard offers **Update Backup Script**.
