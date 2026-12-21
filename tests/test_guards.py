# Guards for the Rules for new code (docs/architecture.md), including the
# safety guards: only the agreed settings file writes, no export database, one way to start a
# backup. test_layers.py guards the imports; this file guards the rest.
#
# Allow-lists: each entry names a place where the pattern is fine, with its
# reason. A new place fails; an entry no longer needed fails too, so the list
# only shrinks with the code. To add an entry, raise it with the user first and
# give the reason here.

import ast
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PBM = ROOT / "src" / "pbm"


def modules() -> dict[str, ast.Module]:
    return {p.relative_to(PBM).as_posix(): ast.parse(p.read_text(encoding="utf-8"))
            for p in sorted(PBM.rglob("*.py"))}


def calls(tree: ast.Module):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            yield node


def strings(tree: ast.Module):
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node


def attribute_call(node: ast.Call, owner: str | None = None) -> str | None:
    # "name" for a call x.name(…); with `owner`, only owner.name(…).
    f = node.func
    if not isinstance(f, ast.Attribute):
        return None
    if owner is not None and not (isinstance(f.value, ast.Name) and f.value.id == owner):
        return None
    return f.attr


def subprocess_call(node: ast.Call) -> str | None:
    kind = attribute_call(node, "subprocess")
    return kind if kind in {"run", "Popen", "check_output", "check_call", "call"} else None


def runs_command(node: ast.Call) -> bool:
    # subprocess, core.run, run, or a `runner` passed in (core.run by default).
    return bool(subprocess_call(node)) or attribute_call(node, "core") == "run" or (
        isinstance(node.func, ast.Name) and node.func.id in {"run", "runner"}) or \
        attribute_call(node, "self") == "runner"


def check_allowed(found: Counter, allowed: dict, what: str) -> None:
    allowed_counts = Counter({key: n for key, (n, _why) in allowed.items()})
    new = found - allowed_counts
    stale = allowed_counts - found
    assert not new, f"{what} in new places (see docs/architecture.md, Rules for new code): " \
                    f"{sorted(new.elements())}"
    assert not stale, f"{what}: allow-list entries no longer needed, remove them: " \
                      f"{sorted(stale.elements())}"


# --- External commands --------------------------------------------------------

# (module, call): (how many, why it has no timeout)
NO_TIMEOUT: dict = {}


def test_every_external_command_has_a_timeout():
    found: Counter = Counter()
    for name, tree in modules().items():
        for node in calls(tree):
            kind = subprocess_call(node)
            if kind and not any(k.arg == "timeout" for k in node.keywords):
                found[(name, kind)] += 1
    check_allowed(found, NO_TIMEOUT, "subprocess calls with no timeout")


def test_no_shell():
    found = [f"{name}:{node.lineno}" for name, tree in modules().items() for node in calls(tree)
             if runs_command(node) and any(k.arg == "shell" for k in node.keywords)]
    found += [f"{name}:{node.lineno}" for name, tree in modules().items() for node in calls(tree)
              if attribute_call(node, "os") in {"system", "popen"}]
    assert not found, f"commands through a shell: {found}"


# --- Safety: read-only towards the backup except its settings -----------------

PATH_WRITES = {"write_text", "write_bytes", "unlink", "rename", "renamex_np", "mkdir",
               "rmdir", "touch",
               "symlink_to", "hardlink_to", "chmod"}
OS_WRITES = {"remove", "unlink", "rename", "replace", "makedirs", "mkdir", "rmdir",
             "removedirs", "symlink", "link", "chmod", "fchmod", "truncate"}

