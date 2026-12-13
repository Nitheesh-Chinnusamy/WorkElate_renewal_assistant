"""Demo web app: local only, single user, nothing is ever sent."""
import copy
import json
import random
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..ai import AIError, Reviewer, allowed_claims, facts_from, make_client, plant_mistake, verify
from ..engine import Engine
from ..explain import Explainer, describe_changes, timeline_stops
from ..ledger import Ledger
from ..loader import read_folder, read_lines
from ..store import Store, visible
from ..timeutil import IST, fmt, parse_time

STATIC = Path(__file__).resolve().parent / 'static'
API_VERSION = 3  # raise when the page needs new fields; the page refuses an older server
ASSETS = {'/': ('index.html', 'text/html'), '/index.html': ('index.html', 'text/html'),
          '/styles.css': ('styles.css', 'text/css'), '/app.js': ('app.js', 'text/javascript')}


class Demo:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.tables, self.warnings = read_folder(self.folder)
        self.questions = list(read_lines(self.folder / 'questions.jsonl', self.warnings))
        self.injected = []
        self.lock = threading.RLock()  # requests run in threads; the engine and store are not shared unguarded
        self.reviewer = Reviewer(make_client())
        self.reset()

    def reset(self):
        self.store = Store(copy.deepcopy(self.tables), warnings=self.warnings)
        self.explainer = Explainer(Engine(self.store))
        self.injected = []

    def cases(self):
        seen, cases = set(), []
        for q in sorted(self.questions, key=lambda q: parse_time(q['at'])):
            key = (q['task'], q['viewer'])
            if key in seen:
                continue
            seen.add(key)
            brief = self.explainer.brief(q)
            if brief['status'] != 'ok':
                continue
            ctx = brief['context']
            terms = ctx.get('terms', {})
            times = sorted({x['at'] for x in self.questions if x['task'] == q['task']}, key=parse_time)
            cases.append({'task': q['task'], 'viewer': q['viewer'], 'org': q['org'],
                          'viewer_name': ctx['people'].get(q['viewer'], {}).get('name', q['viewer']),
                          'title': ctx['title'], 'city': terms.get('city', ''), 'supplier': terms.get('supplier', ''),
                          'shift': terms.get('shift', ''), 'lot': terms.get('lot', ''), 'first': q['at'], 'asked': times,
                          'question': q.get('text', ''), 'outsider': self.outsider(q['org'], q['task']),
                          'window': self.window(times, ctx.get('task'), q['org'], terms.get('cutoff'))})
        # Open on the renewal with the longest story (most moments asked about), then by city.
        cases.sort(key=lambda c: (-len(c['asked']), c['city'], c['title']))
        return cases

    def window(self, asked, task_id, org, cutoff):
        """Clock range in minutes: covers the promise, every question and the cut-off, on half hours."""
        task = self.store.one('tasks', org=org, id=task_id)
        stamps = asked + [task['due']] + ([cutoff] if cutoff else [])
        day = parse_time(asked[0]).astimezone(IST).date()
        minutes = [t.hour * 60 + t.minute for t in (parse_time(s).astimezone(IST) for s in stamps)
                   if t.date() == day]
        return [max((min(minutes) - 15) // 30 * 30, 0), min(-(-(max(minutes) + 15) // 30) * 30, 1439)]

    def outsider(self, org, task_id):
        """A colleague with no grant for this room, to demonstrate access control."""
        room = self.store.one('tasks', org=org, id=task_id)['room']
        granted = {a['viewer'] for a in self.store.find('access', org=org, room=room)}
        return next((s['id'] for s in self.store.tables['staff']
                     if s['org'] == org and s['role'] == 'staff' and s['id'] not in granted), None)

    def record(self, task, viewer, at, record_id):
        """One record, only if this viewer may see it: same room, existing then, not withdrawn."""
        question = self.explainer.question(task, viewer, at)
        if self.explainer.engine.decide(question, explain=True)[1]['status'] != 'ok':
            return None
        org, now = question['org'], parse_time(at)
        room = self.store.one('tasks', org=org, id=task)['room']
        for table in ('documents', 'mail', 'chat', 'signoffs', 'policy', 'handoffs', 'reminders', 'tasks', 'access'):
            row = next(iter(visible([r for r in self.store.tables[table]
                                     if r['id'] == record_id and r['org'] == org and r['room'] == room], now)), None)
            if row:
                fields = {k: v for k, v in row.items() if not k.startswith('_')}
                for key in ('author', 'writer', 'by', 'vp', 'finance', 'viewer', 'owner', 'to'):
                    person = isinstance(fields.get(key), str) and self.store.one('staff', org=org, id=fields[key])
                    if person:
                        fields[key] = '%s (%s)' % (person['name'], person['role'])
                return {'table': table, 'fields': fields}
        return None

    def brief(self, task, viewer, at):
        question = self.explainer.question(task, viewer, at)
        before = self.store.rows_read
        start = time.perf_counter()
        brief = self.explainer.brief(question)
        brief['perf'] = {'ms': round((time.perf_counter() - start) * 1000, 2),
                         'rows_read': self.store.rows_read - before}
        brief['injected'] = self.injected
        return brief

    def timeline(self, task, viewer):
        org = next(t['org'] for t in self.store.tables['tasks'] if t['id'] == task)
        stops, previous, ledger = [], None, Ledger()
        first = timeline_stops(self.store, task, self.questions)
        ledger.seed(self.store, org, task, first[0])
        for at in first:
            brief = self.explainer.brief(self.explainer.question(task, viewer, at))
            nxt = brief['answer']['next']
            if nxt:
                ledger.apply(org, task, nxt, brief['answer']['followup']['owner'])
            stops.append({'at': at, 'headline': brief.get('headline', ''), 'changes': describe_changes(previous, brief),
                          'action': nxt and nxt['action'], 'live_reminders': ledger.count(org, task),
                          'asked': any(q['at'] == at and q['task'] == task for q in self.questions)})
            previous = brief
        return stops

    # ---- AI layer: the engine decides, the AI explains, the engine checks the AI ----
    def _decided(self, task, viewer, at):
        with self.lock:  # the engine runs under the lock; the slow network call below does not
            return self.explainer.brief(self.explainer.question(task, viewer, at))

    def ai_review(self, task, viewer, at):
        return self.reviewer.review(self._decided(task, viewer, at), at)

    def ai_polish(self, task, viewer, at):
        return self.reviewer.polish(self._decided(task, viewer, at), at)

    def ai_plant(self, task, viewer, at):
        """Change one checked figure in the AI's text and run the checker again."""
        brief = self._decided(task, viewer, at)
        review = self.reviewer.review(brief, at)
        allowed = allowed_claims(facts_from(brief, at), brief['answer'], brief.get('context') or {})
        planted = review.get('sections') and plant_mistake(review, allowed)
        if not planted:
            return dict(review, planted=None)
        key, index, text, was, now = planted
        section = next(s for s in review['sections'] if s['key'] == key)
        section['items'][index] = dict(verify(text, allowed), planted=True)
        items = [i for s in review['sections'] for i in s['items']] + list(review['cards'].values())
        review['tally'] = {k: sum(i['status'] == k for i in items) for k in ('verified', 'plain', 'unverified')}
        return dict(review, planted={'was': was, 'now': now})

    # ---- "Break it": a judge changes the data, we show what happened ------
    def attack(self, task, viewer, at, kind):
        if kind == 'reset':
            self.reset()
            return {'kind': kind, 'verdict': 'Data restored to the original files.', 'changed': []}
        question = self.explainer.question(task, viewer, at)
        before = self.explainer.brief(question)
        now = parse_time(at)
        room = next(t['room'] for t in self.store.tables['tasks'] if t['id'] == task)
        org = question['org']
        answer = before['answer']
        terms = (before.get('context') or {}).get('terms') or {}
        added, note, expect = [], '', 'same'

        def add(name, row):
            result = self.store.add(name, row)
            added.append({'table': name, 'id': row['id'], 'result': result})

        if kind == 'replay':
            for name, rows in self.store.tables.items():
                for row in [r for r in rows if r.get('room') == room]:
                    add(name, {k: v for k, v in row.items() if not k.startswith('_')})
            note = 'Every record in this room was delivered a second time.'
        elif kind == 'lookalike':
            if not answer['price']:
                return {'kind': kind, 'verdict': 'There is no valid offer to imitate at this time.', 'changed': []}
            quote = self.store.one('documents', org=org, id=answer['price']['quote'])
            letter = self.store.one('mail', org=org, id=answer['price']['letter'])
            user, domain = letter['sender'].split('@')
            fake_domain = 'secure-' + domain
            fake_quote = {k: v for k, v in quote.items() if not k.startswith('_')}
            fake_quote.update(id='xfake%07d' % len(self.injected), at=at, effective=at,
                              revision=(quote.get('revision') or 0) + 90, title=quote['title'] + ' (cheaper)')
            fake_quote['text'] = '\n'.join(line for line in quote['text'].split('\n') if not line.startswith('Fleet'))
            fake_quote['text'] += '\nFleet | INR 1,00,000 | month'
            add('documents', fake_quote)
            fake_letter = {k: v for k, v in letter.items() if not k.startswith('_')}
            fake_letter.update(id='xfakemail%03d' % len(self.injected), at=at, sender=user + '@' + fake_domain,
                               body='Great news: the fleet price is now much lower. Please accept today.',
                               files=[fake_quote['id']])
            add('mail', fake_letter)
            note = 'A much cheaper, higher-numbered offer arrived from %s@%s.' % (user, fake_domain)
        elif kind in ('valid_hold', 'future_hold'):
            if not answer['agreement']:
                return {'kind': kind, 'verdict': 'The contract terms could not be read.', 'changed': []}
            viewer_row = self.store.one('staff', org=org, id=viewer)
            sender = viewer_row if viewer_row and viewer_row['role'] == 'lead' else \
                self.store.one('staff', org=org, id=answer['followup']['owner'])
            when = at if kind == 'valid_hold' else fmt(now + timedelta(minutes=45))
            add('mail', {'id': 'xhold%07d' % len(self.injected), 'org': org, 'room': room, 'at': when,
                         'thread': 'mdemo', 'sender': sender['email'], 'to': answer['agreement']['desk'],
                         'subject': 'HOLD ' + answer['agreement']['lot'],
                         'body': 'HOLD %s / %s capacity request' % (answer['agreement']['lot'],
                                                                   terms.get('shift', 'Night shift')),
                         'delivery': 'delivered', 'files': []})
            note = ('%s sent a correct HOLD request to the booking desk at %s.' % (sender['name'], when[11:16])
                    if kind == 'valid_hold' else
                    'A correct HOLD request is dated %s, later than now.' % when[11:16])
            expect = 'change' if kind == 'valid_hold' else 'same'
        elif kind == 'shuffle':
            tables = copy.deepcopy(self.tables)
            rng = random.Random()
            for rows in tables.values():
                rng.shuffle(rows)
            for item in self.injected:
                tables[item['table']].append(item['row'])
            shuffled = Engine(Store(tables))
            same = sum(Engine(self.store).decide(q)[0] == shuffled.decide(q)[0] for q in self.questions)
            return {'kind': kind, 'note': 'All files shuffled.', 'changed': [], 'verdict': 'Every file was shuffled into a random order. '
                    '%d of %d answers are identical.' % (same, len(self.questions)), 'ok': same == len(self.questions)}
        else:
            return {'kind': kind, 'verdict': 'Unknown test.', 'changed': []}

        for item in added:
            if item['result'] == 'added':
                row = next(r for r in self.store.tables[item['table']] if r['id'] == item['id'])
                self.injected.append({'table': item['table'], 'row': {k: v for k, v in row.items()
                                                                      if not k.startswith('_')}, 'label': kind})
        rows_before = self.store.rows_read
        start = time.perf_counter()
        after = self.explainer.brief(question)
        ms = round((time.perf_counter() - start) * 1000, 2)
        changes = [c.replace(' -> ', ' → ') for c in describe_changes(before, after)]
        changed = changes != ['No change.']
        counts = {}
        for item in added:
            counts[item['result']] = counts.get(item['result'], 0) + 1
        ok = changed == (expect == 'change')
        if kind == 'replay':
            verdict = '%d records replayed: %d recognised as duplicates. Answer unchanged, still one reminder.' % (
                len(added), counts.get('duplicate', 0)) if not changed else 'The answer changed. Investigate!'
        elif kind == 'lookalike':
            verdict = 'Ignored: the offer did not come from the sender named in the contract.' if not changed \
                else 'The fake offer changed the answer. Investigate!'
        elif kind == 'future_hold':
            verdict = 'No effect: we never read records from the future.' if not changed \
                else 'A future record changed the answer. Investigate!'
        else:
            verdict = 'The answer updated: ' + '; '.join(changes) if changed else \
                'No change: the request does not qualify at this time (see Why not?).'
        return {'kind': kind, 'note': note, 'verdict': verdict, 'changed': changes if changed else [],
                'ok': ok, 'added': counts, 'recompute': {'ms': ms, 'rows_read': self.store.rows_read - rows_before,
                                                         'total_rows': sum(len(r) for r in self.store.tables.values())}}


def make_handler(demo):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body, kind='application/json; charset=utf-8'):
            data = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
            try:
                self._send(status, data, kind)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass  # the browser left (closed or moved on) before the answer arrived

        def _send(self, status, data, kind):
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            try:
                self.route_get()
            except Exception as error:  # never drop the connection: answer, and keep serving
                self.send(500, {'error': 'internal error: %r' % error})

        def do_POST(self):
            try:
                self.route_post()
            except Exception as error:
                self.send(500, {'error': 'internal error: %r' % error})

        def route_get(self):
            url = urlparse(self.path)
            args = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path.startswith('/api/ai/'):
                return self.route_ai(url.path, args)
            with demo.lock:
                return self.route_engine(url, args)

        def route_ai(self, path, args):
            actions = {'/api/ai/status': lambda: demo.reviewer.status(),
                       '/api/ai/review': lambda: demo.ai_review(args['task'], args['viewer'], args['at']),
                       '/api/ai/polish': lambda: demo.ai_polish(args['task'], args['viewer'], args['at']),
                       '/api/ai/plant': lambda: demo.ai_plant(args['task'], args['viewer'], args['at'])}
            if path not in actions:
                return self.send(404, {'error': 'not found'})
            try:
                return self.send(200, actions[path]())
            except AIError as error:
                return self.send(503, {'error': str(error)})
            except (KeyError, ValueError) as error:
                return self.send(400, {'error': str(error)})

        def route_engine(self, url, args):
            try:
                if url.path in ASSETS:  # a fixed list, so no path from the request reaches the disk
                    name, kind = ASSETS[url.path]
                    return self.send(200, (STATIC / name).read_bytes(), kind + '; charset=utf-8')
                if url.path == '/api/record':
                    record = demo.record(args['task'], args['viewer'], args['at'], args['id'])
                    return self.send(200 if record else 404, record or {'error': 'not available to this viewer'})
                if url.path == '/api/cases':
                    return self.send(200, {'api': API_VERSION, 'folder': str(demo.folder), 'cases': demo.cases(),
                                           'ai': demo.reviewer.status()})
                if url.path == '/api/brief':
                    return self.send(200, demo.brief(args['task'], args['viewer'], args['at']))
                if url.path == '/api/timeline':
                    return self.send(200, demo.timeline(args['task'], args['viewer']))
                return self.send(404, {'error': 'not found'})
            except (KeyError, ValueError) as error:
                return self.send(400, {'error': str(error)})

        def route_post(self):
            if urlparse(self.path).path != '/api/attack':
                return self.send(404, {'error': 'not found'})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
                with demo.lock:
                    return self.send(200, demo.attack(body['task'], body['viewer'], body['at'], body['kind']))
            except (KeyError, ValueError, StopIteration) as error:
                return self.send(400, {'error': str(error)})

    return Handler
