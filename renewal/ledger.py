"""Simulated reminder board."""
from .timeutil import fmt, parse_time


class Ledger:
    """Simulated reminder board: at most one live reminder per company and task."""

    def __init__(self):
        self.live = {}
        self.log = []

    def seed(self, store, org, task, at):
        """Start from the reminder already recorded in the data, if it is still open."""
        rows = [r for r in store.find('reminders', org=org, task=task) if r['_at'] <= parse_time(at)]
        last = max(rows, key=lambda r: (r['_at'], r['id'])) if rows else None
        if last and last['status'] == 'open':
            self.live[(org, task)] = {'owner': last['owner'], 'ring': fmt(last['_due'])}

    def apply(self, org, task, nxt, owner):
        key = (org, task)
        before = dict(self.live.get(key) or {})
        verb = nxt['reminder']
        if verb in ('create', 'replace') or (verb == 'keep' and key not in self.live):
            self.live[key] = {'owner': owner, 'ring': nxt['ring']}
        elif verb == 'cancel':
            self.live.pop(key, None)
        after = self.live.get(key)
        changed = before != (after or {})
        self.log.append({'verb': verb, 'changed': changed})
        return changed

    def count(self, org, task):
        return 1 if (org, task) in self.live else 0