# (module, what): (how many, why it writes).
#
# install_app.py: `pbm install-app` builds the app bundle in ~/Applications, in
# a temporary folder beside it that's swapped in and removed (the user agreed
# to this on 2026-11-09). It writes no backup state; its paths are the
# bundle's own, plus the approved external runner below.
_BUNDLE = "builds the app bundle (pbm install-app), without backup state"
# Approved 2026-11-14: install the runner outside the signed bundle so script
# edits don't invalidate BTM. A private sibling is renamed under around_swap's
# lock; no state, logs, markers, lock contents, database or exports are written.
_SCRIPT = "install_script: atomic runner install in Application Support (2026-11-14)"
# Phase 5, agreed 2026-11-10: two editable backup options need one file.
# Only settings.save writes Config.settings, via a private temporary sibling;
# no folders, script, marker, logs, database or exports. Behavioural coverage
# in test_settings checks the replacement destination and cleanup on failure.
_SETTINGS = "settings.save: atomic settings for the selected backup (Phase 8, approved 2026-11-14)"
# Phase 6, agreed 2026-11-13: setting up the backup writes the default
# settings only when there's no settings file (this Mac has
# missing_is_failure=no, never overwritten). settings.create_defaults links a
# temporary sibling into place, which fails if the name is taken, and makes
# the state folder if it's missing, as the script's own mkdir -p would.
_DEFAULTS = "settings.create_defaults: the defaults, only when there's no file (Phase 6)"
# Phase 6, agreed 2026-11-13: migrating this Mac once, with the user's go at
# that moment, removes the old ~/.local/bin script and the old LaunchAgent
# plist after the app's job is registered (service.migrate).
_MIGRATE = "service.migrate removes the old script and LaunchAgent plist (Phase 6)"
_RUN_NOW = ("controls.kickstart writes the selected backup request, including queued "
            "requests while another backup runs (Phase 8, approved 2026-11-14), "
            "atomically, and removes it if kickstart fails (2026-11-14); "
            "allow_removals=yes is a one-run field (approved 2026-11-15), with the "
            "keep_removed it was confirmed for (Phase 12 review, 2026-11-29)")
_CREATE = ("settings.create_backup: a new id folder and exclusive settings file only; "
           "never replaces files (Phase 8, approved 2026-11-14)")
_PREFERENCES = ("preferences.save_accent: the app's own preferences file (the accent "
                "colour), atomically through a temporary sibling; never the backup's files "
                "(approved 2026-11-15)")
_PHOTOS_MOVE = (
    'approved 2026-11-30: service.move_removed_photos renames listed exported files into '
    'a sibling <export folder> Removed/dated folder and removes only the folders the move '
    'emptied, while idle and under the lock. The dated folder records the move in moved.txt.'
)
_EMPTY_DATED = ('approved 2026-12-01: when moved.txt cannot be created and nothing has moved, '
                'service.move_removed_photos removes the empty dated folder it just made')
# Review fix, 2026-12-01: the same approved move, made atomic. renamex_np with
# RENAME_EXCL fails if the destination exists instead of replacing it.
_EXCLUSIVE = 'the move renames with RENAME_EXCL, so it never replaces a file (2026-12-01)'
# exFAT answers ENOTSUP to RENAME_EXCL for a free name (found 2026-12-01), so
# there the move checks and then uses this os.rename, as before the fix.
_EXFAT = 'only where RENAME_EXCL is unsupported (exFAT): check, then rename (2026-12-01)'
# Approved 2026-12-15: deleting a removed backup's own records. Only
# service.delete_backup, never main, while the job is idle and under the lock:
# backups/<id>/backup-settings replaced through a private sibling by the
# record that keeps the id (settings.DELETED_RECORD), the folder's other files
# unlinked (the export database by name, never opened), and logs/<id>/ removed.
# Never the destination, its Removed folders or the source.
_DELETE = ("approved 2026-12-15: service.delete_backup deletes a removed backup's own "
           "records (state files, export database unopened, logs/<id>/), keeping only "
           "its id record; never main, its destination or source")
