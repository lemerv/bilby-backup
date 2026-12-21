import os
from datetime import datetime
from pathlib import Path

import pytest

from conftest import FIXTURES, REFERENCE
from pbm import logs
from pbm.logs import Kind, Level, Outcome

LOGS = FIXTURES / "logs"


def state_of(name: str) -> logs.RunState:
    result = logs.read_all(LOGS / name)
    assert result is not None
    return result


# --- lines --------------------------------------------------------------------------

def test_progress_is_read_from_the_lines_end():
    e = logs.parse_line("Exporting Beach (2) [copy].jpg (BBBB-2.heic) (2/64605)")
    assert e == logs.Event(Kind.PROGRESS, "Beach (2) [copy].jpg", 2, 64605, "BBBB-2.heic")
    e = logs.parse_line("Exporting a (1/2).jpg (U.jpeg) (7/9)")
    assert (e.text, e.n, e.total) == ("a (1/2).jpg", 7, 9)


def test_other_exporting_lines():
    assert logs.parse_line("Exporting 64605 photos to /x/y...") == logs.Event(Kind.TOTAL,
                                                                             total=64605)
    # An edited version has no counter: not progress.
    assert logs.parse_line("Exporting edited version of a.jpg (U.jpeg)").kind is Kind.BLOCK
    assert logs.parse_line("Exported a b.jpg to /x/a b.jpg").text == "a b.jpg"
    assert logs.parse_line("Exported new file /x/a.jpg").kind is Kind.NEW


def test_metadata_from_real_excerpts_and_filter_use_the_same_rule():
    # Three shortened blocks: new MOV (Nov 16), metadata-only HEIC and
    # failed JPG sidecar (Nov 14). The failed write must not count.
    path = LOGS / 'metadata-excerpts.log'
    state = logs.read_all(path)
    assert state.metadata == 1
    found, count, _, _ = logs.matching(path, lambda line: True, 100, logs.Show.METADATA)
    assert count == 1 and 'IMG_0103.HEIC.xmp' in found[0][1]


def test_metadata_tracks_exact_destination_with_to_in_names_and_paths(tmp_path):
    path = tmp_path / 'paths.log'
    path.write_text('Exporting a to b.jpg (U.jpg) (1/2)\n'
                    'Exported a to b.jpg to /export/to to folder/a to b.jpg\n'
                    'Writing XMP sidecar /export/to to folder/a to b.jpg.xmp\n'
                    'Writing XMP sidecar /export/other.jpg.xmp\n'
                    'Exporting edited version of a to b.jpg (U.jpg)\n'
                    'Writing XMP sidecar /export/to to folder/a to b.jpg.xmp\n'
                    'Processed: 2 photos, error: 0\n')
    assert logs.read_all(path).metadata == 2
    found, count, _, _ = logs.matching(path, lambda line: True, 100, logs.Show.METADATA)
    assert count == 2 and 'other.jpg' in found[0][1]


def test_pending_metadata_survives_chunks_but_not_a_later_error_or_partial_line(tmp_path):
    path = tmp_path / 'live.log'
    path.write_text('Exporting a.jpg (U.jpg) (1/2)\nWriting XMP sidecar /export/a.jpg.xmp\n')
    _, count, _, follower = logs.matching(path, lambda line: True, 100, logs.Show.METADATA)
    state = logs.read_all(path)
    assert count == state.metadata == 0  # unfinished block
    with path.open('a') as out:
        out.write('Error exporting photo (U: a.jpg): failed\n'
                  'Exporting b.jpg (V.jpg) (2/2)\nWriting XMP sidecar /export/b.jpg.xmp\n'
                  'Processed: 2 photos, err')
    read = follower.read()
    state.feed_lines(read.lines)
    assert follower.select(read.lines, lambda line: True, logs.Show.METADATA) == []
    assert state.metadata == 0
    with path.open('a') as out:
        out.write('or: 0\n')
    read = follower.read()
    state.feed_lines(read.lines)
    selected = follower.select(read.lines, lambda line: True, logs.Show.METADATA)
    assert selected == [(5, 'Writing XMP sidecar /export/b.jpg.xmp')]
    assert state.metadata == 1


