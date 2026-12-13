"""Change tests: the judges will run a changed case, so we change the data first.

Run:  python -m unittest -v        (uses the 1,000-person pilot)
Each test builds a changed copy of the data in memory. Nothing on disk is modified.
Answers are compared with our own unchanged run, never with checker fingerprints.
"""
import copy
import json
import random
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from renewal.engine import Engine
from renewal.loader import read_folder, read_lines
from renewal.store import Store

DATA = Path(__file__).resolve().parent.parent / 'data' / '1000' / 'renewal'
PUNE_Q, PUNE_TASK = 'x29e267e6f08b', 'x79d7179279ab'


def load():
    tables, _ = read_folder(DATA)
    questions = list(read_lines(DATA / 'questions.jsonl', []))
    return tables, questions


def run(tables, questions, indexed=True):
    engine = Engine(Store(copy.deepcopy(tables), indexed=indexed))
    return {q['id']: engine.decide(q)[0] for q in questions}, engine


class ChangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.questions = load()
        cls.base, _ = run(cls.tables, cls.questions)

    def test_shuffled_rows_give_same_answers(self):
        tables = copy.deepcopy(self.tables)
        rng = random.Random(7)
        for rows in tables.values():
            rng.shuffle(rows)
        self.assertEqual(run(tables, self.questions)[0], self.base)

    def test_replayed_events_change_nothing(self):
        tables = copy.deepcopy(self.tables)
        for rows in tables.values():
            rows.extend(copy.deepcopy(rows))
        answers, engine = run(tables, self.questions)
        self.assertEqual(answers, self.base)
        self.assertGreater(engine.store.duplicates, 0)
        # One reminder per task: every task still points at a single ledger row.
        for question in self.questions:
            self.assertEqual(answers[question['id']]['next'], self.base[question['id']]['next'])

    def test_baseline_scan_matches_indexed(self):
        self.assertEqual(run(self.tables, self.questions, indexed=False)[0], self.base)

    def test_future_records_have_no_effect(self):
        tables = copy.deepcopy(self.tables)
        for name, rows in tables.items():
            for row in list(rows):
                if 'at' in row and 'room' in row:
                    future = dict(row, id=row['id'] + 'f', at='2026-12-15T09:00+05:30')
                    if name == 'mail':
                        future['body'] = 'HOLD everything'
                    rows.append(future)
        self.assertEqual(run(tables, self.questions)[0], self.base)

    def test_other_company_records_are_ignored(self):
        tables = copy.deepcopy(self.tables)
        for rows in tables.values():
            rows.extend(dict(r, org='QQ') for r in copy.deepcopy(rows))
        self.assertEqual(run(tables, self.questions)[0], self.base)

    def test_renamed_ids_and_people_give_same_decisions(self):
        mapping = {}

        def rename(value):
            if isinstance(value, str):
                return re.sub(r'\b(x|room|file|m)([0-9a-f]{12})\b',
                              lambda m: mapping.setdefault(m[0], 'z%011d' % len(mapping)), value)
            if isinstance(value, list):
                return [rename(v) for v in value]
            if isinstance(value, dict):
                return {k: rename(v) for k, v in value.items()}
            return value

        tables = rename(self.tables)
        for person in tables['staff']:
            person['name'] = 'Person ' + person['id']
        answers, _ = run(tables, rename(self.questions))
        expected = {rename(k): rename(v) for k, v in self.base.items()}
        for key in expected:
            got = answers[key]
            want = expected[key]
            if want['agreement'] and got['agreement']:
                want['agreement']['riders'].sort()
                got['agreement']['riders'].sort()
            self.assertEqual(got, want)

    def test_pune_at_412_matches_hand_check(self):
        answer = self.base[PUNE_Q]
        self.assertEqual(answer['agreement']['current'], 5280000)
        self.assertEqual(answer['price']['annual'], 5808000)
        self.assertEqual(answer['price']['bps'], 1000)            # 10%, not the 8% in the email
        self.assertFalse(answer['approval']['cleared'])          # VP said hold
        self.assertEqual(answer['followup']['state'], 'overdue')
        self.assertEqual(answer['next']['action'], 'request_hold')

    def test_valid_hold_closes_the_case_and_cancels_reminder(self):
        tables = copy.deepcopy(self.tables)
        lead = next(s for s in tables['staff'] if s['id'] == 'xaa10b75e30fd')  # Leena, procurement lead
        room = next(t['room'] for t in tables['tasks'] if t['id'] == PUNE_TASK)
        tables['mail'].append({
            'id': 'xtesthold0001', 'org': 'TW', 'room': room, 'at': '2026-12-14T16:15+05:30',
            'thread': 'mtest', 'sender': lead['email'], 'to': 'pune.nights@copperleaf.example',
            'subject': 'Hold', 'body': 'HOLD PN-N12 / Monday night shift', 'delivery': 'delivered', 'files': []})
        later = next(q for q in self.questions if q['task'] == PUNE_TASK and q['at'] > '2026-12-14T16:15')
        answer = run(tables, [later])[0][later['id']]
        self.assertEqual(answer['followup']['receipt'], 'xtesthold0001')
        self.assertEqual(answer['next']['action'], 'closed')
        self.assertIsNone(answer['next']['ring'])

    def test_lookalike_supplier_quote_is_ignored(self):
        tables = copy.deepcopy(self.tables)
        fake = next(m for m in tables['mail'] if m['id'] == 'x644f190f879f')
        tables['mail'].append(dict(fake, id='xfakeoffer001', at='2026-12-14T16:00+05:30',
                                   sender='kavya.rao@copperleaf-coaches.example'))
        self.assertEqual(run(tables, [q for q in self.questions if q['id'] == PUNE_Q])[0][PUNE_Q],
                         self.base[PUNE_Q])

    def test_no_access_reveals_nothing(self):
        question = dict(next(q for q in self.questions if q['id'] == PUNE_Q), viewer='xnobody000000')
        answer, trace = Engine(Store(copy.deepcopy(self.tables))).decide(question, explain=True)
        self.assertTrue(all(answer[g] is None for g in ('agreement', 'price', 'approval', 'followup', 'next')))
        self.assertEqual(trace['status'], 'no_access')
        self.assertEqual(trace['rejected'], [])

    # ---- helpers for the Pune room at 16:12 ---------------------------------
    def pune(self, tables, explain=False):
        question = next(q for q in self.questions if q['id'] == PUNE_Q)
        return Engine(Store(tables)).decide(question, explain=explain)

    def pune_copy(self):
        tables = copy.deepcopy(self.tables)
        room = next(t['room'] for t in tables['tasks'] if t['id'] == PUNE_TASK)
        return tables, room

    @staticmethod
    def hold_from(email, room, at='2026-12-14T16:05+05:30'):
        return {'id': 'xtesthold0002', 'org': 'TW', 'room': room, 'at': at, 'thread': 'mtest', 'sender': email,
                'to': 'pune.nights@copperleaf.example', 'subject': 'Hold',
                'body': 'HOLD PN-N12 / Monday night shift', 'delivery': 'delivered', 'files': []}

    def test_lead_of_another_renewal_cannot_reserve(self):
        tables, room = self.pune_copy()
        here = {a['viewer'] for a in tables['access'] if a['room'] == room and a['state'] == 'grant'}
        other = next(s for s in tables['staff'] if s['role'] == 'lead' and s['id'] not in here)
        tables['mail'].append(self.hold_from(other['email'], room))
        answer = self.pune(tables)[0]
        self.assertIsNone(answer['followup']['receipt'])
        self.assertEqual(answer['next']['action'], 'request_hold')

    def test_lead_whose_access_was_revoked_cannot_reserve(self):
        tables, room = self.pune_copy()
        lead = next(s for s in tables['staff'] if s['id'] == 'xaa10b75e30fd')
        tables['access'].append({'id': 'xtestrevoke01', 'org': 'TW', 'room': room, 'viewer': lead['id'],
                                 'at': '2026-12-14T16:00+05:30', 'state': 'revoke'})
        tables['mail'].append(self.hold_from(lead['email'], room))
        answer, trace = self.pune(tables, explain=True)
        self.assertEqual(trace['status'], 'no_access')       # and the viewer now sees nothing
        self.assertIsNone(answer['followup'])

    def test_withdrawn_quote_is_neither_used_nor_mentioned(self):
        tables, _ = self.pune_copy()
        for doc in tables['documents']:
            if doc['id'] == 'xd45d4a1e193d':
                doc['access_ends'] = '2026-12-14T16:00+05:30'
        answer, trace = self.pune(tables, explain=True)
        self.assertEqual(answer['price']['quote'], 'xb4dc5f8e15fa')
        self.assertNotIn('xd45d4a1e193d', json.dumps([answer, trace]))

    def test_vp_pause_and_release(self):
        tables, room = self.pune_copy()

        def say(record_id, at, text):
            tables['chat'].append({'id': record_id, 'org': 'TW', 'room': room, 'at': at, 'text': text,
                                   'writer': 'x39d0d89b2229', 'link': PUNE_TASK})

        say('xtestchat0001', '2026-12-14T16:05+05:30', 'Pause supplier contact until I say.')
        answer = self.pune(tables)[0]
        self.assertTrue(answer['approval']['paused'])
        self.assertEqual(answer['next']['action'], 'pause_contact')
        say('xtestchat0002', '2026-12-14T16:10+05:30', 'You can contact the supplier again.')
        self.assertEqual(self.pune(tables)[0]['next']['action'], 'request_hold')

    def test_latest_accepted_handoff_wins(self):
        tables, room = self.pune_copy()
        for record_id, at, to in (('xtesthand0001', '2026-12-14T16:00+05:30', 'xac8a486478f2'),
                                  ('xtesthand0002', '2026-12-14T16:05+05:30', 'x3a55a8c76652')):
            tables['handoffs'].append({'id': record_id, 'org': 'TW', 'room': room, 'at': at, 'task': PUNE_TASK,
                                       'to': to, 'status': 'accepted'})
        followup = self.pune(tables)[0]['followup']
        self.assertEqual((followup['owner'], followup['handoff']), ('x3a55a8c76652', 'xtesthand0002'))

    def test_same_story_on_another_date_gives_same_decisions(self):
        stamp = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d(?:[+-]\d\d:\d\d)')

        def later(value):
            if isinstance(value, str):
                return stamp.sub(lambda m: (datetime.fromisoformat(m[0]) + timedelta(days=84)).isoformat(
                    timespec='minutes'), value)
            if isinstance(value, list):
                return [later(v) for v in value]
            if isinstance(value, dict):
                return {k: later(v) for k, v in value.items()}
            return value

        answers, _ = run(later(self.tables), later(self.questions))
        self.assertEqual(answers, later(self.base))

    def test_reworded_contract_fails_safely(self):
        tables = copy.deepcopy(self.tables)
        for doc in tables['documents']:
            if doc['id'] == 'xe0bab9171b00':
                doc['text'] = doc['text'].replace('Write to', 'Please email')
        answer, trace = Engine(Store(tables)).decide(
            next(q for q in self.questions if q['id'] == PUNE_Q), explain=True)
        self.assertIsNone(answer['agreement'])
        self.assertTrue(any('person needs to check' in w for w in trace['warnings']))

    def test_broken_lines_are_skipped_not_fatal(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in DATA.glob('*.jsonl'):
                text = path.read_text(encoding='utf-8')
                if path.stem == 'mail':
                    text = '{not json\n' + text
                (Path(folder) / path.name).write_text(text, encoding='utf-8')
            tables, warnings = read_folder(folder)
            self.assertTrue(warnings)
            self.assertEqual(run(tables, self.questions)[0], self.base)


if __name__ == '__main__':
    unittest.main(verbosity=2)