WRITES: dict = {
    ('backup_system/osxphotos-backup.sh', 'rsync copy'): (
        1, 'approved 2026-11-15: script-only copy into destination/source-name; '
           'Homebrew rsync substitution subsequently approved by the user'),
    ('backup_system/osxphotos-backup.sh', 'failed attempts'): (
        1, 'agreed 2026-11-17: after a finished failed run, the backup\'s own '
           'failed-attempts file (this period\'s start times plus this run\'s), '
           'through a private sibling renamed over it; read to skip scheduled checks '
           'after the first attempt and FAILED_RETRIES retries'),
    ('backup_system/osxphotos-backup.sh', 'rsync archive'): (
        1, 'approved 2026-11-15: replaced/deleted files move only to sibling '
           'destination/Removed/YYYY-MM-DD HH-MM; source is never written'),
    ('backup_system/osxphotos-backup.sh', 'tidy logs'): (
        3, 'approved 2026-11-30: once its log has started, a run gzips its own '
           'backup\'s leftover backup-<time>.csv reports (regular files, no .csv.gz '
           'of the name) and removes its backup-<time>.log files from more than 90 days '
           'before its start, keeping the newest 30 and its own. Phase 13 also '
           'removes this backup’s leftover .cleanup.partial files'),
    ('backup_system/osxphotos-backup.sh', 'cleanup lists'): (
        5, 'Phase 13, approved 2026-11-30: write NUL-separated paths only to a '
           'partial beside the run log, publish it after a clean Photos run or '
           'discard it, and prune the published list with its log'),
    ('backup_system/osxphotos-backup.sh', 'rsync delete'): (
        1, 'approved 2026-11-29: keep_removed=no, mirror files deleted/overwritten '
           'without archiving; source never written'),
    ("preferences.py", "mkdir"): (1, _PREFERENCES + ": its folder, if missing"),
    ("preferences.py", "tempfile.mkstemp"): (1, _PREFERENCES),
    ("preferences.py", "open wb"): (1, _PREFERENCES),
    ("preferences.py", "os.replace"): (1, _PREFERENCES),
    ("preferences.py", "os.unlink"): (1, _PREFERENCES + ": temporary sibling cleanup"),
    ("preferences.py", "unlink"): (1, _PREFERENCES + ": the same os.unlink call"),
    ("settings.py", "open xb"): (1, _CREATE),
    ("settings.py", "os.fchmod"): (1, _CREATE + ": private settings permissions (0600)"),
    ("controls.py", "tempfile.mkstemp"): (1, _RUN_NOW),
    ("controls.py", "open wb"): (1, _RUN_NOW),
    ("controls.py", "os.replace"): (1, _RUN_NOW),
    ("controls.py", "os.unlink"): (1, _RUN_NOW + ": temporary sibling cleanup"),
    ("controls.py", "unlink"): (2, _RUN_NOW + ": temporary sibling and failed request cleanup"),
    ("settings.py", "tempfile.mkstemp"): (2, _SETTINGS + "; " + _DEFAULTS),
    ("settings.py", "open wb"): (2, _SETTINGS + "; " + _DEFAULTS),
    ("settings.py", "os.replace"): (1, _SETTINGS),
    ("settings.py", "os.link"): (1, _DEFAULTS + ": never replaces a file"),
    ("settings.py", "mkdir"): (3, _DEFAULTS + "; " + _CREATE),
    ("settings.py", "os.unlink"): (2, _SETTINGS + "; " + _DEFAULTS +
                                   ": each cleans up its temporary sibling"),
    ("settings.py", "unlink"): (2, _SETTINGS + ": the same os.unlink calls"),
    ("service.py", "os.unlink"): (3, _MIGRATE + "; " + _DELETE + ": its state files and "
                                  "the record's temporary sibling"),
    ("service.py", "unlink"): (3, _MIGRATE + "; " + _DELETE + ": the same os.unlink calls"),
    ("service.py", "tempfile.mkstemp"): (1, _DELETE + ": the id record's private sibling"),
    ("service.py", "open wb"): (1, _DELETE + ": the id record's private sibling"),
    ("service.py", "os.replace"): (1, _DELETE + ": the id record over backup-settings"),
    ("service.py", "shutil.rmtree"): (1, _DELETE + ": logs/<id>/, never a symbolic link"),
    ("service.py", "mkdir"): (3, _PHOTOS_MOVE),
    ("service.py", "open x"): (1, _PHOTOS_MOVE),
    ("service.py", "renamex_np"): (1, _PHOTOS_MOVE + "; " + _EXCLUSIVE),
    ("service.py", "os.rename"): (1, _PHOTOS_MOVE + "; " + _EXFAT),
    ("service.py", "rename"): (1, _PHOTOS_MOVE + "; " + _EXFAT),
    ("service.py", "os.rmdir"): (2, _PHOTOS_MOVE + "; " + _EMPTY_DATED),
    ("service.py", "rmdir"): (2, _PHOTOS_MOVE + "; " + _EMPTY_DATED),
    ("install_app.py", "mkdir"): (6, _BUNDLE + ": bundle folders and iconset; " +
                                    _SCRIPT + ": external script folder"),
    ("install_app.py", "write_text"): (2, _BUNDLE + ": launcher.m and launch.py"),
    ("install_app.py", "tempfile.mkstemp"): (1, _SCRIPT + ": private temporary sibling"),
    ("install_app.py", "write_bytes"): (1, _SCRIPT + ": write only the private sibling"),
    ("install_app.py", "chmod"): (1, _SCRIPT + ": sibling made executable (0755)"),
    ("install_app.py", "unlink"): (1, _SCRIPT + ": sibling cleanup, including failure"),
    ("install_app.py", "open wb"): (2, _BUNDLE + ": Info.plist and the job's plist"),
    ("install_app.py", "os.rename"): (3, _BUNDLE + ": old bundle out, new in; " +
                                        _SCRIPT + ": sibling into installed script"),
    ("install_app.py", "rename"): (3, _BUNDLE + "; " + _SCRIPT + ": same os.rename calls"),
    ("install_app.py", "shutil.rmtree"): (2, _BUNDLE + ": removes the temporary folder, and "
                                              "the app under its earlier name if ours"),
}


