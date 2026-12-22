#!/bin/bash

set -o pipefail

# No built-in export folder (Phase 14): each backup's settings name theirs
# (destination=), and a backup without one stops, as for a missing folder.
DEST=
STATE_DIR="$HOME/Library/Application Support/Bilby Backup"
DB="$STATE_DIR/export.db"
LOG_DIR="$HOME/Library/Logs/Bilby Backup"
SUCCESS_FILE="$STATE_DIR/last-successful-backup"
SETTINGS_FILE="$STATE_DIR/backup-settings"
UNAVAILABLE_FILE="$STATE_DIR/destination-unavailable"
RUN_NOW_FILE="$STATE_DIR/run-now"
# Each finished failed run adds its start time here. After the first attempt
# and FAILED_RETRIES retries fail in a period, scheduled checks wait for the
# next period; Run Backup Now still runs (agreed with the user 2026-11-17).
FAILED_FILE="$STATE_DIR/failed-attempts"
FAILED_RETRIES=3
BACKUPS_DIR="$STATE_DIR/backups"
ACTIVE_FILE="$STATE_DIR/active"
# Each run's per-file report sits beside its log: backup-<time>.csv (Phase 9).
REPORT_EXTENSION=csv
# Folder backups need GNU rsync 3: the app's own (first on the job's PATH,
# Phase 14), else Homebrew's. Never macOS's /usr/bin/rsync (openrsync), which
# lacks options the mirror uses.
FOLDER_RSYNC=$(command -v rsync)
case "$FOLDER_RSYNC" in
    */Contents/Resources/bin/rsync|/opt/homebrew/bin/rsync) ;;
    *) FOLDER_RSYNC=/opt/homebrew/bin/rsync ;;
esac
FOLDER_RSYNC=${PBM_FOLDER_RSYNC:-$FOLDER_RSYNC}

mkdir -p "$LOG_DIR" "$STATE_DIR"

# Freeze the pass start once for request expiry, including long queued waits.
PASS_SECONDS=$(date +%s)
rm -f "$ACTIVE_FILE" || exit 1

# Each turn and long command has its own process group. TERM goes to this
# script (the active record's $$), then its current turn, never to lockf.
set -m
TURN_PID=
stop_pass() {
    local SIGNAL=${1:-TERM} CODE=143
    [ "$SIGNAL" = TERM ] || CODE=1
    trap '' TERM INT HUP
    if [ -n "$TURN_PID" ]; then
        kill "-$SIGNAL" "$TURN_PID" 2> /dev/null
        wait "$TURN_PID" 2> /dev/null
    fi
    exit "$CODE"
}
trap stop_pass TERM
trap 'stop_pass INT' INT
trap 'stop_pass HUP' HUP