def test_metadata_accumulates_across_retry_passes(tmp_path):
    path = tmp_path / 'retry.log'
    path.write_text('Exporting a.jpg (U.jpg) (1/2)\nWriting XMP sidecar /export/a.jpg.xmp\n'
                    'Exporting b.jpg (V.jpg) (2/2)\nWriting XMP sidecar /export/b.jpg.xmp\n'
                    'Error exporting photo (V: b.jpg): failed\n'
                    'Processed: 2 photos, error: 1\n'
                    'Retrying after downloading 1 evicted sidecar\n'
                    'Exporting b.jpg (V.jpg) (2/2)\nWriting XMP sidecar /export/b.jpg.xmp\n'
                    'Processed: 2 photos, error: 0\nBackup finished: x, exit code: 0\n')
    state = logs.read_all(path)
    found, count, _, _ = logs.matching(path, lambda line: True, 100, logs.Show.METADATA)
    assert count == state.metadata == 2 and state.retry == 1
    assert [n for n, _ in found] == [2, 9]


@pytest.mark.parametrize('show, expected', [
    (logs.Show.NEW, ['Exported new file /export/a.jpg']),
    (logs.Show.UPDATED, ['Exported updated file /export/b.jpg']),
    (logs.Show.MISSING, ['Skipping missing edited live photo for a.jpg']),
])
def test_change_kinds(tmp_path, show, expected):
    path = tmp_path / 'kinds.log'
    path.write_text('Exported new file /export/a.jpg\nExported updated file /export/b.jpg\n'
                    'Skipping missing edited live photo for a.jpg\n')
    found, _, _, _ = logs.matching(path, lambda line: True, 100, show)
    assert [line for _, line in found] == expected


def test_changes_preserve_order_and_exclude_osxphotos_noise(tmp_path):
    path = tmp_path / 'changes.log'
    kept = ['Backup started: x', 'Backup: main Photos', 'Album: Favourites',
            'Writing XMP sidecar /export/a.jpg.xmp', 'Warning: example',
            'Exported updated file /export/a.jpg', 'Processed: 1 photo, error: 0',
            'Downloaded evicted sidecar: /export/b.jpg.xmp',
            'Tidied: 1 leftover reports compressed, 2 logs from before 2026-08-16 removed',
            'Backup finished: x, exit code: 0']
    path.write_text('\n'.join(kept[:3] + ['Processing albums.',
                    'Exporting a.jpg (U.jpg) (1/1)'] + kept[3:5] +
                    ['Touched date on file /export/a.jpg.xmp'] + kept[5:]) + '\n')
    found, count, _, _ = logs.matching(path, lambda line: True, 100, logs.Show.CHANGES)
    assert count == len(kept) and [line for _, line in found] == kept


def test_summary_pairs():
    e = logs.parse_line("Processed: 37 photos, exported: 40, updated: 0, skipped: 0, "
                        "updated EXIF data: 0, missing: 0, error: 0, touched date: 80")
    assert e.kind is Kind.SUMMARY
    assert e.counts == {"processed": 37, "exported": 40, "updated": 0, "skipped": 0,
                        "updated exif data": 0, "missing": 0, "error": 0, "touched date": 80}


def test_script_lines():
    e = logs.parse_line("Backup finished: Sun Nov  8 03:20:41 AEDT 2026, exit code: 1")
    assert (e.kind, e.n) == (Kind.FINISHED, 1)
    assert logs.date_from_text(e.text) == datetime(2026, 11, 8, 3, 20, 41)
    assert logs.parse_line("Backup started: Sun Nov  8 17:16:02 AEDT 2026").kind is Kind.STARTED
    assert logs.parse_line("ERROR: Export summary not found").kind is Kind.ERROR


