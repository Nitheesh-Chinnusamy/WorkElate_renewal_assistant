"""In-memory record store with lazy hash indexes and duplicate-safe inserts."""
import json

from .loader import REQUIRED, TABLES
from .timeutil import parse_time


TIME_FIELDS = ('at', 'effective', 'access_ends', 'due')


def raw(record):
    return {k: v for k, v in record.items() if not k.startswith('_')}


class Store:
    """Records with lazy hash indexes. `indexed=False` is the scan-everything baseline."""

    def __init__(self, tables, indexed=True, warnings=None):
        self.indexed = indexed
        self.warnings = list(warnings or [])
        self.duplicates = 0
        self.rows_read = 0
        self.tables = {name: [] for name in TABLES}
        self._position = {name: {} for name in TABLES}
        self._indexes = {}
        for name in TABLES:
            for row in tables.get(name, ()):
                self.add(name, row)

    def add(self, name, row):
        """Add one record. Replaying the same record changes nothing."""
        try:
            missing = [f for f in ('org', 'id') + REQUIRED[name] if row.get(f) is None]
            if missing:
                raise ValueError('missing ' + ', '.join(missing))
            record = dict(row)
            for field in TIME_FIELDS:
                if record.get(field):
                    record['_' + field] = parse_time(record[field])
        except (ValueError, TypeError, AttributeError) as error:
            self.warnings.append('%s record %s skipped: %s' % (name, row.get('id'), error))
            return 'rejected'
        key = (record['org'], record['id'])
        at = self._position[name].get(key)
        if at is None:
            self._position[name][key] = len(self.tables[name])
            self.tables[name].append(record)
            for (table, fields), index in self._indexes.items():
                if table == name:
                    index.setdefault(tuple(record.get(f) for f in fields), []).append(record)
            return 'added'
        old = self.tables[name][at]
        if raw(old) == raw(record):
            self.duplicates += 1
            return 'duplicate'
        # Same ID, different content. Pick a winner that does not depend on file order.
        self.warnings.append('%s record %s appears twice with different content' % (name, record['id']))

        def rank(item):
            return (item['_at'].timestamp() if '_at' in item else 0,
                    json.dumps(raw(item), sort_keys=True))
        if rank(record) > rank(old):
            self.tables[name][at] = record
            self._indexes = {k: v for k, v in self._indexes.items() if k[0] != name}
        return 'conflict'

    def find(self, name, **want):
        fields = tuple(want)
        values = tuple(want.values())
        if not self.indexed:
            self.rows_read += len(self.tables[name])
            return [r for r in self.tables[name] if all(r.get(f) == v for f, v in want.items())]
        index = self._indexes.get((name, fields))
        if index is None:
            index = self._indexes[(name, fields)] = {}
            for record in self.tables[name]:
                index.setdefault(tuple(record.get(f) for f in fields), []).append(record)
        rows = index.get(values, [])
        self.rows_read += len(rows)
        return rows

    def one(self, name, **want):
        rows = self.find(name, **want)
        return rows[0] if rows else None


def visible(rows, now):
    """Records that existed at `now` and have not been withdrawn."""
    return [r for r in rows
            if r['_at'] <= now and not ('_access_ends' in r and now >= r['_access_ends'])]


def order(record):
    return (record['_at'], record['id'])


def latest(rows):
    return max(rows, key=order) if rows else None


def in_effect(document, now):
    return '_effective' in document and document['_effective'] <= now
