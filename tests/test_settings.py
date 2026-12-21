from dataclasses import replace

import pytest

from pbm import config, settings
from pbm.core import PbmError

CASES = [
    (b"", settings.Options(), 0),
    (b"# comment\n\n", settings.Options(), 0),
    (b"skip_shared_albums=no\nmissing_is_failure=no\n", settings.Options(False, False), 0),
    (b"skip_shared_albums=no\r\nmissing_is_failure=no", settings.Options(False, False), 0),
    (b"other=yes\nmissing_is_failure=NO\nno equals\n", settings.Options(), 3),
    (b"skip_shared_albums=no\nskip_shared_albums=yes\nskip_shared_albums=bad\n",
     settings.Options(), 1),
    (b"missing_is_failure=$(touch PWNED)\n`touch PWNED`\n", settings.Options(), 2),
    (b" missing_is_failure=no\nmissing_is_failure=no \n", settings.Options(), 2),
    (b"future=\xff\nmissing_is_failure=no", settings.Options(True, False), 1),
    (b"skip_shared_albums=no\x00\n", settings.Options(False, True), 0),
    (b"skip_shared_albums=no\x00ignored\nmissing_is_failure=no\n",
     settings.Options(False, False), 0),
    (b"skip_shared_albums=n\x00o\n", settings.Options(), 1),
    # Phase 7: the schedule and the destination.
    (b"frequency=weekly\nweekday=wed\nstart_hour=23\n",
     settings.Options(frequency="weekly", weekday="wed", start_hour=23), 0),
    (b"frequency=monthly\nweekday=Wed\nweekday=wednesday\nstart_hour=08\nstart_hour=24\n"
     b"start_hour=-1\nstart_hour= 5\nstart_hour=$((1))\n", settings.Options(), 8),
    (b"start_hour=9\nstart_hour=bad\n", settings.Options(start_hour=9), 1),
    (b"destination=/Volumes/Photo Drive/# Export's $(touch PWNED) `x`\n",
     settings.Options(destination="/Volumes/Photo Drive/# Export's $(touch PWNED) `x`"), 0),
    (b"destination=/Volumes/A\r\n", settings.Options(destination="/Volumes/A"), 0),
    (b"destination=relative/path\ndestination=\ndestination=/\ndestination=/a/\n"
     b"destination=/a//b\ndestination=/a/../b\ndestination=/a/./b\ndestination=/a/..\n"
     b"destination=/./a\ndestination=/a\tb\ndestination=~/x\n", settings.Options(), 11),
    (b"destination=/A\ndestination=bad\n", settings.Options(destination="/A"), 1),
    (b"destination=/caf\xc3\xa9\n", settings.Options(destination="/caf\u00e9"), 0),
    # Phase 9: what's included, metadata, albums and folders.
    (b"raw_pairs=jpeg\nlive_videos=no\nbursts=selected\nedited=original\nxmp_sidecar=no\n"
     b"album_keywords=no\nperson_keywords=no\ncleanup=yes\n",
     settings.Options(raw_pairs="jpeg", live_videos=False, bursts="selected", edited="original",
                      xmp_sidecar=False, album_keywords=False, person_keywords=False,
                      cleanup=True), 0),
    (b"raw_pairs=RAW\nlive_videos=off\nbursts=some\nedited=\ncleanup=maybe\n",
     settings.Options(), 5),
    (b"album=Family\nalbum=Trips/2025 $(touch PWNED) `x`\nalbum=Family\nfolder=Trips\n",
     settings.Options(albums=("Family", "Trips/2025 $(touch PWNED) `x`")), 1),
    (b"album=\nalbum=   \nalbum=a\tb\nalbum=" + b"x" * 256 + b"\nalbum=" + b"y" * 255 + b"\n",
     settings.Options(albums=("y" * 255,)), 4),
]


@pytest.mark.parametrize("raw, expected, warnings", CASES)
def test_parser(raw, expected, warnings):
    doc = settings.parse(raw)
    assert doc.options == expected and doc.raw == raw
    assert len(doc.problems) == warnings and doc.error is None


def test_missing_file_defaults_and_no_writes(backup):
    cfg = config.load()
    assert settings.read(cfg) == settings.Document()
    assert list(backup.state.iterdir()) == []


@pytest.mark.parametrize(('line', 'keeps', 'warnings'), [
    (b'', True, 0), (b'keep_removed=yes\n', True, 0), (b'keep_removed=no\n', False, 0),
    (b'keep_removed=invalid\n', True, 1),
])
def test_folder_keep_removed_parsing(line, keeps, warnings):
    document = settings.parse(b'kind=folder\nsource=/Source\n' + line)
    assert document.options.keep_removed is keeps
    assert len(document.problems) == warnings
    assert not settings.valid('keep_removed', 'true')