def test_levels():
    assert logs.level("Warning: export database '/a' is in a different directory than export "
                      "destination '/b'") is Level.WARNING
    assert logs.level("ERROR: Export reported missing files or errors") is Level.ERROR
    assert logs.level("Error exporting photo (U): no original") is Level.ERROR
    assert logs.level("PermissionError: [Errno 1] Operation not permitted") is Level.ERROR
    assert logs.level("Backup finished: x, exit code: 1") is Level.ERROR
    assert logs.level("Backup finished: x, exit code: 0") is None
    assert logs.level("Processed: 1 photo, missing: 1, error: 0") is Level.ERROR
    assert logs.level("Processed: 1 photo, missing: 0, error: 0") is None
    assert logs.level("Exporting error.jpg (U.jpeg) (1/2)") is None
    assert logs.level("Exported Error report.jpg to /x") is None


def test_markers_are_stripped_for_matching_only():
    raw = "\x1b[1;32mProcessed:\x1b[0m **3** photos, exported: \x1b[1m3\x1b[0m"
    assert logs.plain(raw) == "Processed: 3 photos, exported: 3"
    assert logs.plain("Exporting a__b.jpg (U.jpg) (1/2)") == "Exporting a__b.jpg (U.jpg) (1/2)"
    assert logs.plain("`Backup finished: x, exit code: 0`") == "Backup finished: x, exit code: 0"


def test_dates():
    assert logs.date_from_text("Sun Nov  8 17:16:02 AEDT 2026") == datetime(2026, 11, 8, 17, 16, 2)
    assert logs.date_from_text("Mon Nov 16 09:00:00 2026") == datetime(2026, 11, 16, 9, 0, 0)
    assert logs.date_from_text("garbled") is None
    assert logs.started_from_name("backup-2026-11-08_17-16-02.log") == datetime(2026, 11, 8, 17,
                                                                                 16, 2)
    assert logs.started_from_name("backup-2026-13-08_17-16-02.log") is None
    assert logs.started_from_name("launchd.stdout.log") is None


# --- every outcome in docs/backup-system.md, Run outcomes ---------------------------

def test_completed():
    s = state_of("completed.log")
    assert s.outcome is Outcome.COMPLETED
    assert s.summary["exported"] == 3 and s.summary["missing"] == 0
    assert (s.n, s.total, s.current) == (3, 3, "IMG_0003.mov")
    assert s.version == "0.78.0" and s.warnings == 1 and s.errors == 0
    assert s.started == datetime(2026, 11, 8, 3, 16, 2)
    assert s.finished == datetime(2026, 11, 8, 3, 20, 41)


def test_failed_with_missing_files_and_errors():
    s = state_of("failed_errors.log")
    assert s.outcome is Outcome.FAILED and s.exit_code == 1
    assert s.summary["missing"] == 1 and s.summary["error"] == 1
    assert s.errors == 2
    assert s.error_lines[-1] == "ERROR: Export reported missing files or errors"


def test_failed_without_a_summary():
    s = state_of("failed_no_summary.log")
    assert s.outcome is Outcome.FAILED and s.summary is None
    assert s.error_lines == ["ERROR: Export summary not found"]


def test_failed_in_osxphotos():
    s = state_of("failed_osxphotos.log")
    assert s.outcome is Outcome.FAILED and s.errors == 2


def test_unfinished():
    s = state_of("interrupted.log")
    assert s.outcome is Outcome.UNFINISHED and s.finished is None
    assert (s.n, s.total) == (2, 3)


def test_half_written_last_line_is_held_back():
    s = state_of("half_written.log")
    assert s.outcome is Outcome.UNFINISHED
    assert (s.n, s.current) == (2, "Beach (2) [copy].jpg")
    assert s.exported_lines == 1   # "Exported Beach (2) [co" isn't a line yet


def test_markdown_and_ansi():
    s = state_of("markdown.log")
    assert s.outcome is Outcome.COMPLETED and s.version == "0.78.0"
    assert s.summary["processed"] == 3 and s.n == 1 and s.current == "IMG_0001.jpg"
    assert s.warnings == 1 and s.errors == 1


def test_empty_and_malformed():
    s = state_of("empty.log")
    assert s.outcome is Outcome.UNFINISHED and s.lines == 0 and s.started is None
    s = state_of("malformed.log")
    assert s.outcome is Outcome.COMPLETED and s.finished is None
    assert s.current == "café.jpg"