# The destination as the settings may set it: an absolute folder path, written
# plainly (pbm.settings.destination_problem checks the same).
destination_ok() {
    case "$1" in
        /|*/|*//*|*/./*|*/../*|*/.|*/..|*[[:cntrl:]]*) return 1 ;;
        /*) return 0 ;;
    esac
    return 1
}

# One album name ("Folder/Album" inside a folder), kept once in the order first seen.
add_album() {
    local EXISTING
    for EXISTING in ${ALBUMS[@]+"${ALBUMS[@]}"}; do [ "$EXISTING" = "$1" ] && return; done
    ALBUMS+=("$1")
}

read_settings() {
local LC_ALL=en_US.UTF-8
NAME="iCloud Drive"
ENABLED=yes
REMOVED=no
VOLUME_UUID=
KIND=photos
SOURCE=
SOURCE_UUID=
DESTINATION_SET=no
SKIP_SHARED_ALBUMS=yes
MISSING_IS_FAILURE=yes
FREQUENCY=daily
WEEKDAY=sun
START_HOUR=0
KEEP_REMOVED=yes
# The removal stop's share of the mirror, used only with keep_removed=no.
REMOVAL_STOP=10
PAUSED_UNTIL=
# Phase 9: what's included and the sidecar metadata. The defaults are the
# behaviour before Phase 9. Albums: none means the whole library. (Not
# --folder: osxphotos applies --album and --folder in turn, so together a
# photo would need to match both.)
RAW_PAIRS=both
LIVE_VIDEOS=yes
BURSTS=all
EDITED=both
XMP_SIDECAR=yes
ALBUM_KEYWORDS=yes
PERSON_KEYWORDS=yes
CLEANUP=no
ALBUMS=()
# Warnings wait until there's a log: a skipped check writes nothing.
WARNINGS=()
if [ -e "$SETTINGS_FILE" ]; then
    if [ -f "$SETTINGS_FILE" ] && [ -r "$SETTINGS_FILE" ]; then
        NUMBER=0
        while IFS= read -r LINE || [ -n "$LINE" ]; do
            NUMBER=$((NUMBER + 1))
            LINE=${LINE%$'\r'}
            case "$LINE" in
                ''|\#*) continue ;;
                kind=photos|kind=folder) KIND=${LINE#kind=} ;;
                kind=*) KIND=invalid ;;
                source=*)
                    if destination_ok "${LINE#source=}"; then SOURCE=${LINE#source=}; fi ;;
                source_uuid=*)
                    VALUE=${LINE#source_uuid=}
                    if [ "${#VALUE}" -le 80 ]; then
                        case "$VALUE" in *[!a-zA-Z0-9-]*) ;; *) SOURCE_UUID=$VALUE ;; esac
                    fi ;;
                skip_shared_albums=yes) SKIP_SHARED_ALBUMS=yes ;;
                skip_shared_albums=no) SKIP_SHARED_ALBUMS=no ;;
                missing_is_failure=yes) MISSING_IS_FAILURE=yes ;;
                missing_is_failure=no) MISSING_IS_FAILURE=no ;;
                frequency=daily|frequency=weekly) FREQUENCY=${LINE#*=} ;;
                weekday=mon|weekday=tue|weekday=wed|weekday=thu|weekday=fri|weekday=sat|weekday=sun)
                    WEEKDAY=${LINE#*=} ;;
                start_hour=[0-9]|start_hour=1[0-9]|start_hour=2[0-3]) START_HOUR=${LINE#*=} ;;
                keep_removed=yes|keep_removed=no) KEEP_REMOVED=${LINE#*=} ;;
                removal_stop=5|removal_stop=[1-9][05]|removal_stop=never) REMOVAL_STOP=${LINE#*=} ;;
                paused_until=resume) PAUSED_UNTIL=resume ;;
                paused_until=*)
                    VALUE=${LINE#*=}
                    # Strict local minute, round-tripped so impossible dates
                    # and shell text are ignored, never evaluated. Validate
                    # the calendar in UTC so a local DST gap remains valid
                    # wall-clock data, as in the Python reader.
                    if [[ "$VALUE" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}\ [0-9]{2}:[0-9]{2}$ ]] &&
                       [[ "$VALUE" != 0000-* ]] &&
                       [ "$(TZ=UTC0 date -j -f '%Y-%m-%d %H:%M' "$VALUE" '+%Y-%m-%d %H:%M' 2> /dev/null)" = "$VALUE" ]; then
                        PAUSED_UNTIL=$VALUE
                    else
                        WARNINGS+=("WARNING: Ignoring backup setting on line $NUMBER: unknown key or bad value")
                    fi ;;
                raw_pairs=both|raw_pairs=raw|raw_pairs=jpeg) RAW_PAIRS=${LINE#*=} ;;
                bursts=all|bursts=selected) BURSTS=${LINE#*=} ;;
                edited=both|edited=original|edited=edited) EDITED=${LINE#*=} ;;
                live_videos=yes|live_videos=no) LIVE_VIDEOS=${LINE#*=} ;;
                xmp_sidecar=yes|xmp_sidecar=no) XMP_SIDECAR=${LINE#*=} ;;
                album_keywords=yes|album_keywords=no) ALBUM_KEYWORDS=${LINE#*=} ;;
                person_keywords=yes|person_keywords=no) PERSON_KEYWORDS=${LINE#*=} ;;
                cleanup=yes|cleanup=no) CLEANUP=${LINE#*=} ;;
                album=*)
                    VALUE=${LINE#*=}
                    if [ -n "${VALUE//[[:space:]]/}" ] && [ "${#VALUE}" -le 255 ] &&
                       [[ "$VALUE" != *[[:cntrl:]]* ]]; then
                        add_album "$VALUE"
                    else
                        WARNINGS+=("WARNING: Ignoring backup setting on line $NUMBER: unknown key or bad value")
                    fi ;;
                enabled=yes|enabled=no) ENABLED=${LINE#*=} ;;
                removed=yes|removed=no) REMOVED=${LINE#*=} ;;
                name=*)
                    VALUE=${LINE#*=}
                    if [ -n "${VALUE// /}" ] && [ "${#VALUE}" -le 60 ] &&
                       [[ "$VALUE" != *[[:cntrl:]]* ]]; then
                        NAME=$VALUE
                    else
                        WARNINGS+=("WARNING: Ignoring backup setting on line $NUMBER: unknown key or bad value")
                    fi ;;
                volume_uuid=*)
                    VALUE=${LINE#*=}
                    if [ "${#VALUE}" -le 80 ] && [[ "$VALUE" != *[!a-zA-Z0-9-]* ]]; then
                        VOLUME_UUID=$VALUE
                    else
                        WARNINGS+=("WARNING: Ignoring backup setting on line $NUMBER: unknown key or bad value")
                    fi ;;
                destination=*)
                    if destination_ok "${LINE#destination=}"; then
                        DEST=${LINE#destination=}
                        DESTINATION_SET=yes
                    else
                        WARNINGS+=("WARNING: Ignoring backup setting on line $NUMBER: unknown key or bad value")
                    fi ;;
                *) WARNINGS+=("WARNING: Ignoring backup setting on line $NUMBER: unknown key or bad value") ;;
            esac
        done < "$SETTINGS_FILE"
    else
        WARNINGS+=("WARNING: Backup settings could not be read; using defaults")
    fi
fi

}

# Read requests as bounded data. The lower bound uses the pass start, so
# a request queued behind a long export remains valid throughout this pass.
read_request() {
    RUN_AGAIN=no
    ALLOW_REMOVALS=no
    REQUEST_REMOVALS=no
    REQUEST_KEEP_REMOVED=
    REQUESTED_AT=
    REQUEST_SECONDS=
    REQUEST_KIND=
    REQUEST_BACKUP=
    REQUEST=
    if [ -f "$RUN_NOW_FILE" ] && [ ! -L "$RUN_NOW_FILE" ]; then
        REQUEST=$(head -c 512 "$RUN_NOW_FILE" 2> /dev/null)
    fi
    while IFS= read -r LINE || [ -n "$LINE" ]; do
        case "$LINE" in
            kind=run-again) REQUEST_KIND=run-again ;;
            kind=*) REQUEST_KIND= ;;
            requested=*) REQUEST_SECONDS=${LINE#requested=} ;;
            backup=*) REQUEST_BACKUP=${LINE#backup=} ;;
            allow_removals=*) REQUEST_REMOVALS=${LINE#allow_removals=} ;;
            keep_removed=yes|keep_removed=no) REQUEST_KEEP_REMOVED=${LINE#keep_removed=} ;;
        esac
    done <<< "$REQUEST"
    case "$REQUEST_SECONDS" in
        ''|*[!0-9]*) REQUEST_SECONDS= ;;
        *) while [ "${REQUEST_SECONDS#0}" != "$REQUEST_SECONDS" ]; do
               REQUEST_SECONDS=${REQUEST_SECONDS#0}
           done ;;
    esac
    # Old requests without backup= still target main only.
    [ -n "$REQUEST_BACKUP" ] || REQUEST_BACKUP=main
    if [ "$REQUEST_KIND" = run-again ] && [ "$REQUEST_BACKUP" = "$ID" ] &&
       [ -n "$REQUEST_SECONDS" ] && [ "${#REQUEST_SECONDS}" -le 12 ] &&
       [ "$REQUEST_SECONDS" -ge $((PASS_SECONDS - 900)) ] &&
       [ "$REQUEST_SECONDS" -le $(( $(date +%s) + 60 )) ]; then
        REQUESTED_AT=$(date -r "$REQUEST_SECONDS" '+%Y-%m-%d %H:%M:%S')
        RUN_AGAIN=yes
        [ "$REQUEST_REMOVALS" != yes ] || ALLOW_REMOVALS=yes
    fi
}

# On, or off with a valid request (after read_request): a backup that's off
# runs only for a Run Backup Now request, once, never on its schedule (Phase
# 9c). Removed is checked apart.
wanted() {
    [ "$ENABLED" = yes ] || [ "$RUN_AGAIN" = yes ]
}

# Reset every path for a turn; no settings or early exit leaks to another.
paths() {
    ID=$1
    DEST=$MAIN_DEST
    if [ "$ID" = main ]; then
        STATE_DIR=$MAIN_STATE
        LOG_DIR=$MAIN_LOGS
    else
        STATE_DIR="$BACKUPS_DIR/$ID"
        LOG_DIR="$MAIN_LOGS/$ID"
    fi
    DB="$STATE_DIR/export.db"
    SUCCESS_FILE="$STATE_DIR/last-successful-backup"
    SETTINGS_FILE="$STATE_DIR/backup-settings"
    UNAVAILABLE_FILE="$STATE_DIR/destination-unavailable"
    RUN_NOW_FILE="$STATE_DIR/run-now"
    FAILED_FILE="$STATE_DIR/failed-attempts"
}

# Failed attempts that started in this period (after PERIOD is set): only
# well-formed whole lines, from the first 20, as pbm.marker.failures reads them.
failed_attempts() {
    local LINE COUNT=0
    if [ -f "$FAILED_FILE" ] && [ ! -L "$FAILED_FILE" ] && [ -r "$FAILED_FILE" ]; then
        while IFS= read -r LINE; do
            case "$LINE" in
                [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]\ [0-9][0-9]:[0-9][0-9])
                    [[ "$LINE" < "$PERIOD" ]] || COUNT=$((COUNT + 1)) ;;
            esac
        done < <(head -n 20 "$FAILED_FILE")
    fi
    echo "$COUNT"
}

# After a finished failure: keep this period's earlier attempts and add this
# run's start, through a private sibling. Never changes the run's result.
record_failure() {
    local LINE TEMP
    TEMP=$(mktemp "$FAILED_FILE.XXXXXX") || return 0
    {
        if [ -f "$FAILED_FILE" ] && [ ! -L "$FAILED_FILE" ] && [ -r "$FAILED_FILE" ]; then
            head -n 20 "$FAILED_FILE" | while IFS= read -r LINE; do
                case "$LINE" in
                    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]\ [0-9][0-9]:[0-9][0-9])
                        [[ "$LINE" < "$PERIOD" ]] || echo "$LINE" ;;
                esac
            done
        fi
        echo "$STARTED"
    } > "$TEMP" && mv -f "$TEMP" "$FAILED_FILE" && return 0
    rm -f "$TEMP"
    echo "WARNING: Could not record a failed attempt for backup $ID" >&2
}

volume_uuid() (
    set +m # diskutil stays in this helper's process group for Stop
    OUTPUT=$(mktemp -t bilby-backup-volume) || exit 1
    trap 'rm -f "$OUTPUT"' EXIT
    # diskutil answers only for a disk or mount point, never a folder inside
    # it ("Could not find disk"), so ask for the device holding the folder.
    DEVICE=$(/usr/bin/stat -L -f %Sd "${1:-$DEST}" 2> /dev/null) || exit 1
    case "$DEVICE" in disk[0-9]*) ;; *) exit 1 ;; esac
    "$DISKUTIL" info -plist "$DEVICE" > "$OUTPUT" 2> /dev/null &
    PID=$!
    TICKS=0
    while kill -0 "$PID" 2> /dev/null; do
        if [ "$TICKS" -ge 100 ]; then
            kill "$PID" 2> /dev/null
            wait "$PID" 2> /dev/null
            exit 1
        fi
        sleep 0.1
        TICKS=$((TICKS + 1))
    done
    wait "$PID" || exit 1
    /usr/bin/plutil -extract VolumeUUID raw -o - "$OUTPUT" 2> /dev/null
)

# Stop all members, including caffeinate's osxphotos child and helpers.
# An unresponsive command gets three seconds, then KILL as a last resort.
end_child() {
    [ -n "$CHILD_PID" ] || return 0
    kill -TERM -- "-$CHILD_PID" 2> /dev/null
    local TICKS=0
    while kill -0 -- "-$CHILD_PID" 2> /dev/null && [ "$TICKS" -lt 30 ]; do
        sleep 0.1
        TICKS=$((TICKS + 1))
    done
    if kill -0 -- "-$CHILD_PID" 2> /dev/null; then
        kill -KILL -- "-$CHILD_PID" 2> /dev/null
    fi
    wait "$CHILD_PID" 2> /dev/null
    CHILD_PID=
}

# Hold a TERM arriving between fork and $! until the child is recorded.
# Otherwise even a tiny spawn/assignment window could leave an orphan.
start_child() {
    STOP_PENDING=no
    trap 'STOP_PENDING=yes' TERM
    "$@" &
    CHILD_PID=$!
    trap stop_turn TERM
    [ "$STOP_PENDING" != yes ] || stop_turn
}

# Background + wait lets Bash run its trap immediately, even when the
# command is waiting for Photos or iCloud. Job control isolates its group.
run_wait() {
    start_child "$@"
    wait "$CHILD_PID"
    local CODE=$?
    CHILD_PID=
    return "$CODE"
}

choose_log() {
    local LOG_SECONDS
    LOG="$LOG_DIR/backup-$(date +%Y-%m-%d_%H-%M-%S).log"
    LOG_SECONDS=$(date +%s)
    # A list left after its log was removed must never belong to a new run.
    while [ -e "$LOG" ] || [ -L "$LOG" ] ||
          [ -e "${LOG%.log}.cleanup" ] || [ -L "${LOG%.log}.cleanup" ]; do
        LOG_SECONDS=$((LOG_SECONDS + 1))
        LOG="$LOG_DIR/backup-$(date -r "$LOG_SECONDS" +%Y-%m-%d_%H-%M-%S).log"
    done
}

# Once this run's log has started: compress this backup's reports left
# uncompressed by a stopped or interrupted run (they then count towards the
# newest $KEEP_REPORTS), and remove its logs from more than $KEEP_LOG_DAYS days
# before this run's start, always keeping its newest $KEEP_LOGS and this run's
# (agreed with the user 2026-11-30). Only files named as the script names them,
# in this backup's own folder; a problem is a warning, never a failed run.
KEEP_LOGS=30
KEEP_LOG_DAYS=90
STAMP='[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]_[0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
tidy_logs() {
    local OLD CUTOFF NAME SURPLUS INDEX COMPRESSED=0 REMOVED_LOGS=0
    local LOGS=()
    for OLD in "$LOG_DIR"/backup-$STAMP.cleanup.partial; do
        [ -e "$OLD" ] || [ -L "$OLD" ] || continue
        rm -f -- "$OLD" || echo "WARNING: Could not remove a partial clean-up list: $OLD" >> "$LOG"
    done
    for OLD in "$LOG_DIR"/backup-$STAMP.$REPORT_EXTENSION; do
        [ -f "$OLD" ] && [ ! -L "$OLD" ] && [ ! -e "$OLD.gz" ] && [ ! -L "$OLD.gz" ] || continue
        if run_wait /usr/bin/gzip -f -- "$OLD" 2>> "$LOG"; then
            COMPRESSED=$((COMPRESSED + 1))
        else
            echo "WARNING: Could not compress a leftover report: $OLD" >> "$LOG"
        fi
    done
    CUTOFF=$(date -j -v-"$KEEP_LOG_DAYS"d -f '%Y-%m-%d %H:%M:%S' "$STARTED:00" +%Y-%m-%d_%H-%M-%S) || CUTOFF=
    for OLD in "$LOG_DIR"/backup-$STAMP.log; do
        [ -f "$OLD" ] && [ ! -L "$OLD" ] && LOGS+=("$OLD")
    done
    # Names sort by time; the glob lists them oldest first.
    SURPLUS=$(( ${#LOGS[@]} - KEEP_LOGS ))
    INDEX=0
    while [ -n "$CUTOFF" ] && [ "$INDEX" -lt "$SURPLUS" ]; do
        OLD=${LOGS[$INDEX]}
        NAME=${OLD##*/backup-}
        [[ "${NAME%.log}" < "$CUTOFF" ]] || break
        if [ "$OLD" != "$LOG" ]; then
            if rm -f -- "$OLD"; then
                REMOVED_LOGS=$((REMOVED_LOGS + 1))
                rm -f -- "${OLD%.log}.cleanup" ||
                    echo "WARNING: Could not remove the old clean-up list for $OLD" >> "$LOG"
            else
                echo "WARNING: Could not remove an old log: $OLD" >> "$LOG"
            fi
        fi
        INDEX=$((INDEX + 1))
    done
    if [ "$COMPRESSED" -gt 0 ] || [ "$REMOVED_LOGS" -gt 0 ]; then
        echo "Tidied: $COMPRESSED leftover reports compressed, $REMOVED_LOGS logs from before ${CUTOFF%_*} removed" >> "$LOG"
    fi
}