def test_keep_removed_is_only_written_for_supported_folder_backups(backup):
    cfg = replace(config.load(), folder_backups=True, reads_backups=True,
                  keeps_removed_setting=True)
    folder = settings.Options(kind='folder', source='/Source', destination='/Destination',
                              keep_removed=False)
    old_cfg = replace(cfg, keeps_removed_setting=False)
    keys = settings.written_keys(cfg)
    assert 'keep_removed' in keys and 'keep_removed' not in settings.written_keys(old_cfg)
    assert b'keep_removed=no\n' in settings.render(b'', folder, keys)
    assert b'keep_removed=yes\n' in settings.render(b'', replace(folder, keep_removed=True), keys)
    old_file = settings.render(b'', folder, settings.written_keys(old_cfg))
    assert b'keep_removed=' not in old_file
    assert settings.parse(old_file).options.keep_removed
    assert settings.effective(replace(old_cfg, backup_id='b2'), folder).keep_removed
    photos = settings.parse(b'keep_removed=no\n').options
    assert photos.keep_removed
    assert b'keep_removed=' not in settings.render(b'keep_removed=no\n', photos, keys)
    assert 'keep_removed' not in photos.values()


def test_save_preserves_unknown_lines_and_uses_only_atomic_sibling(backup, monkeypatch):
    import os

    cfg = config.load()
    raw = b"# keep\r\nfuture=\xff\r\nskip_shared_albums=yes\r\nmissing_is_failure=yes"
    cfg.settings.write_bytes(raw)
    before = cfg.settings.stat().st_ino
    replacements = []
    actual_replace = os.replace

    def recording_replace(source, destination):
        from pathlib import Path
        source = Path(source)
        assert source.parent == cfg.settings.parent
        assert source != cfg.settings
        assert destination == cfg.settings
        assert cfg.settings.read_bytes() == raw     # old complete file until rename
        assert source.stat().st_mode & 0o777 == 0o600
        replacements.append((source, destination))
        actual_replace(source, destination)

    monkeypatch.setattr(os, "replace", recording_replace)
    saved = settings.save(cfg, settings.Options(False, False))
    assert saved.options == settings.Options(False, False)
    assert cfg.settings.read_bytes() == (
        b"# keep\r\nfuture=\xff\r\nskip_shared_albums=no\r\nmissing_is_failure=no")
    assert cfg.settings.stat().st_ino != before
    assert len(replacements) == 1
    assert list(backup.state.iterdir()) == [cfg.settings]


def test_save_rereads_unknown_lines_and_removes_known_duplicates(backup):
    cfg = config.load()
    cfg.settings.write_bytes(b"skip_shared_albums=no\n")
    settings.read(cfg)
    cfg.settings.write_bytes(b"skip_shared_albums=no\nskip_shared_albums=bad\nnew=keep")
    settings.save(cfg, settings.Options())
    assert cfg.settings.read_bytes() == (
        b"skip_shared_albums=yes\nnew=keep\nmissing_is_failure=yes\n")


def test_failed_replace_keeps_original_and_cleans_temporary(backup, monkeypatch):
    import os
    cfg = config.load()
    original = b"future=value\n"
    cfg.settings.write_bytes(original)

    def fail(source, destination):
        raise OSError("simulated rename failure")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(PbmError, match="Couldn't save backup settings"):
        settings.save(cfg, settings.Options(False, False))
    assert cfg.settings.read_bytes() == original
    assert list(backup.state.iterdir()) == [cfg.settings]


def test_missing_parent_and_unreadable_file_are_actionable(backup):
    cfg = config.load()
    missing = replace(cfg, settings=backup.root / "not-installed" / "backup-settings")
    with pytest.raises(PbmError, match="settings folder exists"):
        settings.save(missing, settings.Options())
    assert not missing.settings.parent.exists()
    cfg.settings.mkdir()     # a directory cannot be read as settings, even as root
    assert settings.read(cfg).error
    with pytest.raises(PbmError, match="Couldn't read backup settings"):
        settings.save(cfg, settings.Options())


def test_save_rejects_values_other_than_booleans(backup):
    with pytest.raises(PbmError, match="must be yes or no"):
        settings.save(config.load(), settings.Options(skip_shared_albums="no"))