def test_unreadable_files_give_none(tmp_path):
    assert logs.read_all(tmp_path / "missing.log") is None
    assert logs.scan(tmp_path / "missing.log") is None


# --- finding runs --------------------------------------------------------------------

def test_find_runs(backup):
    backup.log("completed.log", "backup-2026-11-07_03-00-00.log")
    backup.log("interrupted.log", "backup-2026-11-08_03-16-02.log")
    (backup.logs / "launchd.stdout.log").write_text("")
    runs = logs.find_runs(backup.logs)
    assert [r.name for r in runs] == ["backup-2026-11-07_03-00-00.log",
                                      "backup-2026-11-08_03-16-02.log"]
    assert runs[0].started == datetime(2026, 11, 7, 3)
    assert logs.find_runs(backup.root / "nowhere") == []


# --- head and tail, and following -----------------------------------------------------

def big_log(path: Path, assets: int, finish: bool) -> None:
    lines = (LOGS / "completed.log").read_text().splitlines()[:10]
    for i in range(1, assets + 1):
        lines += [f"Exporting IMG_{i:05}.jpg (U-{i}.jpeg) ({i}/{assets})",
                  f"Exported IMG_{i:05}.jpg to /x/IMG_{i:05}.jpg",
                  f"Touched date on file /x/IMG_{i:05}.jpg"]
    if finish:
        lines += [f"Processed: {assets} photos, exported: {assets}, missing: 0, error: 0",
                  "Backup finished: Sun Nov  8 09:00:00 AEDT 2026, exit code: 0"]
    path.write_text("\n".join(lines) + "\n")


def test_scan_reads_only_head_and_tail(tmp_path):
    path = tmp_path / "big.log"
    big_log(path, 20000, finish=True)
    scanned = logs.scan(path, head=4096, tail=4096)
    s = scanned.state
    assert scanned.bytes_read == 8192 and not s.complete
    assert s.version == "0.78.0" and s.started is not None
    assert (s.n, s.total) == (20000, 20000) and s.outcome is Outcome.COMPLETED
    assert scanned.follower.offset == path.stat().st_size


def test_scan_a_small_log_reads_it_all():
    scanned = logs.scan(LOGS / "half_written.log")
    assert scanned.state.complete and scanned.follower.partial.startswith(b"Exported Beach")


def test_follower_reads_only_new_bytes_and_holds_back_a_partial_line(tmp_path):
    path = tmp_path / "live.log"
    path.write_bytes(b"one\ntwo\nthr")
    f = logs.Follower(path)
    r = f.read()
    assert r.lines == ["one", "two"] and r.bytes_read == 11 and not r.reset
    assert f.read().lines == [] and f.read().bytes_read == 0
    with path.open("ab") as out:
        out.write(b"ee\nfour")
    r = f.read()
    assert r.lines == ["three"] and r.bytes_read == 7
    with path.open("ab") as out:
        out.write(b"\n")
    assert f.read().lines == ["four"]


def test_follower_starts_again_when_the_file_shrinks_or_is_replaced(tmp_path):
    path = tmp_path / "live.log"
    path.write_bytes(b"a\nb\nc\n")
    f = logs.Follower(path)
    f.read()
    path.write_bytes(b"x\n")             # truncated and rewritten
    r = f.read()
    assert r.reset and r.lines == ["x"]
    replacement = tmp_path / "new.log"
    replacement.write_bytes(b"y\nz\n")   # longer than the offset, a new inode
    os.replace(replacement, path)
    r = f.read()
    assert r.reset and r.lines == ["y", "z"]


def test_follower_limit_and_a_missing_file(tmp_path):
    path = tmp_path / "live.log"
    path.write_bytes(b"0123456789\nabc\n")
    f = logs.Follower(path)
    assert f.read(limit=5).lines == []
    assert f.read().lines == ["0123456789", "abc"]
    path.unlink()
    assert f.read().missing


