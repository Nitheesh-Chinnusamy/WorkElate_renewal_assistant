"""Read a data folder of JSON Lines files. Broken lines are reported, never guessed."""
import json
from pathlib import Path


# Fields a record must have before any rule may use it.
REQUIRED = {
    'access': ('room', 'at', 'viewer', 'state'),
    'chat': ('room', 'at', 'writer', 'text', 'link'),
    'documents': ('room', 'at', 'kind', 'status', 'text'),
    'handoffs': ('room', 'at', 'task', 'to', 'status'),
    'mail': ('room', 'at', 'sender', 'to', 'body', 'delivery', 'files'),
    'policy': ('room', 'at', 'vp', 'finance', 'max_bps', 'year_one_limit'),
    'reminders': ('room', 'at', 'task', 'owner', 'due', 'status'),
    'signoffs': ('room', 'at', 'quote', 'by', 'decision'),
    'staff': ('name', 'email', 'role'),
    'tasks': ('room', 'at', 'source', 'owner', 'due'),
}
TABLES = tuple(sorted(REQUIRED))


def read_folder(folder):
    """Return (tables, warnings). A broken line is reported and skipped, never guessed."""
    folder, tables, warnings = Path(folder), {}, []
    for name in TABLES:
        path = folder / (name + '.jsonl')
        if not path.is_file():
            raise FileNotFoundError('Missing input file: ' + str(path))
        tables[name] = list(read_lines(path, warnings))
    return tables, warnings


def read_lines(path, warnings):
    with Path(path).open(encoding='utf-8-sig') as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError('not an object')
            except ValueError as error:
                warnings.append('%s line %d skipped: %s' % (Path(path).name, number, error))
                continue
            yield row