def read_only_flags(node: ast.AST | None) -> bool:
    if isinstance(node, ast.Attribute):
        return isinstance(node.value, ast.Name) and node.value.id == "os" and node.attr in {
            "O_RDONLY", "O_NONBLOCK", "O_CLOEXEC", "O_NOFOLLOW"}
    return isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr) and \
        read_only_flags(node.left) and read_only_flags(node.right)


def open_mode(node: ast.Call) -> str | None:
    if attribute_call(node, "os") == "open":
        flags = next((k.value for k in node.keywords if k.arg == "flags"), None)
        if flags is None and len(node.args) > 1:
            flags = node.args[1]
        return "rb" if read_only_flags(flags) else "?"
    is_open = (isinstance(node.func, ast.Name) and node.func.id == "open") or \
        attribute_call(node) in {"open", "fdopen"}
    if not is_open:
        return None
    mode = next((k.value for k in node.keywords if k.arg == "mode"), None)
    if mode is None:
        positional = 1 if isinstance(node.func, ast.Name) or \
            attribute_call(node) == "fdopen" else 0   # open(path, mode); p.open(mode)
        mode = node.args[positional] if len(node.args) > positional else None
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return mode.value
    return None if mode is None else "?"   # a mode that isn't a literal counts as a write


def test_os_open_flags_do_not_hide_writes():
    for flags, expected in (
        ("os.O_RDONLY | os.O_NONBLOCK", "rb"),
        ("os.O_WRONLY | os.O_NONBLOCK", "?"),
        ("os.O_RDONLY | os.O_CREAT", "?"),
        ("flags | os.O_NONBLOCK", "?"),
    ):
        call = ast.parse(f"os.open(path, {flags})", mode="eval").body
        assert isinstance(call, ast.Call)
        assert open_mode(call) == expected