@pytest.mark.parametrize("options, message", [
    (settings.Options(frequency="monthly"), "daily or weekly"),
    (settings.Options(weekday="Sunday"), "daily or weekly"),
    (settings.Options(start_hour=24), "from 0 to 23"),
    (settings.Options(start_hour="2"), "from 0 to 23"),
    (settings.Options(destination="relative"), "absolute path"),
    (settings.Options(destination="/a/../b"), ". or .."),
])
def test_save_rejects_bad_schedule_and_destination(backup, options, message):
    cfg = config.load()
    with pytest.raises(PbmError, match=message):
        settings.save(cfg, options)
    assert not cfg.settings.exists()


def test_save_writes_and_removes_the_destination(backup):
    cfg = replace(config.load(), reads_schedule=True)
    cfg.settings.write_bytes(b"# mine\ndestination=/Old\n")
    chosen = settings.Options(frequency="weekly", weekday="sat", start_hour=2,
                              destination="/Volumes/Photos")
    assert settings.save(cfg, chosen).options == chosen
    assert cfg.settings.read_bytes() == (
        b"# mine\ndestination=/Volumes/Photos\nskip_shared_albums=yes\nmissing_is_failure=yes\n"
        b"frequency=weekly\nweekday=sat\nstart_hour=2\n")
    settings.save(cfg, settings.Options())
    assert b"destination" not in cfg.settings.read_bytes()
    assert settings.read(cfg).options == settings.Options()


def test_a_script_without_the_schedule_gets_only_its_own_keys(backup):
    cfg = config.load()
    assert not cfg.reads_schedule
    cfg.settings.write_bytes(b"start_hour=3\nskip_shared_albums=yes\n")
    settings.save(cfg, settings.Options(False, False, start_hour=5, destination="/X"))
    # The schedule line is left as written, nothing new is added for it.
    assert cfg.settings.read_bytes() == (
        b"start_hour=3\nskip_shared_albums=no\nmissing_is_failure=no\n")
    new = replace(cfg, reads_schedule=True)
    new.settings.unlink()
    assert settings.create_defaults(new)
    assert new.settings.read_bytes() == (b"skip_shared_albums=yes\nmissing_is_failure=yes\n"
                                         b"frequency=daily\nweekday=sun\nstart_hour=0\n")


def test_describe_and_schedule_words():
    weekly = settings.Options(frequency="weekly", weekday="sun", start_hour=2)
    assert weekly.schedule() == "Weekly on Sunday, from 02:00"
    assert settings.Options().schedule() == "Daily, from 00:00"
    assert settings.Options().describe() == (
        "skip_shared_albums=yes, missing_is_failure=yes, frequency=daily, weekday=sun, "
        "start_hour=0, raw_pairs=both, live_videos=yes, bursts=all, edited=both, "
        "xmp_sidecar=yes, album_keywords=yes, person_keywords=yes, cleanup=no, albums=0")
    old = settings.Options(False, True, recorded=("skip_shared_albums", "missing_is_failure"))
    assert old.describe() == "skip_shared_albums=no, missing_is_failure=yes"


def test_summary_reads_as_words_and_only_what_was_recorded():
    icloud = "/Users/me/Library/Mobile Documents/com~apple~CloudDocs/# Pictures/Export"
    full = settings.Options(True, False, "weekly", "sun", 2, icloud)
    assert full.summary() == ["Shared albums skipped", "Missing items don't fail the run",
                              "Weekly on Sunday, from 02:00",
                              "Exports to iCloud Drive › # Pictures › Export"]
    assert settings.Options().summary() == [
        "Shared albums skipped", "Missing items fail the run", "Daily, from 00:00"]
    old = settings.Options(False, True, recorded=("skip_shared_albums", "missing_is_failure"))
    assert old.summary() == ["Shared albums included", "Missing items fail the run"]
    assert not any("_" in line or "=" in line for line in full.summary())


def test_folder_text():
    cloud = "/Users/me/Library/Mobile Documents/com~apple~CloudDocs"
    assert settings.folder_text(cloud) == "iCloud Drive"
    assert settings.folder_text(cloud + "/A/B") == "iCloud Drive › A › B"
    assert settings.folder_text("/Volumes/Backup Drive/Photos") == "Backup Drive › Photos"
    assert settings.folder_text("/Users/me/Exports") == "/Users/me/Exports"