# The last pass's Processed: summary, or nothing if that pass printed none.
final_summary() {
    awk '/^Retrying after downloading / {line=""}
         /^Processed:/ {line=$0} END {print line}' "$LOG"
}

check_cleanup_list() {
    [ "$CLEANUP" = yes ] || return 0
    local SUMMARY_LINE
    CLEANUP_DISCARD=
    SUMMARY_LINE=$(final_summary)
    if [ "$RESULT" -ne 0 ]; then
        CLEANUP_DISCARD="the export failed"
    elif ! grep -Eq '^Processed: [1-9][0-9]* photos?([ ,]|$)' <<< "$SUMMARY_LINE"; then
        CLEANUP_DISCARD="no positive photo count in the export summary"
    elif ! grep -Eq '(^|[ ,])error: 0([ ,]|$)' <<< "$SUMMARY_LINE"; then
        CLEANUP_DISCARD="the export summary does not report zero errors"
    elif grep -Fq 'Error running command' "$LOG"; then
        CLEANUP_DISCARD="a clean-up command failed"
    elif [ "$CLEANUP_LIST_READY" != yes ] || [ -L "$PBM_CLEANUP_LIST" ] ||
         [ ! -f "$PBM_CLEANUP_LIST" ]; then
        CLEANUP_DISCARD="the list is unavailable"
    elif ! CLEANUP_COUNT=$(LC_ALL=C tr -cd '\000' < "$PBM_CLEANUP_LIST" | wc -c); then
        CLEANUP_DISCARD="could not count the paths"
    fi
}

# Publish only once the run has finished. An interruption before the
# finished line can leave at most a partial list.
finish_cleanup_list() {
    [ "$CLEANUP" = yes ] || return 0
    local LIST="${LOG%.log}.cleanup"
    if [ -z "$CLEANUP_DISCARD" ]; then
        if [ ! -e "$LIST" ] && [ ! -L "$LIST" ] && mv -f -- "$PBM_CLEANUP_LIST" "$LIST"; then
            echo "Clean-up list: $((CLEANUP_COUNT)) files" >> "$LOG"
            return 0
        fi
        CLEANUP_DISCARD="could not publish the list"
    fi
    rm -f -- "$PBM_CLEANUP_LIST" ||
        echo "WARNING: Could not remove the partial clean-up list" >> "$LOG"
    echo "Clean-up list discarded: $CLEANUP_DISCARD" >> "$LOG"
}