def test_nothing_writes():
    found: Counter = Counter()
    for name, tree in modules().items():
        for node in calls(tree):
            mode = open_mode(node)
            if mode is not None and set(mode) & set("wax+?"):
                found[(name, f"open {mode}")] += 1
            if attribute_call(node) in PATH_WRITES:
                found[(name, attribute_call(node))] += 1
            if attribute_call(node, "os") in OS_WRITES:
                found[(name, f"os.{attribute_call(node, 'os')}")] += 1
            if attribute_call(node, "shutil"):
                found[(name, f"shutil.{attribute_call(node, 'shutil')}")] += 1
            if attribute_call(node, "tempfile") in {"mkstemp", "NamedTemporaryFile"}:
                found[(name, f"tempfile.{attribute_call(node, 'tempfile')}")] += 1
    script = (PBM / 'backup_system/osxphotos-backup.sh').read_text()
    copies = [line for line in script.splitlines()
              if 'run_wait /usr/bin/caffeinate -i "$FOLDER_RSYNC"' in line and '--progress' in line]
    found[('backup_system/osxphotos-backup.sh', 'rsync copy')] += len(copies)
    if re.search(r'\bARGS\+?=\([^\n]*--backup(?=[\s)])', script) and \
            '"--backup-dir=$REMOVED_RUN"' in script:
        found[('backup_system/osxphotos-backup.sh', 'rsync archive')] += len(copies)
    if 'ARGS+=(--delete)' in script:
        found[('backup_system/osxphotos-backup.sh', 'rsync delete')] += len(copies)
    # tidy_logs: compress reports, remove old logs and remove orphaned partials.
    found[('backup_system/osxphotos-backup.sh', 'tidy logs')] += sum(
        1 for line in script.splitlines()
        if '"$OLD"' in line and re.search(r'\b(?:rm|gzip|mv|cp|>)', line))
    found[('backup_system/osxphotos-backup.sh', 'cleanup lists')] += sum(
        1 for line in script.splitlines()
        if re.search(r'(?:rm -f|mv -f|>\s*")', line)
        and any(name in line for name in ('$PBM_CLEANUP_LIST', '${OLD%.log}.cleanup')))
    # Every write naming the failed-attempts file: its one atomic replacement.
    found[('backup_system/osxphotos-backup.sh', 'failed attempts')] += sum(
        1 for line in script.splitlines()
        if '"$FAILED_FILE' in line and ('>' in line or 'mv ' in line or 'rm ' in line))
    check_allowed(found, WRITES, "file writes")


def test_only_service_moves_exported_files():
    found = set()
    for name, tree in modules().items():
        if name == 'install_app.py':
            continue  # its three bundle/script renames are counted in WRITES
        for function in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
            found.update((name, function.name, ast.unparse(node))
                         for node in calls(function)
                         if attribute_call(node) in {'rename', 'renamex_np', 'rmdir'})
    assert found == {
        ('service.py', '_exclusive_rename', '_libc().renamex_np(os.fsencode(source), '
                                            'os.fsencode(destination), RENAME_EXCL)'),
        ('service.py', '_rename_new', 'os.rename(source, destination)'),
        ('service.py', '_remove_empty_parents', 'os.rmdir(folder)'),
        ('service.py', '_remove_made_folder', 'os.rmdir(target)'),
    }


def test_folder_source_is_never_a_write_target():
    script = (PBM / 'backup_system/osxphotos-backup.sh').read_text()
    commands = [line.strip() for line in script.splitlines()
                if 'run_wait /usr/bin/caffeinate -i "$FOLDER_RSYNC"' in line]
    assert len(commands) == 2
    assert all('"$SOURCE/" "$MIRROR/" >> "$LOG" 2>&1' in line for line in commands)
    assert not any(flag in script for flag in ('--inplace', '--remove-source-files',
                                               '--keep-dirlinks', '--copy-links'))
    assert 'local MIRROR="$DEST/${SOURCE##*/}"' in script
    assert 'REMOVED_RUN="$DEST/Removed/${STARTED/:/-}"' in script
    assert not re.search(r'(?:>|>>)\s*"\$SOURCE', script)
    assert not re.search(r'^\s*(?:rm|mv|cp|mkdir|touch).*"\$SOURCE', script, re.MULTILINE)
    helper = script.split("<<'PY'\n", 1)[1].split('\nPY\n', 1)[0]
    for node in calls(ast.parse(helper)):
        assert attribute_call(node, 'os') not in OS_WRITES
        assert attribute_call(node) not in PATH_WRITES
        mode = open_mode(node)
        assert mode is None or not set(mode) & set('wax+?')