def test_a_growing_log_followed_after_a_scan(tmp_path):
    path = tmp_path / "live.log"
    big_log(path, 5000, finish=False)
    scanned = logs.scan(path, head=2048, tail=2048)
    state, follower = scanned.state, scanned.follower
    assert state.n == 5000 and state.outcome is Outcome.UNFINISHED
    with path.open("a") as out:
        out.write("Exporting next.jpg (U.jpeg) (5001/5002)\nExported next.jpg to /x\n"
                  "Processed: 5002 photos, exported: 5001, missing: 1, error: 0\n"
                  "ERROR: Export reported missing files or errors\nBackup finished: Sun "
                  "Nov  8 10:00:00 AEDT 2026, exit cod")
    read = follower.read()
    state.feed_lines(read.lines)
    assert state.n == 5001 and state.summary["missing"] == 1 and state.exit_code is None
    assert read.bytes_read < 400
    with path.open("a") as out:
        out.write("e: 1\n")
    state.feed_lines(follower.read().lines)
    assert state.outcome is Outcome.FAILED


def test_head_tail_and_matching(tmp_path):
    path = tmp_path / "big.log"
    big_log(path, 3000, finish=True)
    assert logs.head_lines(path, 300)[0].startswith("Backup started:")
    tail, offset, _ = logs.tail_lines(path, 300)
    assert tail[-1].startswith("Backup finished:") and offset == path.stat().st_size
    found, count, lines, follower = logs.matching(path, lambda line: "IMG_02999" in line, 10)
    first = 10 + 3 * 2998 + 1   # the head's lines, then three per asset
    assert count == 3 and [n for n, _ in found] == [first, first + 1, first + 2]
    assert lines == len(path.read_text().splitlines())
    assert follower.offset == path.stat().st_size


# --- the real log, copied into reference/ --------------------------------------------

def reference_logs() -> list[Path]:
    return sorted(REFERENCE.glob("backup-*.log")) if REFERENCE.is_dir() else []


@pytest.mark.skipif(not reference_logs(), reason="no copies of real logs in reference/")
@pytest.mark.parametrize("path", reference_logs(), ids=lambda p: p.name)
def test_real_logs_parse(path):
    full = logs.read_all(path)
    scanned = logs.scan(path)
    assert full is not None and scanned is not None
    assert full.started is not None and full.version
    assert full.total and full.n and 1 <= full.n <= full.total
    assert full.errors == 0 or full.outcome is not Outcome.COMPLETED
    # The head and tail give the same progress and outcome as every line.
    assert (scanned.state.n, scanned.state.total, scanned.state.outcome) == \
        (full.n, full.total, full.outcome)
    assert full.warnings >= 1   # the export database's "different directory" line


def test_run_settings_are_log_evidence_and_survive_head_tail_scan(tmp_path):
    from pbm import logs
    from pbm.settings import Options
    path = tmp_path / "large.log"
    head = b"Backup started: Sun Nov  8 03:16:02 AEDT 2026\n" \
           b"Settings: skip_shared_albums=no, missing_is_failure=no\n"
    path.write_bytes(head + b"unchanged file\n" * 50000 +
                     b"Processed: 3 photos, missing: 2, error: 0\n"
                     b"Backup finished: Sun Nov  8 03:20:41 AEDT 2026, exit code: 0\n")
    scanned = logs.scan(path)
    assert scanned.state.options == Options(False, False)
    assert not scanned.state.complete
    assert logs.read_all(path).options == Options(False, False)
    assert logs.RunState().options is None
    assert logs.parse_line("Settings: skip_shared_albums=bad, missing_is_failure=no") is None


def test_phase_7_settings_line_keeps_the_destination_as_written():
    from pbm import logs
    from pbm.settings import Options
    dest = "/Volumes/My `Photos`/__new__/**x**"
    event = logs.parse_line("Settings: skip_shared_albums=yes, missing_is_failure=no, "
                            f"frequency=weekly, weekday=sun, start_hour=2, destination={dest}\n")
    assert event.options == Options(True, False, "weekly", "sun", 2, dest)
    assert event.options.describe().endswith(f"start_hour=2, destination={dest}")
    old = logs.parse_line("Settings: skip_shared_albums=no, missing_is_failure=yes")
    assert old.options.recorded == ("skip_shared_albums", "missing_is_failure")
    assert old.options.describe() == "skip_shared_albums=no, missing_is_failure=yes"
    assert logs.parse_line("Settings: skip_shared_albums=no, missing_is_failure=yes, "
                           "frequency=daily, weekday=sun, start_hour=24") is None
    gone = logs.parse_line(f"Destination not available: {dest}\n")
    assert gone.kind is logs.Kind.UNAVAILABLE and gone.text == dest