# Read-only, metadata-only checks. Python 3 is provided by the Command Line
# Tools already required to build the app; no extra installed helper or state.
folder_inventory() {
    /usr/bin/python3 - "$SOURCE" "$DEST" "$MAIN_DEST" "$MAIN_STATE" "$BACKUPS_DIR" "$REMOVED_RUN" "$MAIN_LOGS" <<'PY'
import os
import re
import shutil
import stat
import subprocess
import sys
import time

source, destination, main_default, main_state, backups, archive, main_logs = sys.argv[1:]
skip = {'.DS_Store', '.Spotlight-V100', '.fseventsd', '.Trashes', '.TemporaryItems', '.DocumentRevisions-V100'}
deadline = time.monotonic() + 60

def overlap(a, b):
    a, b = os.path.realpath(a), os.path.realpath(b)
    return a == b or a.startswith(b.rstrip('/') + '/') or b.startswith(a.rstrip('/') + '/')

def inside(outer, inner):
    outer, inner = os.path.realpath(outer), os.path.realpath(inner)
    return inner != outer and inner.startswith(outer.rstrip('/') + '/')

def destination_from(path, default=None):
    # (destination, kind); a missing kind is a Photos backup, as in the settings.
    kind = 'photos'
    if not os.path.lexists(path):
        return default, kind
    if os.path.islink(path) or not stat.S_ISREG(os.stat(path).st_mode):
        raise OSError('A backup settings file is not a regular file')
    with open(path, encoding='utf-8', errors='replace') as stream:
        for line in stream:
            line = line.rstrip('\r\n')
            if line.startswith('destination=/'):
                default = line.partition('=')[2]
            elif line.startswith('kind='):
                kind = line.partition('=')[2]
    return default, kind

def inventory(path):
    count = size = 0
    pending = [path]
    while pending:
        if time.monotonic() > deadline:
            raise OSError('Counting the folder took too long; check the drive and try again')
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.name in skip:
                    continue
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(entry.path)
                else:
                    count += 1
                    size += info.st_size
    return count, size

try:
    if not source or os.path.basename(source).casefold() == 'removed':
        raise OSError('Choose a source folder with a name other than Removed')
    if overlap(source, main_state) or overlap(source, main_logs):
        raise OSError('The source overlaps the backup state or logs folder')
    # This backup's own destination always counts, as a folder's.
    destinations = [(destination, 'folder'), destination_from(os.path.join(main_state, 'backup-settings'), main_default)]
    if os.path.isdir(backups):
        with os.scandir(backups) as entries:
            for entry in entries:
                if re.fullmatch('[a-z0-9]+', entry.name) and entry.is_dir(follow_symlinks=False):
                    found = destination_from(os.path.join(entry.path, 'backup-settings'))
                    if found[0]:
                        destinations.append(found)
    # A source may contain a Photos export folder (agreed 2026-12-02): this copy only
    # reads it and runs never overlap. Never a folder backup's destination (copy loops).
    if any(overlap(source, path) and not (kind == 'photos' and inside(source, path))
           for path, kind in destinations if path):
        raise OSError('Source and backup destinations must not overlap, including removed backups')
    mounts = subprocess.run(['/sbin/mount'], capture_output=True, text=True, timeout=10)
    if mounts.returncode:
        raise OSError('Could not identify the source volume')
    matching = []
    for line in mounts.stdout.splitlines():
        device, on, rest = line.partition(' on ')
        point, paren, options = rest.rpartition(' (')
        if on and paren and (os.path.realpath(source) + '/').startswith(point.rstrip('/') + '/'):
            matching.append((len(point), options.rstrip(')').split(', ')))
    if not matching:
        raise OSError('Could not identify the source volume')
    options = max(matching)[1]
    if 'local' not in options or options[0] in ('smbfs', 'afpfs', 'nfs', 'webdav', 'cifs'):
        raise OSError('Network shares cannot be folder backup sources')
    mirror = os.path.join(destination, os.path.basename(source))
    if os.path.islink(mirror) or os.path.islink(os.path.join(destination, 'Removed')):
        raise OSError('The mirror and Removed folder must not be symbolic links')
    if archive and os.path.lexists(archive):
        print('Folder warning: An archive already exists for this minute; try again next minute')
        sys.exit(2)
    count, size = inventory(source)
    mirrored, _ = inventory(mirror) if os.path.isdir(mirror) else (0, 0)
    if mirrored == 0 and '/Library/Mobile Documents/com~apple~CloudDocs/' in os.path.realpath(destination) + '/' and shutil.disk_usage(destination).free < size:
        raise OSError('Not enough free space on this Mac for the first iCloud copy')
    print('Folder inventory: source={} mirror={} bytes={}'.format(count, mirrored, size))
except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
    print('ERROR: Folder checks failed: {}'.format(exc))
    sys.exit(1)
PY
}