def test_settings_write_is_confined_to_its_configured_file():
    tree = modules()["settings.py"]
    for function in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
        writes = [node for node in calls(function) if
                  attribute_call(node, "tempfile") == "mkstemp" or
                  attribute_call(node, "os") in {"fdopen", "replace", "unlink", "link"} or
                  attribute_call(node) == "mkdir"]
        if writes:
            assert function.name in {"save", "create_defaults", "create_backup"}, \
                "settings writes belong only in settings.save and settings.create_defaults"
        for node in writes:
            kind = attribute_call(node)
            if kind in {"replace", "link"}:
                assert [ast.unparse(arg) for arg in node.args] == ["temporary", "cfg.settings"]
                assert kind == ("replace" if function.name == "save" else "link")
            elif kind == "mkdir":
                expected = ({"cfg.backups_dir.mkdir", "backup.settings.parent.mkdir"}
                            if function.name == "create_backup" else {"cfg.settings.parent.mkdir"})
                assert ast.unparse(node.func) in expected
            elif kind == "mkstemp":
                directory = next(k.value for k in node.keywords if k.arg == "dir")
                assert ast.unparse(directory) == "cfg.settings.parent"
            elif kind == "unlink":
                assert [ast.unparse(arg) for arg in node.args] == ["temporary"]


def test_run_request_writes_are_confined_to_the_action():
    tree = modules()["controls.py"]
    for function in (node for node in tree.body if isinstance(node, ast.FunctionDef)):
        writes = [node for node in calls(function) if
                  attribute_call(node, "tempfile") == "mkstemp" or
                  attribute_call(node) in {"replace", "unlink", "fdopen"}]
        if writes:
            assert function.name == "kickstart"
        for node in writes:
            if attribute_call(node) == "replace":
                assert [ast.unparse(arg) for arg in node.args] == ["temporary", "cfg.run_now"]
            elif attribute_call(node) == "mkstemp":
                assert ast.unparse(next(k.value for k in node.keywords if k.arg == "dir")) == \
                    "cfg.run_now.parent"


def test_never_opens_the_export_database():
    found = [name for name, tree in modules().items() for node in ast.walk(tree)
             if (isinstance(node, ast.Import) and any(a.name == "sqlite3" for a in node.names))
             or (isinstance(node, ast.ImportFrom) and node.module == "sqlite3")]
    assert not found, f"sqlite3 imported (never open the export database): {found}"


def test_only_controls_starts_a_backup():
    # launchctl kickstart, only from controls.py, and never with -k (which
    # kills a running export first).
    found = [name for name, tree in modules().items() if name != "controls.py"
             for node in strings(tree) if "kickstart" in node.value]
    assert not found, f"kickstart outside controls.py: {found}"
    tree = modules().get("controls.py")
    if tree is not None:
        flags = [node.lineno for node in strings(tree) if node.value in {"-k", "-kp", "-pk"}]
        assert not flags, f"kickstart -k in controls.py, line {flags}"


# Phase 6, agreed 2026-11-13: each of these changes what launchd runs, so each
# lives in exactly one module. service.py registers and unregisters the job
# (through the app's launcher), boots out the old LaunchAgent once while
# migrating (bootstrap only to put it back if registering fails), and takes
# backup.lock (flock, opened read-only) while it changes the job. install_app
# writes the launcher whose --service modes do the registering.
CONFINED = {
    "registration": ({"register", "unregister"}, "service.py"),
    "bootout": ({"bootout", "bootstrap"}, "service.py"),
}