def test_phase_9_settings_line_and_chosen_albums(tmp_path):
    from pbm import logs
    from pbm.settings import Options
    dest = "/Volumes/USB/Photos"
    line = ("Settings: skip_shared_albums=yes, missing_is_failure=no, frequency=daily, "
            "weekday=sun, start_hour=2, raw_pairs=jpeg, live_videos=no, bursts=all, "
            "edited=both, xmp_sidecar=yes, album_keywords=no, person_keywords=yes, cleanup=no, "
            f"albums=2, destination={dest}")
    path = tmp_path / "backup-2026-11-15_09-00-00.log"
    path.write_text("Backup started: Sun Nov 15 09:00:00 AEDT 2026\n" + line + "\n"
                    "Album: Family\nAlbum: Trips/2025, Japan\n"
                    "osxphotos version: 0.78.0\n"
                    "Exporting IMG_1.HEIC (UUID-1.heic) (1/2)\n"
                    "Album: not ours, osxphotos's own output\n")
    options = logs.read_all(path).options
    assert options == Options(True, False, "daily", "sun", 2, dest, raw_pairs="jpeg",
                              live_videos=False, album_keywords=False,
                              albums=("Family", "Trips/2025, Japan"))
    assert options.describe() == line.removeprefix("Settings: ")
    assert options.summary()[:5] == ["Shared albums skipped", "Missing items don't fail the run",
                                     "Only Family, Trips/2025, Japan",
                                     "RAW+JPEG pairs: JPEG only", "Live Photo videos skipped"]
    assert logs.parse_line(line.replace("raw_pairs=jpeg", "raw_pairs=all")) is None


# --- a retried run: two passes, judged by the last summary --------------------------

def test_retried_run_takes_the_last_summary_and_adds_work_done():
    s = state_of("retried_completed.log")
    assert s.outcome is Outcome.COMPLETED and s.retry == 2
    assert s.first_summary["error"] == 2 and s.first_errors == 2
    # Errors, missing and skipped are the second pass's; exported and touched
    # add both passes' work.
    assert s.summary["error"] == 0 and s.summary["skipped"] == 3
    assert s.summary["exported"] == 1 and s.summary["touched date"] == 3
    assert s.errors == 0 and s.error_lines == []
    # Progress stays where the first pass got to.
    assert (s.n, s.total) == (3, 3)
    assert s.retry_text() == "First pass: 2 errors; retried after downloading 2 evicted sidecars."


def test_retried_run_that_still_fails_reports_the_second_pass():
    s = state_of("retried_failed.log")
    assert s.outcome is Outcome.FAILED and s.retry == 1
    assert s.summary["error"] == 1 and s.first_summary["error"] == 2
    assert s.errors == 2   # the second pass's error line and the script's ERROR line
    assert s.error_lines[-1] == "ERROR: Export reported missing files or errors"
    assert "IMG_0001" not in " ".join(s.error_lines)
    assert s.warnings == 1   # the failed download, kept across the retry
    assert s.retry_text() == "First pass: 2 errors; retried after downloading 1 evicted sidecar."


def test_retrying_run_keeps_first_pass_progress_and_has_no_summary_yet():
    s = state_of("retrying.log")
    assert s.outcome is Outcome.UNFINISHED and s.retry == 2
    assert (s.n, s.total) == (3, 3) and s.current == "IMG_0002.HEIC"
    assert s.summary is None and s.first_summary["error"] == 2


def test_retry_line_parse_and_level():
    event = logs.parse_line("Retrying after downloading 13 evicted sidecars")
    assert event is not None and event.kind is Kind.RETRY and event.n == 13
    assert logs.parse_line("Retrying after downloading 1 evicted sidecar").n == 1
    assert logs.level("Retrying after downloading 13 evicted sidecars") is None
    assert logs.level("Downloaded evicted sidecar: /x.xmp") is None
    assert logs.level("WARNING: Could not download evicted sidecar (still dataless): /x.xmp") \
        is Level.WARNING
    assert logs.RunState().retry_text() is None


