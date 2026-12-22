# Releasing

A release is a DMG on GitHub's Releases page, built by GitHub from a version tag. Nothing is built by hand, and nothing is published without a click on GitHub.

## Making a release

1. Bump the version in **both** `pyproject.toml` (`version`) and `src/pbm/core.py` (`VERSION`). A test checks they match.
2. Write `release-notes/<version>.md`: what's new, in a few plain lines. The install steps are added to every release from `packaging/release-notes-footer.md`.
3. Commit both to `main` and push, and wait for CI to pass (it also builds the app on `main`).
4. Tag and push the tag:

   ```
   git tag v0.3.0 && git push origin v0.3.0
   ```

5. The **Release** workflow checks the tag matches the version and that the notes exist, runs the same checks as CI, builds the app (`pbm build-app`), runs its self-test, makes the DMG and its checksum (`pbm build-dmg`), and creates a **draft** release `v<version>` with both attached.
6. Open the draft on GitHub's Releases page. Download the DMG and try it (ideally in a second user account): it opens, drags to Applications, is allowed once, and the first-launch screen appears.
7. Click **Publish release**.

If something's wrong before publishing: delete the draft and the tag (`git push --delete origin v0.3.0` and `git tag -d v0.3.0`), fix it on `main`, and tag again.

## A dry run

Run the **Release** workflow by hand (Actions › Release › Run workflow). It builds the app and the DMG for the current `pyproject.toml` version and uploads them as a workflow artifact (kept 14 days), without a release and without checking release notes.

## Trying the DMG on this Mac

```
.venv/bin/pbm build-app && .venv/bin/pbm build-dmg
```

Both write only into `dist/` (git-ignored); neither installs anything or touches the backup.

## What the workflows use

- GitHub's Apple silicon runners (`macos-15`) for the checks and the build; the version check and the draft run on Linux (`ubuntu-24.04`), since they need no Mac and GitHub's Macs can be short (a draft waited 15 minutes and was cancelled, 2026-12-22). Only GitHub's own actions (checkout, setup-python, cache, upload-artifact, download-artifact), each pinned by commit SHA (a test checks). The draft is made with the `gh` command on the runner. Decided 2026-12-21: no third-party actions.
- Permissions are read-only, except the one job that creates the draft (`contents: write`).
- Downloads for the build (the Python build and rsync's source, `packaging/versions.toml`) are cached by GitHub between runs, keyed on `versions.toml` and `requirements-app.txt`, and checked by SHA-256 on every use.
- Releases are signed ad hoc: no Developer ID and no notarization ([plan.md › Phase 14](../plan.md)). Users allow the app once per version (Read Me First, the release notes' footer and the README say how).

## Updating osxphotos or another pin

Change the pin in `packaging/versions.toml` (and `requirements-app.in`, then `pip-compile --generate-hashes` into `requirements-app.txt`), run the tests and the parsers against the real logs, then make a release.