copy_folder() {
    local RESULT COUNTS SOURCE_COUNT MIRROR_COUNT SOURCE_BYTES REMOVALS TRANSFERS
    local MIRROR="$DEST/${SOURCE##*/}"
    local REMOVED_RUN=
    # STARTED is YYYY-MM-DD HH:MM, the agreed archive name is YYYY-MM-DD HH-MM.
    if [ "$KEEP_REMOVED" = yes ]; then
        REMOVED_RUN="$DEST/Removed/${STARTED/:/-}"
    fi
    run_wait folder_inventory >> "$LOG" 2>&1
    RESULT=$?
    if [ "$RESULT" -ne 0 ]; then
        [ "$RESULT" -ne 2 ] || RESULT=0
        echo "Backup finished: $(date), exit code: $RESULT" >> "$LOG"
        return "$RESULT"
    fi
    COUNTS=$(sed -n 's/^Folder inventory: source=\([0-9]*\) mirror=\([0-9]*\) bytes=\([0-9]*\)$/\1 \2 \3/p' "$LOG" | tail -n 1)
    read -r SOURCE_COUNT MIRROR_COUNT SOURCE_BYTES <<< "$COUNTS"
    if [ -z "$SOURCE_COUNT" ] || [ ! -x "$FOLDER_RSYNC" ]; then
        echo "ERROR: rsync isn't there for folder backups: reinstall Bilby Backup" >> "$LOG"
        echo "Backup finished: $(date), exit code: 1" >> "$LOG"
        return 1
    fi
    local ARGS=(-a --acls --xattrs --whole-file)
    [ "$KEEP_REMOVED" != yes ] || ARGS+=(--backup)
    ARGS+=(--delete)
    [ "$KEEP_REMOVED" != yes ] || ARGS+=("--backup-dir=$REMOVED_RUN")
    ARGS+=(--itemize-changes --stats '--out-format=PBM_FILE|%i|%l|%n%L' --outbuf=L)
    local SKIP
    for SKIP in .DS_Store .Spotlight-V100 .fseventsd .Trashes .TemporaryItems .DocumentRevisions-V100; do
        ARGS+=("--exclude=$SKIP")
    done
    echo "Folder preview started" >> "$LOG"
    if [ "$KEEP_REMOVED" = no ]; then
        echo "Folder mode: exact mirror (deleted and replaced files are not kept)" >> "$LOG"
    fi
    run_wait /usr/bin/caffeinate -i "$FOLDER_RSYNC" "${ARGS[@]}" --dry-run "$SOURCE/" "$MIRROR/" >> "$LOG" 2>&1
    RESULT=$?
    if [ "$RESULT" -ne 0 ]; then
        echo "Backup finished: $(date), exit code: $RESULT" >> "$LOG"
        return "$RESULT"
    fi
    REMOVALS=$(awk '/^PBM_FILE\|\*deleting/ {sub(/^[^|]*\|[^|]*\|[^|]*\|/, ""); if ($0 !~ /\/$/) n++} END {print n+0}' "$LOG")
    TRANSFERS=$(sed -n 's/^Number of regular files transferred: //p' "$LOG" | tail -n 1 | tr -d ',')
    case "$TRANSFERS" in
        ''|*[!0-9]*)
            echo "ERROR: Folder preview summary not found" >> "$LOG"
            echo "Backup finished: $(date), exit code: 1" >> "$LOG"
            return 1 ;;
    esac
    # The override was confirmed for one retention mode; the settings are read
    # only now, so a request confirmed with another mode (or none) is ignored.
    if [ "$ALLOW_REMOVALS" = yes ] && [ "$REQUEST_KEEP_REMOVED" != "$KEEP_REMOVED" ]; then
        echo "Allowed removals ignored: confirmed with keep_removed=${REQUEST_KEEP_REMOVED:-unknown}, now keep_removed=$KEEP_REMOVED" >> "$LOG"
        ALLOW_REMOVALS=no
    fi
    echo "Folder preview: removals=$REMOVALS mirror=$MIRROR_COUNT source=$SOURCE_COUNT transfers=${TRANSFERS:-0}" >> "$LOG"
    # Only an exact mirror stops (user, 2026-12-22): with keep_removed=yes the
    # deleted files go into Removed, so nothing is lost. REMOVAL_STOP=never
    # never stops, not even for an empty source.
    if [ "$ALLOW_REMOVALS" != yes ] && [ "$KEEP_REMOVED" = no ] &&
       [ "$REMOVAL_STOP" != never ] && [ "$MIRROR_COUNT" -gt 0 ] &&
       { [ "$SOURCE_COUNT" -eq 0 ] ||
         [ "$((REMOVALS * 100))" -gt "$((MIRROR_COUNT * REMOVAL_STOP))" ]; }; then
        echo "Folder brake: removals=$REMOVALS mirror=$MIRROR_COUNT limit=$REMOVAL_STOP" >> "$LOG"
        # Logged at most once a day, like an unavailable folder: later
        # scheduled checks today stay quiet; Run Backup Now previews again.
        echo "$NOW_DAY brake" > "$UNAVAILABLE_FILE"
        echo "Backup finished: $(date), exit code: 0" >> "$LOG"
        return 0
    fi
    [ "$ALLOW_REMOVALS" != yes ] || echo "Allowed removals: this requested run only" >> "$LOG"
    echo "Folder copy started" >> "$LOG"
    run_wait /usr/bin/caffeinate -i "$FOLDER_RSYNC" "${ARGS[@]}" --progress "$SOURCE/" "$MIRROR/" >> "$LOG" 2>&1
    RESULT=$?
    if [ "$RESULT" -eq 0 ] && ! awk '/^Folder copy started$/ {copy=1; next} copy && /^Number of regular files transferred: [0-9,]+$/ {found=1} END {exit !found}' "$LOG"; then
        echo "ERROR: Folder copy summary not found" >> "$LOG"
        RESULT=1
    fi
    COUNTS=$(awk -F'|' '/^Folder copy started$/ {copy=1; next} copy && /^PBM_FILE\|[><c][fL]/ {if (substr($2,3,1)=="+") added++; else updated++} END {print added+0, updated+0}' "$LOG")
    local COPIED UPDATED SKIPPED DELETED
    read -r COPIED UPDATED <<< "$COUNTS"
    # What the copy deleted, not the preview's plan: the source can change between them.
    DELETED=$(awk '/^Folder copy started$/ {copy=1; next} copy && /^PBM_FILE\|\*deleting/ {sub(/^[^|]*\|[^|]*\|[^|]*\|/, ""); if ($0 !~ /\/$/) n++} END {print n+0}' "$LOG")
    SKIPPED=$((SOURCE_COUNT - COPIED - UPDATED))
    [ "$SKIPPED" -ge 0 ] || SKIPPED=0
    echo "Folder summary: copied=$COPIED updated=$UPDATED removed=$DELETED skipped=$SKIPPED error=$((RESULT != 0))" >> "$LOG"
    trap '' TERM INT HUP
    rm -f "$ACTIVE_FILE"
    echo "Backup finished: $(date), exit code: $RESULT" >> "$LOG"
    [ "$RESULT" -ne 0 ] || echo "$STARTED" > "$SUCCESS_FILE"
    return "$RESULT"
}

run_backup() {
    set -m
    paths "$1"
    CHILD_PID=
    LOG=
    DOWNLOAD_OUTPUT=
    VOLUME_OUTPUT=
    ACTIVE_TEMP=
    unset PBM_CLEANUP_LIST
    stop_turn() {
        trap '' TERM INT HUP
        end_child
        [ -z "$LOG" ] || echo "Backup stopped: $(date)" >> "$LOG"
        exit 143
    }
    cleanup() {
        rm -f "$ACTIVE_FILE"
        [ -z "$ACTIVE_TEMP" ] || rm -f "$ACTIVE_TEMP"
        [ -z "$VOLUME_OUTPUT" ] || rm -f "$VOLUME_OUTPUT"
        [ -z "$DOWNLOAD_OUTPUT" ] || [ "$DOWNLOAD_OUTPUT" = /dev/null ] || rm -f "$DOWNLOAD_OUTPUT"
    }
    trap cleanup EXIT
    trap stop_turn TERM
    trap 'end_child; exit 1' INT HUP
    # This turn's period, unavailable day and marker use its own start, just
    # as the single-backup body did. An earlier export may have taken days.
    read -r NOW_DAY NOW_HOUR NOW_WEEKDAY NOW_TIME <<< "$(date '+%Y-%m-%d %H %u %H:%M')"
    STARTED="$NOW_DAY $NOW_TIME"
    # Reject malformed extra settings before any read (a FIFO cannot block).
    if [ "$ID" != main ] && { [ ! -f "$SETTINGS_FILE" ] ||
       [ -L "$SETTINGS_FILE" ] || [ ! -r "$SETTINGS_FILE" ]; }; then
        echo "WARNING: Skipping backup $ID: settings could not be read" >&2
        exit 0
    fi
    read_settings
    if [ "$KIND" = invalid ] || { [ "$ID" = main ] && [ "$KIND" != photos ]; }; then
        echo "WARNING: Skipping backup $ID: invalid backup kind" >&2
        exit 0
    fi
    [ "$REMOVED" = yes ] && exit 0
    read_request
    if [ -e "$RUN_NOW_FILE" ] || [ -L "$RUN_NOW_FILE" ]; then
        rm -f "$RUN_NOW_FILE"
        if [ "$RUN_AGAIN" != yes ]; then
            WARNINGS+=("WARNING: Ignoring invalid or expired Run Backup Now request")
        fi
    fi
    # Off: only a requested turn runs (Phase 9c), never a scheduled one.
    wanted || exit 0
    if [ "$RUN_AGAIN" != yes ] && { [ "$PAUSED_UNTIL" = resume ] ||
       { [ -n "$PAUSED_UNTIL" ] && [[ "$STARTED" < "$PAUSED_UNTIL" ]]; }; }; then
        exit 0
    fi
    if [ "$ID" != main ] && [ "$DESTINATION_SET" != yes ]; then
        echo "WARNING: Skipping backup $ID: no valid export folder in settings" >&2
        exit 0
    fi
    mkdir -p "$LOG_DIR"
# The current period began at START_HOUR today (daily) or on WEEKDAY (weekly),
# or the one before if that's still ahead (pbm.settings.period_start).
BACK=0
if [ "$FREQUENCY" = weekly ]; then
    TARGET=1
    for DAY in mon tue wed thu fri sat sun; do
        [ "$DAY" = "$WEEKDAY" ] && break
        TARGET=$((TARGET + 1))
    done
    BACK=$(( (NOW_WEEKDAY - TARGET + 7) % 7 ))
fi
if [ "$BACK" -eq 0 ] && [ "$((10#$NOW_HOUR))" -lt "$START_HOUR" ]; then
    if [ "$FREQUENCY" = weekly ]; then BACK=7; else BACK=1; fi
fi
PERIOD="$(date -j -v-"$BACK"d -f %Y-%m-%d "$NOW_DAY" +%Y-%m-%d) $(printf %02d "$START_HOUR"):00"

# Skip when the last success started in this period. The marker is
# "YYYY-MM-DD HH:MM"; an older "YYYY-MM-DD" counts from that day's 00:00.
if [ "$RUN_AGAIN" != yes ] && [ -f "$SUCCESS_FILE" ]; then
    MARKER=$(head -n 1 "$SUCCESS_FILE")
    case "$MARKER" in
        [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) MARKER="$MARKER 00:00" ;;
        [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]\ [0-9][0-9]:[0-9][0-9]) ;;
        *) MARKER= ;;
    esac
    if [ -n "$MARKER" ] && [[ ! "$MARKER" < "$PERIOD" ]]; then
        exit 0
    fi