@pytest.mark.parametrize("finish", [True, False])
def test_scan_finds_a_retry_line_between_head_and_tail(tmp_path, finish):
    # Each pass far bigger than the head and the tail together, as in a real
    # 3.8 MB pass: the retry line and the first summary are only in the middle.
    progress = "".join(f"Exporting IMG_{i}.HEIC (AAAAAAAA-{i:012}.heic) ({i}/40000)\n"
                       for i in range(1, 40001))
    first = ("Backup started: Fri Nov 13 11:40:02 AEDT 2026\nosxphotos version: 0.78.0\n"
             + progress +
             "Error exporting photo (X: y) as z: [Errno 11] Resource deadlock avoided: '/e/a.xmp'\n"
             "Processed: 40000 photos, exported: 5, skipped: 1, missing: 384, error: 13, "
             "touched date: 0\nDownloaded evicted sidecar: /e/a.xmp\n"
             "Retrying after downloading 13 evicted sidecars\n")
    second = progress[: len(progress) // 2]
    if finish:
        second = progress + ("Processed: 40000 photos, exported: 0, skipped: 6, missing: 384, "
                             "error: 0, touched date: 12\n"
                             "Backup finished: Fri Nov 13 11:54:23 AEDT 2026, exit code: 1\n")
    path = tmp_path / "backup-2026-11-13_11-40-02.log"
    path.write_text(first + second)
    scanned = logs.scan(path)
    full = logs.read_all(path)
    assert scanned is not None and full is not None and not scanned.state.complete
    for s in (scanned.state, full):
        assert s.retry == 13 and s.first_summary["error"] == 13
        assert (s.n, s.total) == (40000, 40000)
        if finish:
            assert s.summary["error"] == 0 and s.summary["exported"] == 5
            assert s.summary["touched date"] == 12
        else:
            assert s.summary is None and s.outcome is Outcome.UNFINISHED
    assert scanned.state.retry_text() == full.retry_text()


def test_scan_without_a_retry_reads_as_before(tmp_path):
    path = tmp_path / "big.log"
    big_log(path, 20000, finish=True)
    s = logs.scan(path, head=4096, tail=4096).state
    assert s.retry is None and s.first_summary is None



def test_requested_event_is_information_and_unknown_lines_stay_tolerated():
    from pbm.logs import Kind, RunState, level, parse_line
    line = "Requested: Run Backup Now at 2026-11-14 10:00:00"
    event = parse_line(line)
    assert event.kind is Kind.REQUESTED and event.text == "2026-11-14 10:00:00"
    assert level(line) is None
    state = RunState()
    state.feed_lines([line, "Requested: a future request kind", "unknown"])
    assert state.requested_text == "2026-11-14 10:00:00"
    assert state.warnings == 0 and state.errors == 0
    assert RunState().requested_text is None



def test_stopped_has_its_own_outcome_and_end_time_without_a_finish_or_summary():
    stopped = state_of('stopped.log')
    assert stopped.outcome is Outcome.STOPPED
    assert stopped.finished == datetime(2026, 11, 8, 3, 17, 2)
    assert stopped.exit_code is None and stopped.summary is None
    assert stopped.n == 2 and stopped.options.paused_until == 'resume'
    assert state_of('interrupted.log').outcome is Outcome.UNFINISHED
    # A half-written line must not turn an interruption into an explicit Stop.
    stopped = logs.RunState()
    stopped.feed_lines(['Backup stop'])
    assert stopped.outcome is Outcome.UNFINISHED



def test_explicit_stop_after_a_summary_is_still_stopped():
    state = logs.RunState()
    state.feed_lines(['Processed: 3 photos, exported: 3, missing: 0, error: 0',
                     'Backup stopped: Sun Nov  8 03:17:02 AEDT 2026'])
    assert state.outcome is Outcome.STOPPED
    assert state.finished == datetime(2026, 11, 8, 3, 17, 2)