# The same table drives the script's test (test_backup_script.PERIODS).
PERIODS = [
    # now, frequency, weekday, start_hour, period start
    ("2026-11-13 10:30", "daily", "sun", 0, "2026-11-13 00:00"),    # a Friday
    ("2026-11-13 01:30", "daily", "sun", 2, "2026-11-12 02:00"),
    ("2026-11-13 02:00", "daily", "sun", 2, "2026-11-13 02:00"),
    ("2026-11-13 23:59", "daily", "sun", 23, "2026-11-13 23:00"),
    ("2026-11-13 10:30", "weekly", "fri", 9, "2026-11-13 09:00"),
    ("2026-11-13 08:30", "weekly", "fri", 9, "2026-11-06 09:00"),
    ("2026-11-13 10:30", "weekly", "sun", 2, "2026-11-08 02:00"),
    ("2026-11-15 01:00", "weekly", "sun", 2, "2026-11-08 02:00"),
    ("2026-11-15 03:00", "weekly", "sun", 2, "2026-11-15 02:00"),
    ("2026-11-16 00:00", "weekly", "mon", 0, "2026-11-16 00:00"),
    ("2026-03-01 00:30", "daily", "sun", 1, "2026-02-28 01:00"),
    ("2027-01-01 00:10", "weekly", "thu", 3, "2026-12-31 03:00"),
]


@pytest.mark.parametrize("now, frequency, weekday, hour, expected", PERIODS)
def test_period_start(now, frequency, weekday, hour, expected):
    from datetime import datetime
    options = settings.Options(frequency=frequency, weekday=weekday, start_hour=hour)
    start = settings.period_start(datetime.fromisoformat(now), options)
    assert start.strftime("%Y-%m-%d %H:%M") == expected


def test_fifo_is_rejected_without_waiting_for_a_writer(backup):
    import os
    import subprocess
    import sys

    cfg = config.load()
    os.mkfifo(cfg.settings)
    # A separate process bounds the regression: a blocking open cannot hang pytest.
    probe = subprocess.run(
        [sys.executable, "-c", "from pbm import config, settings; "
         "doc = settings.read(config.load()); "
         "assert doc.error and 'not a regular file' in doc.error"],
        capture_output=True, text=True, timeout=3)
    assert probe.returncode == 0, probe.stderr
    with pytest.raises(PbmError, match="not a regular file"):
        settings.save(cfg, settings.Options(False, False))
    assert cfg.settings.is_fifo()


def test_config_settings_follow_state_and_override(tmp_path):
    env = {"PBM_PLIST": str(tmp_path / "missing"), "PBM_SCRIPT": str(tmp_path / "missing"),
           "PBM_STATE": str(tmp_path / "state")}
    cfg = config.load(env, tmp_path)
    assert cfg.settings == cfg.state / "backup-settings"
    env["PBM_SETTINGS"] = str(tmp_path / "test-settings")
    cfg = config.load(env, tmp_path)
    assert cfg.settings == tmp_path / "test-settings" and cfg.sources["settings"] == "PBM_SETTINGS"


def test_defaults_are_written_only_when_there_is_no_file(tmp_path):
    from pbm import config, settings
    cfg = config.load()
    path = cfg.settings
    assert settings.create_defaults(cfg) is True
    assert path.read_bytes() == b"skip_shared_albums=yes\nmissing_is_failure=yes\n"
    assert path.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in path.parent.iterdir()] == [path.name]   # no temporary left
    path.write_bytes(b"missing_is_failure=no\n")
    assert settings.create_defaults(cfg) is False
    assert path.read_bytes() == b"missing_is_failure=no\n"           # never overwritten


def test_defaults_never_replace_a_symlink_or_a_file_that_appears(tmp_path, monkeypatch):
    import os

    from pbm import config, settings
    cfg = config.load()
    cfg.settings.symlink_to(tmp_path / "nowhere")
    assert settings.create_defaults(cfg) is False and cfg.settings.is_symlink()
    cfg.settings.unlink()
    real_link = os.link

    def raced(source, target):          # someone saves settings meanwhile
        cfg.settings.write_bytes(b"skip_shared_albums=no\n")
        real_link(source, target)
    monkeypatch.setattr(os, "link", raced)
    assert settings.create_defaults(cfg) is False
    assert cfg.settings.read_bytes() == b"skip_shared_albums=no\n"
    assert [p.name for p in cfg.settings.parent.iterdir()] == [cfg.settings.name]


def test_defaults_make_the_state_folder(tmp_path, monkeypatch):
    from pbm import config, settings
    monkeypatch.setenv("PBM_SETTINGS", str(tmp_path / "new" / "state" / "backup-settings"))
    cfg = config.load()
    assert settings.create_defaults(cfg) and cfg.settings.is_file()