fi
# Retries used up this period: quiet until the next one or Run Backup Now.
if [ "$RUN_AGAIN" != yes ] && [ "$(failed_attempts)" -gt "$FAILED_RETRIES" ]; then
    exit 0
fi

SETTINGS_LINE="Settings: skip_shared_albums=$SKIP_SHARED_ALBUMS, missing_is_failure=$MISSING_IS_FAILURE, frequency=$FREQUENCY, weekday=$WEEKDAY, start_hour=$START_HOUR, raw_pairs=$RAW_PAIRS, live_videos=$LIVE_VIDEOS, bursts=$BURSTS, edited=$EDITED, xmp_sidecar=$XMP_SIDECAR, album_keywords=$ALBUM_KEYWORDS, person_keywords=$PERSON_KEYWORDS, cleanup=$CLEANUP, albums=${#ALBUMS[@]}"
[ -z "$PAUSED_UNTIL" ] || SETTINGS_LINE="$SETTINGS_LINE, paused_until=$PAUSED_UNTIL"
SETTINGS_LINE="$SETTINGS_LINE, destination=$DEST"
if [ "$KIND" = folder ]; then
    SETTINGS_LINE="Settings: kind=folder, source=$SOURCE, source_uuid=$SOURCE_UUID, frequency=$FREQUENCY, weekday=$WEEKDAY, start_hour=$START_HOUR, keep_removed=$KEEP_REMOVED, removal_stop=$REMOVAL_STOP"
    [ -z "$PAUSED_UNTIL" ] || SETTINGS_LINE="$SETTINGS_LINE, paused_until=$PAUSED_UNTIL"
    SETTINGS_LINE="$SETTINGS_LINE, destination=$DEST"
fi
# The Settings line, then each chosen album on a line of its own.
settings_lines() {
    local VALUE
    echo "$SETTINGS_LINE"
    for VALUE in ${ALBUMS[@]+"${ALBUMS[@]}"}; do echo "Album: $VALUE"; done
}

# A destination that isn't there (a drive unplugged, a share not mounted):
# one short log on the day's first try, then quiet until tomorrow. Not a
# failure, and no marker.
UNAVAILABLE_REASON="$DEST"
UNAVAILABLE_LABEL=Destination
[ -n "$DEST" ] || UNAVAILABLE_REASON="no export folder is set (choose one in Settings)"
WRONG_DRIVE=no
if [ -n "$VOLUME_UUID" ] && [ -d "$DEST" ]; then
    # diskutil output is parsed, never evaluated or sourced. Tests stub diskutil.
    DISKUTIL=$(command -v diskutil) || DISKUTIL=/usr/sbin/diskutil
    VOLUME_OUTPUT=$(mktemp -t bilby-backup-uuid) || exit 1
    run_wait volume_uuid > "$VOLUME_OUTPUT"
    UUID=$(cat "$VOLUME_OUTPUT")
    if [ "$UUID" != "$VOLUME_UUID" ]; then
        WRONG_DRIVE=yes
        UNAVAILABLE_REASON="a different drive is mounted at $DEST"
    fi
fi
if [ "$KIND" = folder ] && [ -d "$DEST" ] && [ "$WRONG_DRIVE" = no ]; then
    SOURCE_THERE=yes
    [ -n "$SOURCE" ] && [ -d "$SOURCE" ] || SOURCE_THERE=no
    if [ -n "$SOURCE_UUID" ] && [ "$SOURCE_THERE" = yes ]; then
        DISKUTIL=$(command -v diskutil) || DISKUTIL=/usr/sbin/diskutil
        # The destination's check may have made one already; cleanup removes only the last.
        [ -z "$VOLUME_OUTPUT" ] || rm -f "$VOLUME_OUTPUT"
        VOLUME_OUTPUT=$(mktemp -t bilby-backup-uuid) || exit 1
        run_wait volume_uuid "$SOURCE" > "$VOLUME_OUTPUT"
        [ "$(cat "$VOLUME_OUTPUT")" = "$SOURCE_UUID" ] || SOURCE_THERE=no
    fi
    if [ "$SOURCE_THERE" = no ]; then
        WRONG_DRIVE=yes
        UNAVAILABLE_LABEL=Source
        UNAVAILABLE_REASON="${SOURCE:-no source chosen} (connect or unlock the original drive)"
    fi
fi
if [ ! -d "$DEST" ] || [ "$WRONG_DRIVE" = yes ]; then
    if [ "$RUN_AGAIN" != yes ] && [ "$(cat "$UNAVAILABLE_FILE" 2> /dev/null)" = "$NOW_DAY" ]; then
        exit 0
    fi
    echo "$NOW_DAY" > "$UNAVAILABLE_FILE"
    choose_log
    {
        echo "Backup started: $(date)"
        echo "Backup: $ID $NAME"
        for WARNING in "${WARNINGS[@]}"; do echo "$WARNING"; done
        if [ "$RUN_AGAIN" = yes ]; then echo "Requested: Run Backup Now at $REQUESTED_AT"; fi
        settings_lines
        echo "$UNAVAILABLE_LABEL not available: $UNAVAILABLE_REASON"
        echo "Backup finished: $(date), exit code: 0"
    } >> "$LOG"
    exit 0
fi
# A removal stop already logged today: quiet until tomorrow or Run Backup Now.
if [ "$KIND" = folder ] && [ "$RUN_AGAIN" != yes ] &&
   [ "$(cat "$UNAVAILABLE_FILE" 2> /dev/null)" = "$NOW_DAY brake" ]; then
    exit 0
fi

choose_log
echo "Backup started: $(date)" >> "$LOG"
echo "Backup: $ID $NAME" >> "$LOG"
for WARNING in "${WARNINGS[@]}"; do echo "$WARNING" >> "$LOG"; done
if [ "$RUN_AGAIN" = yes ]; then echo "Requested: Run Backup Now at $REQUESTED_AT" >> "$LOG"; fi
settings_lines >> "$LOG"
tidy_logs

if [ "$KIND" = folder ]; then
    ACTIVE_TEMP=$(mktemp "$ACTIVE_FILE.XXXXXX") || exit 1
    printf 'backup=%s\npid=%s\nlog=%s\nstarted=%s\n' "$ID" "$$" "$LOG" "$(date +%s)" > "$ACTIVE_TEMP" || exit 1
    mv -f "$ACTIVE_TEMP" "$ACTIVE_FILE" || exit 1
    copy_folder
    RESULT=$?
    [ "$RESULT" -eq 0 ] || record_failure
    exit "$RESULT"
fi