def test_registration_and_bootout_are_each_in_one_module():
    for what, (words, home) in CONFINED.items():
        found = sorted({name for name, tree in modules().items() for node in strings(tree)
                        if node.value in words and name != home})
        assert not found, f"{what} outside {home}: {found}"


def test_the_lock_is_taken_only_by_service_and_read_only():
    found = sorted({name for name, tree in modules().items() for node in ast.walk(tree)
                    if (isinstance(node, ast.Import) and any(a.name == "fcntl" for a in node.names))
                    or (isinstance(node, ast.ImportFrom) and node.module == "fcntl")})
    assert found == ["service.py"], f"fcntl (the backup's lock) imported in {found}"
    tree = modules()["service.py"]
    opens = [node for node in calls(tree) if attribute_call(node, "os") == "open"]
    assert len(opens) == 1 and open_mode(opens[0]) == "rb"
    assert ast.unparse(opens[0].args[0]) == "cfg.lock"
    flocks = [ast.unparse(node.args[1]) for node in calls(tree)
              if attribute_call(node, "fcntl") == "flock"]
    assert flocks == ["fcntl.LOCK_EX | fcntl.LOCK_NB"]


# The one osxphotos command the app runs itself, with its reason. Approved by
# the user 2026-11-15 (Phase 9): the Settings tab's album picker needs the
# library's album names. `osxphotos albums --json` only lists them.
OSXPHOTOS_COMMANDS = {
    "albums.py": "[str(cfg.osxphotos), 'albums', '--json']",
}


def test_never_runs_the_backup_itself():
    # osxphotos and the script run only under launchd. Paths come from config,
    # so this looks at the names a command is built from as well as literals.
    found = []
    allowed = []
    for name, tree in modules().items():
        for node in calls(tree):
            if runs_command(node) and node.args:
                command = ast.unparse(node.args[0])
                text = command.lower()
                if any(word in text for word in ("osxphotos", "script", ".sh", "caffeinate",
                                                 "lockf")):
                    if OSXPHOTOS_COMMANDS.get(name) == command:
                        allowed.append(name)
                    else:
                        found.append(f"{name}:{node.lineno}")
    assert not found, f"the backup run directly, not through launchd: {found}"
    assert sorted(allowed) == sorted(OSXPHOTOS_COMMANDS), "update OSXPHOTOS_COMMANDS"


# --- One of each shared thing -------------------------------------------------

TEXT_HELPERS = {"plural", "size_text", "some", "duration", "error_text", "short_date",
                "result_title"}


def test_text_helpers_are_defined_once():
    found = [f"{name} {node.name}" for name, tree in modules().items() if name != "text.py"
             for node in ast.walk(tree)
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name in TEXT_HELPERS]
    assert not found, f"copies of pbm.text helpers: {found}"


# Fragments of the backup system's paths and label. They belong in config.py,
# read from the real plist and script where practical.
PATH_FRAGMENTS = ("Application Support", "Library/Logs", ".local/", "LaunchAgents",
                  "Mobile Documents", "CloudDocs",
                  "com.local.osxphotos-backup", "photos-backup.job", ".osxphotos_export.db",
                  "last-successful-backup", "backup.lock", "run-now")


def test_paths_come_from_config():
    found = sorted({f"{name}: {node.value!r}" for name, tree in modules().items()
                    if name != "config.py"
                    for node in strings(tree) if any(f in node.value for f in PATH_FRAGMENTS)})
    assert not found, f"backup paths outside config.py: {found}"


# --- Core and front end -------------------------------------------------------

def test_core_modules_never_print_or_ask():
    found = [f"{name}:{node.lineno}" for name, tree in modules().items()
             if not name.startswith("gui/") and name != "__main__.py"
             for node in calls(tree)
             if isinstance(node.func, ast.Name) and node.func.id in {"print", "input"}]
    assert not found, f"print() or input() outside the front end: {found}"