@pytest.mark.parametrize('recorded,expected', [
    (None, (["Shared albums skipped", "Missing items don't fail the run"],
            'Weekly on Saturday, from 03:00', 'Photo Drive › Photos Export')),
    (('skip_shared_albums', 'missing_is_failure'),
     (["Shared albums skipped", "Missing items don't fail the run"], None, None)),
    (('missing_is_failure',), (["Missing items don't fail the run"], None, None)),
    (('frequency', 'start_hour'), ([], 'Weekly on Saturday, from 03:00', None)),
    (('destination',), ([], None, 'Photo Drive › Photos Export')),
    ((), ([], None, None)),
])
def test_summary_parts_preserves_recorded_categories_and_existing_sentences(recorded, expected):
    options = settings.Options(True, False, 'weekly', 'sat', 3,
                               '/Volumes/Photo Drive/Photos Export', recorded=recorded)
    assert options.summary_parts() == expected
    # summary must not mutate a cached part or introduce the prefix into facts.
    first = options.summary_parts()
    lines = options.summary()
    assert options.summary_parts() == first
    assert lines == (expected[0] + ([expected[1]] if expected[1] else []) +
                     ([f'Exports to {expected[2]}'] if expected[2] else []))


def test_summary_parts_without_a_destination_has_no_folder_fact():
    options = settings.Options(recorded=('destination',))
    assert options.summary_parts() == ([], None, None)
    assert options.summary() == []


@pytest.mark.parametrize('value, valid', [
    ('resume', True), ('2026-11-16 02:00', True), ('2026-02-30 02:00', False),
    ('2027-10-03 02:00', True),
    ('2026-11-16 2:00', False), ('2026-11-16 24:00', False),
    ('$(touch PWNED)', False), ('', False), ('0000-01-01 02:00', False),
])
def test_pause_parser(value, valid):
    doc = settings.parse(f'paused_until={value}\n'.encode())
    assert doc.options.paused_until == (value if valid else None)
    assert bool(doc.problems) is not valid


@pytest.mark.parametrize('choice, expected', [
    ('1 hour', '2026-12-31 23:40'), ('Until tomorrow', '2027-01-01 03:00'),
    ('1 week', '2027-01-07 22:40'), ('Until I resume', 'resume'),
])
def test_pause_lengths_use_backup_start_hour(choice, expected):
    from datetime import datetime
    now = datetime(2026, 12, 31, 22, 40)
    assert settings.pause_end(choice, settings.Options(start_hour=3), now) == expected


def test_expired_pause_dropped_on_next_save_and_resume_preserves_other_settings(backup):
    from datetime import datetime
    cfg = config.load()
    cfg.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    cfg = config.load()
    cfg.settings.write_text('paused_until=2026-11-15 10:00\nfuture=keep\nenabled=no\n')
    now = datetime(2026, 11, 15, 10)
    options = settings.read(cfg).options
    assert not settings.paused(options, now)
    settings.save(cfg, options, now=now)
    assert b'paused_until=' not in cfg.settings.read_bytes()
    settings.update_pause(cfg, 'Until tomorrow', now)
    assert settings.read(cfg).options.paused_until == '2026-11-16 00:00'
    settings.update_pause(cfg, None, now)
    assert settings.read(cfg).options.paused_until is None
    assert b'future=keep' in cfg.settings.read_bytes()
    assert not settings.read(cfg).options.enabled


def test_options_save_preserves_immediate_dashboard_pause(backup):
    from pbm import service
    cfg = config.load()
    cfg.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    cfg = config.load()
    old_form = settings.Options()
    settings.update_pause(cfg, 'Until I resume')
    service.save_backup_options(cfg, replace(old_form, start_hour=5))
    assert settings.read(cfg).options.paused_until == 'resume'
    assert settings.read(cfg).options.start_hour == 5


def test_unsupported_script_preserves_pause_bytes_and_refuses_pause_action(backup):
    cfg = config.load()
    cfg.settings.write_text('paused_until=resume\n')
    with pytest.raises(PbmError, match='Install the update'):
        settings.update_pause(cfg, '1 hour')
    settings.save(cfg, settings.Options())
    assert b'paused_until=resume' in cfg.settings.read_bytes()
    assert settings.effective(cfg, settings.Options(paused_until='resume')).paused_until is None



def test_pause_save_rechecks_support_after_installation(backup):
    cfg = config.load()  # old capability snapshot
    assert not cfg.stop_and_pause
    cfg.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    settings.update_pause(cfg, 'Until I resume')
    assert settings.read(cfg).options.paused_until == 'resume'