OPTIONS=()
for VALUE in ${ALBUMS[@]+"${ALBUMS[@]}"}; do OPTIONS+=(--album "$VALUE"); done
CHOSEN=${#ALBUMS[@]}
case "$RAW_PAIRS" in
    raw) OPTIONS+=(--skip-raw-jpeg) ;;
    jpeg) OPTIONS+=(--skip-raw) ;;
esac
[ "$LIVE_VIDEOS" = no ] && OPTIONS+=(--skip-live)
[ "$BURSTS" = selected ] && OPTIONS+=(--skip-bursts)
case "$EDITED" in
    original) OPTIONS+=(--skip-edited) ;;
    edited) OPTIONS+=(--skip-original-if-edited) ;;
esac
if [ "$XMP_SIDECAR" = yes ]; then
    OPTIONS+=(--sidecar xmp)
    [ "$ALBUM_KEYWORDS" = yes ] && OPTIONS+=(--album-keyword)
    [ "$PERSON_KEYWORDS" = yes ] && OPTIONS+=(--person-keyword)
    OPTIONS+=(--keyword-template "{favorite?Favourite,}")
fi
if [ "$CLEANUP" = yes ]; then
    export PBM_CLEANUP_LIST="${LOG%.log}.cleanup.partial"
fi
REPORT="${LOG%.log}.$REPORT_EXTENSION"
REPORT_OPTIONS=(--report "$REPORT")
if [ "$SKIP_SHARED_ALBUMS" = yes ]; then
    OPTIONS+=(--not-shared)
fi
# launchd's PATH may omit Homebrew. Tests supply a stub on PATH; no real
# library is ever used by the script tests.
OSXPHOTOS=$(command -v osxphotos) || OSXPHOTOS=/opt/homebrew/bin/osxphotos
# Both passes run exactly this command.
export_photos() {
    local OPTIONS=("${OPTIONS[@]}")
    CLEANUP_LIST_READY=no
    if [ "$CLEANUP" = yes ]; then
        # The retry replaces the first pass's list.
        if [ ! -L "$PBM_CLEANUP_LIST" ] &&
           { [ ! -e "$PBM_CLEANUP_LIST" ] || [ -f "$PBM_CLEANUP_LIST" ]; } &&
           : > "$PBM_CLEANUP_LIST"; then
            CLEANUP_LIST_READY=yes
            OPTIONS+=(--cleanup-command 'printf '\''%s\0'\'' {filepath|shell_quote} >> "$PBM_CLEANUP_LIST"' --cleanup-command-error continue)
        else
            echo "WARNING: Could not prepare the clean-up list" >> "$LOG"
        fi
    fi
    run_wait /usr/bin/caffeinate -i "$OSXPHOTOS" export "$DEST" \
        --exportdb "$DB" \
        --filename "{created.strftime,%Y-%m-%d_%H-%M-%S}_{original_name}" \
        --update \
        --ignore-signature \
        --download-missing \
        --use-photokit \
        --not-hidden \
        ${OPTIONS[@]+"${OPTIONS[@]}"} \
        "${REPORT_OPTIONS[@]}" \
        --export-by-date \
        --touch-file \
        --verbose >> "$LOG" 2>&1
}

ACTIVE_TEMP=$(mktemp "$ACTIVE_FILE.XXXXXX") || exit 1
printf 'backup=%s\npid=%s\nlog=%s\nstarted=%s\n' "$ID" "$$" "$LOG" "$(date +%s)" > "$ACTIVE_TEMP" || exit 1
mv -f "$ACTIVE_TEMP" "$ACTIVE_FILE" || exit 1
FIRST_SUMMARY=
export_photos
RESULT=$?

# osxphotos rewrites a sidecar when its photo's metadata changes. If iCloud
# Drive has evicted the old sidecar (dataless), the write fails with EDEADLK
# ("Resource deadlock avoided"). Download only those sidecars, then run the
# same export once more. The last Processed: summary decides the result.
MAX_SIDECARS=200
DOWNLOAD_TIMEOUT=120

is_dataless() {
    set +m # stat and grep stay in this asynchronous helper's group
    stat -f %Sf "$1" 2> /dev/null | grep -q dataless
}

# Read the sidecar, which makes iCloud Drive download it (the read waits for
# the content; Keep Downloaded isn't set). brctl download isn't used: under
# launchd it was refused with NSCocoaErrorDomain Code=257 (2026-11-13). The
# read is stopped after DOWNLOAD_TIMEOUT seconds so a hang can't hold the
# lock, and its error message goes to $DOWNLOAD_OUTPUT so a failure can say
# why. Returns cat's exit status, 124 on timeout, or 125 if the read ended
# with the file still dataless.
download_sidecar() {
    start_child cat -- "$1" > /dev/null 2> "$DOWNLOAD_OUTPUT"
    local pid=$CHILD_PID ticks=0 status
    while kill -0 "$pid" 2> /dev/null; do
        if [ "$ticks" -ge $((DOWNLOAD_TIMEOUT * 10)) ]; then
            end_child
            return 124
        fi
        sleep 0.1
        ticks=$((ticks + 1))
    done
    wait "$pid"
    status=$?
    CHILD_PID=
    [ "$status" -ne 0 ] && return "$status"
    run_wait is_dataless "$1" && return 125
    return 0
}

# The read's error message on one line, at most 300 characters, for the log.
download_message() {
    tr -s '[:space:]' ' ' < "$DOWNLOAD_OUTPUT" 2> /dev/null | sed 's/^ //; s/ $//' | cut -c 1-300
}

# The quoted path at the end of each EDEADLK line, as Python prints it:
# '…', or "…" when the path holds a single quote.
deadlocked_paths() {
    sed -n -e "s/.*Resource deadlock avoided: '\(.*\)'\$/\1/p" \
           -e 's/.*Resource deadlock avoided: "\(.*\)"$/\1/p' "$LOG" | sort -u
}

if [ "$RESULT" -eq 0 ] && grep -q 'Resource deadlock avoided' "$LOG"; then
    FOUND=0
    DOWNLOADED=0
    if DOWNLOAD_OUTPUT=$(mktemp -t bilby-backup-download); then
        : # the turn's EXIT trap also removes this temporary file
    else
        DOWNLOAD_OUTPUT=/dev/null
    fi
    while IFS= read -r SIDECAR; do
        case "$SIDECAR" in
            *\\*|*/../*|*/./*)
                echo "WARNING: Not downloading sidecar (escaped or relative path): $SIDECAR" >> "$LOG"
                continue ;;
            "$DEST"/*.xmp) ;;
            *)
                echo "WARNING: Not downloading (not a sidecar in the export folder): $SIDECAR" >> "$LOG"
                continue ;;
        esac
        if [ ! -f "$SIDECAR" ] || [ -L "$SIDECAR" ]; then
            echo "WARNING: Not downloading sidecar (not a regular file): $SIDECAR" >> "$LOG"
            continue
        fi
        FOUND=$((FOUND + 1))
        if [ "$FOUND" -gt "$MAX_SIDECARS" ]; then
            echo "WARNING: More than $MAX_SIDECARS evicted sidecars; tried only the first $MAX_SIDECARS ($DOWNLOADED downloaded)" >> "$LOG"
            break
        fi
        download_sidecar "$SIDECAR"
        STATUS=$?
        if [ "$STATUS" -eq 124 ]; then
            echo "WARNING: Could not download evicted sidecar (read timed out after ${DOWNLOAD_TIMEOUT}s): $SIDECAR" >> "$LOG"
        elif [ "$STATUS" -eq 125 ]; then
            echo "WARNING: Could not download evicted sidecar (still dataless after reading): $SIDECAR" >> "$LOG"
        elif [ "$STATUS" -ne 0 ]; then
            MESSAGE=$(download_message)
            echo "WARNING: Could not download evicted sidecar (read failed, exit code $STATUS: ${MESSAGE:-no message}): $SIDECAR" >> "$LOG"
        else
            DOWNLOADED=$((DOWNLOADED + 1))
            echo "Downloaded evicted sidecar: $SIDECAR" >> "$LOG"
        fi
    done < <(deadlocked_paths)

    if [ "$DOWNLOADED" -gt 0 ]; then
        FIRST_SUMMARY=$(final_summary)
        echo "Retrying after downloading $DOWNLOADED evicted sidecars" >> "$LOG"
        REPORT_OPTIONS+=(--append)   # one report for the run: the retry adds to it
        export_photos
        RESULT=$?
    else
        echo "WARNING: No evicted sidecars downloaded; not retrying" >> "$LOG"
    fi
fi

if [ "$RESULT" -eq 0 ]; then
    SUMMARY=$(grep 'Processed:' "$LOG" | tail -n 1)
    # Chosen albums or folders that match nothing (renamed or deleted in
    # Photos) must not pass as a backup of nothing.
    if [ "$CHOSEN" -gt 0 ] && { [ -z "$SUMMARY" ] ||
         echo "$SUMMARY" | grep -Eq '^Processed: 0 '; }; then
        RESULT=1
        echo "ERROR: No photos found in the chosen albums or folders; check they still exist in Photos" >> "$LOG"
    elif [ -z "$SUMMARY" ]; then
        RESULT=1
        echo "ERROR: Export summary not found" >> "$LOG"
    elif echo "$SUMMARY" | grep -Eq 'error: [1-9][0-9]*' || \
         { [ "$MISSING_IS_FAILURE" = yes ] && echo "$SUMMARY" | grep -Eq 'missing: [1-9][0-9]*'; }; then
        RESULT=1
        echo "ERROR: Export reported missing files or errors" >> "$LOG"
    elif echo "$SUMMARY" | grep -Eq 'missing: [1-9][0-9]*'; then
        echo "WARNING: Export reported missing files; missing_is_failure=no" >> "$LOG"
    fi
fi

# The report: about 15 MB for ~40,000 photos, about 1 MB compressed. Compress
# this run's, then keep this backup's newest $KEEP_REPORTS (agreed with the
# user 2026-11-15). Only files named as the script names reports are touched;
# a problem is a warning, never a failed run.
KEEP_REPORTS=30
if [ -f "$REPORT" ] && [ ! -L "$REPORT" ]; then
    run_wait /usr/bin/gzip -f -- "$REPORT" 2>> "$LOG" ||
        echo "WARNING: Could not compress the report: $REPORT" >> "$LOG"
fi
REPORTS=()
for OLD in "$LOG_DIR"/backup-$STAMP.$REPORT_EXTENSION.gz; do
    [ -f "$OLD" ] && [ ! -L "$OLD" ] && REPORTS+=("$OLD")
done
# Names sort by time; the glob lists them oldest first.
SURPLUS=$(( ${#REPORTS[@]} - KEEP_REPORTS ))
INDEX=0
while [ "$INDEX" -lt "$SURPLUS" ]; do
    rm -f -- "${REPORTS[$INDEX]}" ||
        echo "WARNING: Could not remove an old report: ${REPORTS[$INDEX]}" >> "$LOG"
    INDEX=$((INDEX + 1))
done
check_cleanup_list
# Copies of the summaries just before the finished line, so the app finds
# them in the log's tail after any clean-up list (approved 2026-12-01).
[ -z "$FIRST_SUMMARY" ] || echo "First pass summary: $FIRST_SUMMARY" >> "$LOG"
FINAL_SUMMARY=$(final_summary)
[ -z "$FINAL_SUMMARY" ] || echo "Final summary: $FINAL_SUMMARY" >> "$LOG"

# Completion is a tiny commit section: after it begins there can be no
# stopped line alongside a success marker. Stop preflight loses its active
# record before this section, and any TERM already handled exited above.
trap '' TERM INT HUP
rm -f "$ACTIVE_FILE"
echo "Backup finished: $(date), exit code: $RESULT" >> "$LOG"

if [ "$RESULT" -eq 0 ]; then
    echo "$STARTED" > "$SUCCESS_FILE"
else
    record_failure
fi
finish_cleanup_list

exit "$RESULT"

}

MAIN_STATE=$STATE_DIR
MAIN_LOGS=$LOG_DIR
MAIN_DEST=$DEST
# Freeze membership for this pass. Reject path aliases and non-regular files.
IDS=(main)
if [ -L "$BACKUPS_DIR" ]; then
    echo "WARNING: Skipping backups folder: symbolic link" >&2
else
for FOLDER in "$BACKUPS_DIR"/*; do
    [ -e "$FOLDER" ] || [ -L "$FOLDER" ] || continue
    CANDIDATE=${FOLDER##*/}
    case "$CANDIDATE" in
        ''|main|*[!a-z0-9]*)
            echo "WARNING: Skipping invalid backup id: $CANDIDATE" >&2; continue ;;
    esac
    if [ ! -d "$FOLDER" ] || [ -L "$FOLDER" ] ||
       [ ! -f "$FOLDER/backup-settings" ] || [ -L "$FOLDER/backup-settings" ] ||
       [ ! -r "$FOLDER/backup-settings" ]; then
        echo "WARNING: Skipping backup $CANDIDATE: invalid settings file or folder" >&2
        continue
    fi
    IDS+=("$CANDIDATE")
