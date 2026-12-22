"""Pure GNU rsync parsing; logs owns file IO, lifecycle and incremental following."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re

from pbm.settings import Options, from_values


@dataclass(frozen=True)
class Record:
    kind: str
    text: str = ''
    n: int | None = None
    total: int | None = None
    counts: dict[str, int] = field(default_factory=dict)
    options: Options | None = None


SETTINGS = re.compile(
    r'^Settings: kind=folder, source=(?P<source>.*), source_uuid=(?P<source_uuid>[A-Za-z0-9-]*), '
    r'frequency=(?P<frequency>daily|weekly), weekday=(?P<weekday>mon|tue|wed|thu|fri|sat|sun), '
    r'start_hour=(?P<start_hour>[0-9]|1[0-9]|2[0-3])'
    r'(?:, keep_removed=(?P<keep_removed>yes|no))?'
    r'(?:, removal_stop=(?P<removal_stop>5|[1-9][05]|never))?'
    r'(?:, paused_until=(?P<paused_until>resume|[0-9-]{10} [0-9:]{5}))?'
    r', destination=(?P<destination>/.*)$')
COUNTS = re.compile(r'([a-z]+)=([0-9]{1,18})(?= |$)')
PROGRESS = re.compile(r'^\s*([0-9,]{1,25})B?\s+[0-9]{1,3}%\s')
COMPLETED = re.compile(r'\(xfr#([0-9]{1,18}),')
STATS = re.compile(r'^Number of (files|created files|deleted files|regular files transferred): '
                   r'([0-9,]{1,25})(?: \(([^)]*)\))?$')


def number(text: str) -> int | None:
    clean = text.replace(',', '')
    return int(clean) if clean.isascii() and clean.isdigit() and len(clean) <= 18 else None


def parse(raw: str) -> Record | None:
    line = raw.rstrip('\r\n')
    if match := SETTINGS.fullmatch(line):
        values = {'kind': 'folder', **{
            k: v for k, v in match.groupdict().items() if v is not None}}
        return Record('SETTINGS', options=replace(from_values(values), recorded=tuple(values)))
    for prefix, kind in [('Folder inventory: ', 'FOLDER_INVENTORY'),
                         ('Folder preview: ', 'FOLDER_PREVIEW'),
                         ('Folder summary: ', 'FOLDER_SUMMARY'),
                         ('Folder brake: ', 'BRAKE')]:
        if line.startswith(prefix):
            counts = {k: int(v) for k, v in COUNTS.findall(line[len(prefix):])}
            return Record(kind, counts=counts)
    if line == 'Folder copy started':
        return Record('FOLDER_COPY')
    if line.startswith(('Folder mode: ', 'Allowed removals ignored: ')):
        return Record('NOTE', line)
    if line.startswith('Folder warning: '):
        return Record('FOLDER_WARNING', line.removeprefix('Folder warning: '))
    if line.startswith('Source not available: '):
        return Record('SOURCE_UNAVAILABLE', line.removeprefix('Source not available: '))
    # Only the script's own --out-format lines, never an unlabelled a|b|c line.
    item = line.removeprefix('PBM_FILE|').split('|', 2) if line.startswith('PBM_FILE|') else []
    if len(item) == 3 and 9 <= len(item[0]) <= 11:
        code, size, name = item
        if code.startswith('*deleting'):
            return Record('FOLDER_FILE', name, counts={'deleted': int(not name.endswith('/'))})
        if code[0] in '><c.h' and code[1] in 'fL':
            return Record('FOLDER_FILE', name, n=number(size),
                          counts={'transfer': int(code[0] in '><c'),
                                  'new': int(code[2] == '+')})
    if match := PROGRESS.match(line):
        n = number(match.group(1))
        done = COMPLETED.search(line)
        if n is not None:
            return Record('FOLDER_BYTES', n=n,
                          counts={'completed': int(done.group(1))} if done else {})
    if match := STATS.fullmatch(line):
        title, value, detail = match.groups()
        counted = number(value)
        if counted is not None:
            regular = re.search(r'(?:^|, )reg: ([0-9,]{1,25})(?:,|$)', detail or '')
            reg = number(regular.group(1)) if regular else 0
            key = {'files': 'source', 'created files': 'copied', 'deleted files': 'removed',
                   'regular files transferred': 'transferred'}[title]
            count = counted if title == 'regular files transferred' else reg
            return Record('FOLDER_STATS', counts={key: count or 0})
    if line.startswith('Missing abbreviated xattr value, com.apple.metadata:_kMDItemUserTags'):
        return Record('WARNING', line)
    if line.startswith('rsync warning:'):
        return Record('WARNING', line)
    if line.startswith(('rsync error: received SIGINT, SIGTERM, or SIGHUP',
                        'rsync error: received SIGUSR1')):
        return Record('WARNING', line)
    if line.startswith(('rsync error:', 'rsync:')):
        return Record('ERROR', line)
    return None