def test_garbage_is_collected_only_by_the_collector():
    # docs/architecture.md#gui: collecting off the UI thread destroys Qt objects
    # on the wrong thread.
    found = [f"{name}:{node.lineno}" for name, tree in modules().items()
             if name != "gui/collector.py" for node in calls(tree)
             if attribute_call(node, "gc") is not None]
    assert not found, f"gc called outside gui/collector.py: {found}"


# --- GUI --------------------------------------------------------------------------

# docs/architecture.md, GUI: MainWindow keeps the chrome, the tabs and the
# refresh timer; each tab is its own module. This ceiling only goes down.
MAIN_WINDOW_LINES = 225


def test_main_window_does_not_grow():
    lines = len((PBM / "gui" / "main_window.py").read_text(encoding="utf-8").splitlines())
    assert lines <= MAIN_WINDOW_LINES, \
        f"gui/main_window.py has {lines} lines (ceiling {MAIN_WINDOW_LINES}): move a tab's " \
        "work into its own module"


# Calls that read files or run commands. The window makes none itself: they
# happen in the core modules it hands to tasks.Background.
IO_CALLS = {"open", "read_text", "read_bytes", "scandir", "listdir", "stat", "exists", "is_file",
            "is_dir", "iterdir", "glob", "rglob", "readlink"}

# (module, call): (how many, why it's fine on the UI thread)
GUI_IO: dict = {}


def test_the_window_reads_nothing_itself():
    found: Counter = Counter()
    for name, tree in modules().items():
        if not name.startswith("gui/"):
            continue
        for node in calls(tree):
            what = node.func.id if isinstance(node.func, ast.Name) else attribute_call(node)
            if what in IO_CALLS or runs_command(node) or subprocess_call(node):
                found[(name, what)] += 1
    check_allowed(found, GUI_IO, "file reads or commands in the window (use tasks.Background)")


def test_backup_creation_is_exclusive_and_confined_to_the_reserved_folder():
    tree = modules()['settings.py']
    creation = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == 'create_backup')
    opens = [node for node in calls(creation) if attribute_call(node) == 'open']
    assert len(opens) == 1
    assert ast.unparse(opens[0].func) == 'backup.settings.open'
    assert open_mode(opens[0]) == 'xb'  # exclusive: an existing file is never replaced
    folders = [node for node in calls(creation) if attribute_call(node) == 'mkdir']
    assert len(folders) == 2
    reserved = next(node for node in folders
                    if ast.unparse(node.func) == 'backup.settings.parent.mkdir')
    assert not reserved.args and not reserved.keywords  # fails when the id already exists
    assert not any(attribute_call(node) in {'unlink', 'rmdir', 'replace', 'rename'}
                   for node in calls(creation))


# Phase 10, approved 2026-11-15: controls.stop alone sends SIGTERM to the
# script's active-record PID, after launchd, active and ps identity checks.
# active.read's existing os.kill(pid, 0) is a read-only liveness probe.
SIGNALS = {
    ("active.py", "os.kill"): (1, "active.read: signal zero only, liveness probe"),
    ("controls.py", "sender"): (1, "controls.stop: verified active script SIGTERM only"),
}


def test_process_signals_are_confined_and_recorded():
    found: Counter = Counter()
    for name, tree in modules().items():
        for node in calls(tree):
            function = ast.unparse(node.func)
            if function in {"os.kill", "os.killpg", "signal.pthread_kill", "sender"}:
                found[(name, function)] += 1
                assert len(node.args) == 2
                if name == "active.py":
                    assert ast.unparse(node.args[1]) == "0"
                else:
                    assert name == "controls.py"
                    assert ast.unparse(node.args[0]) == "checked.record.pid"
                    assert ast.unparse(node.args[1]) == "signal.SIGTERM"
        assert not any(node.value == "kill" for node in strings(tree)), \
            "never launchctl kill or a shell kill command"
    check_allowed(found, SIGNALS, "process signals")
    stop = next(node for node in modules()["controls.py"].body
                if isinstance(node, ast.FunctionDef) and node.name == "stop")
    assert any(isinstance(node.func, ast.Name) and node.func.id == "sender"
               for node in calls(stop))