done
fi
ORDER=()
# A portable Bash 3.2 sort: requested, with marker, first export; by id.
while IFS=' ' read -r GROUP CANDIDATE; do
    [ -n "$CANDIDATE" ] && ORDER+=("$CANDIDATE")
done < <(
    for ID in "${IDS[@]}"; do
        paths "$ID"
        read_settings
        [ "$REMOVED" = yes ] && continue
        read_request
        wanted || continue
        GROUP=2
        [ -f "$SUCCESS_FILE" ] && GROUP=1
        [ "$RUN_AGAIN" = yes ] && GROUP=0
        echo "$GROUP $ID"
    done | LC_ALL=C sort -k1,1n -k2,2
)
# The rescan looks at the members first, then at the backups that were off at
# pass start, so a request made during the pass runs an off backup too.
SCAN=("${ORDER[@]}")
for ID in "${IDS[@]}"; do
    [[ " ${ORDER[*]} " = *" $ID "* ]] || SCAN+=("$ID")
done
DONE='|'
EXTRA='|'
PASS_RESULT=0
while :; do
    NEXT=
    # Promote a newly queued request ahead of the remaining scheduled turns.
    if [ "$DONE" != '|' ]; then
    for ID in "${SCAN[@]}"; do
        paths "$ID"
        read_settings
        [ "$REMOVED" = yes ] && continue
        read_request
        if [ "$RUN_AGAIN" = yes ] && [ "$REQUEST_SECONDS" -ge "$PASS_SECONDS" ]; then
            if [[ "$EXTRA" = *"|$ID|"* ]]; then
                rm -f "$RUN_NOW_FILE" # bounded: never leave a surprise extra turn
                continue
            fi
            NEXT=$ID
            break
        fi
    done
    fi
    if [ -z "$NEXT" ]; then
        for ID in "${ORDER[@]}"; do
            if [[ "$DONE" != *"|$ID|"* ]]; then NEXT=$ID; break; fi
        done
    fi
    [ -n "$NEXT" ] || break
    if [[ "$DONE" = *"|$NEXT|"* ]]; then
        EXTRA="$EXTRA$NEXT|"
    else
        DONE="$DONE$NEXT|"
    fi
    PASS_STOP_PENDING=no
    trap 'PASS_STOP_PENDING=yes' TERM
    run_backup "$NEXT" &
    TURN_PID=$!
    trap stop_pass TERM
    [ "$PASS_STOP_PENDING" != yes ] || stop_pass
    wait "$TURN_PID"
    CODE=$?
    TURN_PID=
    [ "$CODE" -ne 143 ] || exit 143
    [ "$CODE" -eq 0 ] || PASS_RESULT=1
 done
exit "$PASS_RESULT"
