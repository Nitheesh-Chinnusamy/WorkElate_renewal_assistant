"""Turn an engine answer into what Leena reads, plus simulated drafts. Nothing is sent."""
import re
import sys

from .engine import GROUPS
from .money import percent, rupees
from .timeutil import fmt, hhmm, parse_time


ACTIONS = {
    'closed': ('Reservation complete', 'A valid HOLD request reached the booking desk. The price is still a '
               'separate decision.'),
    'escalate': ('Window missed: escalate', 'No valid request reached the desk before the cut-off. Flag it '
                 'internally. Do not say the buses are secured.'),
    'pause_contact': ('Supplier contact is paused', 'The VP has paused supplier contact. Ask the owner to resolve '
                      'the pause internally before anyone writes to the supplier.'),
    'review_price': ('Price ready for review', 'Both approvals are in place. Show the approved figures to a '
                     'person. The reservation is still open.'),
    'request_hold': ('Request a hold now', 'Send a capacity-only HOLD request to keep the buses, and leave '
                     'time to decide the price separately.'),
}
STATE_WORDS = {'open': 'Not reserved yet', 'overdue': 'Not reserved: follow-up overdue',
               'expired': 'Not reserved: window closed', 'kept': 'Reserved on time', 'late': 'Reserved, but late'}
INTERNAL_WORDS = ('limit', 'budget', 'approv', 'finance', 'vp', 'exception', 'ceiling', 'bps', '%', 'policy',
                  'internal', 'audit', 'sign-off')


class Explainer:
    def __init__(self, engine):
        self.engine = engine
        self.store = engine.store

    def person(self, org, staff_id):
        record = self.store.one('staff', org=org, id=staff_id)
        return '%s (%s)' % (record['name'], record['role']) if record else staff_id

    def first_name(self, org, staff_id):
        record = self.store.one('staff', org=org, id=staff_id)
        return record['name'].split()[0] if record else staff_id

    def question(self, task_id, viewer, at):
        task = next((t for t in self.store.tables['tasks'] if t['id'] == task_id), None)
        if not task:
            raise KeyError('Unknown task ' + task_id)
        return {'id': 'view-%s-%s' % (task_id, hhmm(at)), 'org': task['org'], 'viewer': viewer,
                'task': task_id, 'at': at}

    def brief(self, question):
        answer, trace = self.engine.decide(question, explain=True)
        org = question['org']
        out = {'answer': answer, 'status': trace['status'], 'warnings': trace['warnings'],
               'rejected': trace['rejected'], 'cards': [], 'drafts': [], 'evidence': [],
               'log': trace['log'], 'totals': trace.get('totals', {})}
        if trace['status'] != 'ok':
            out['headline'] = ('You do not have access to this renewal.' if trace['status'] == 'no_access'
                               else 'This task does not exist at this time.')
            return out
        ctx = trace['context']
        out['context'] = ctx
        out['reminder_recorded'] = bool(answer['next'] and answer['next']['ledger'])
        terms = ctx.get('terms', {})
        a, p, ap, f, n = (answer[g] for g in GROUPS)
        name = lambda staff_id: self.person(org, staff_id)

        # Buses
        if f:
            if f['receipt']:
                mail = self.store.one('mail', org=org, id=f['receipt'])
                body = 'Delivered to %s at %s by %s.' % (mail['to'], hhmm(fmt(mail['_at'])),
                                                         self._sender_name(org, mail['sender']))
            elif f['state'] == 'expired':
                body = 'No valid HOLD request reached %s before %s.' % (a['desk'], hhmm(a['cutoff']))
            else:
                body = '%d minutes left until the %s cut-off.' % (ctx['minutes_left'], hhmm(a['cutoff']))
                if f['state'] == 'overdue':
                    body += ' %s promised it by %s.' % (name(f['owner']), hhmm(f['due']))
            out['cards'].append({'key': 'buses', 'title': 'Buses',
                                 'value': STATE_WORDS[f['state']], 'body': body,
                                 'tone': 'good' if f['receipt'] else 'bad' if f['state'] != 'open' else 'warn'})
            out['evidence'] += [('Signed contract: desk, cut-off', a['source'])] + (
                [('Delivered HOLD request', f['receipt'])] if f['receipt'] else [])

        # Price
        if p:
            lines = ctx.get('offer_lines', {})
            body = 'Today %s a year. Latest valid offer %s a year: %s more.' % (
                rupees(a['current']), rupees(p['annual']), rupees(p['increase']))
            once = lines.get('Mobilisation', {}).get('amount', 0)
            if once:
                body += ' Plus %s once at the start, so year one is %s.' % (rupees(once), rupees(p['year_one']))
            claim = self._supplier_claim(org, p['letter'])
            ctx['supplier_claim'] = claim
            fleet_only = self._fleet_only_bps(a['current'], lines)
            if claim is not None and fleet_only is not None and abs(claim * 100 - fleet_only) < 6:
                dispatch = lines.get('Dispatch', {})
                body += (' The supplier says %s%%: that counts fleet hire only and leaves out the mandatory '
                         'dispatch desk (%s a %s).' % (claim, rupees(dispatch.get('amount', 0)),
                                                       dispatch.get('unit', 'month')))
            excluded = [k for k in ('Optional GPS', 'Refundable deposit') if k in lines]
            if excluded:
                body += ' Not counted: %s, taxes.' % ', '.join(k[0].lower() + k[1:] for k in excluded)
            out['cards'].append({'key': 'price', 'title': 'Real increase', 'value': percent(p['bps']),
                                 'body': body, 'tone': 'warn' if p['increase'] > 0 else 'good'})
            out['evidence'] += [('Signed rider in effect', r) for r in a['riders']] + [
                ('Valid offer', p['quote']), ('Email carrying the offer', p['letter'])]
        elif a:
            out['cards'].append({'key': 'price', 'title': 'Real increase', 'value': 'No valid offer',
                                 'body': 'No offer has arrived from %s.' % terms.get('sender'), 'tone': 'warn'})

        # Approval
        if ap:
            limits = ctx.get('limits', {})
            votes = 'Finance %s: %s. VP %s: %s.' % (
                name(next(iter(k for k, v in ctx['people'].items() if v['role'] == 'finance'), '')),
                ctx.get('finance_vote', 'no sign-off'),
                name(next(iter(k for k, v in ctx['people'].items() if v['role'] == 'vp'), '')),
                ctx.get('vp_vote', 'no sign-off'))
            body = votes
            if ap['over_limit']:
                body += ' The offer is above the policy limit (%s or %s in year one), so the VP must record an ' \
                        'explicit exception.' % (percent(limits.get('max_bps', 0)).lstrip('+'),
                                                 rupees(limits.get('year_one_limit', 0)))
            if ap['paused']:
                body += ' The VP paused supplier contact: "%s"' % ctx.get('instruction', '')
            out['cards'].append({'key': 'approval', 'title': 'Price approval',
                                 'value': 'Cleared' if ap['cleared'] else 'Not cleared', 'body': body,
                                 'tone': 'good' if ap['cleared'] else 'bad'})
            out['evidence'] += [('Current policy', ap['policy'])] + [
                (label, ap[k]) for label, k in (('VP sign-off', 'vp'), ('Finance sign-off', 'finance'),
                                                ('VP instruction', 'instruction')) if ap[k]]

        # Owner
        if f:
            body = '%s owns the follow-up' % name(f['owner'])
            body += ' after accepted hand-off %s.' % f['handoff'] if f['handoff'] else ' (no accepted hand-off).'
            out['cards'].append({'key': 'owner', 'title': 'Responsible now', 'value': name(f['owner']),
                                 'body': body, 'tone': 'neutral'})

        # Next action and drafts
        if n:
            title, body = ACTIONS[n['action']]
            out['cards'].append({'key': 'next', 'title': 'Next step', 'value': title, 'body': body,
                                 'tone': 'good' if n['action'] == 'closed' else 'bad'})
            out['headline'] = self._headline(answer, ctx)
            out['drafts'] = self.drafts(question, answer, ctx)
        else:
            out['headline'] = 'A person needs to check this renewal.'
        out['secure_now'] = self._how_to_secure(org, answer, ctx)
        return out

    # ------------------------------------------------------------------
    def _headline(self, answer, ctx):
        f, p, n = answer['followup'], answer['price'], answer['next']
        buses = 'The buses are reserved.' if f['receipt'] else (
            'The buses were not reserved in time.' if f['state'] == 'expired' else
            'The buses are not reserved yet: %d minutes left.' % ctx['minutes_left'])
        price = ' The real increase is %s, not yet approved.' % percent(p['bps']) if p and not \
            answer['approval']['cleared'] else (' The price is approved.' if p else '')
        return buses + price + ' Next: %s.' % ACTIONS[n['action']][0].lower()

    def _how_to_secure(self, org, answer, ctx):
        a, f = answer['agreement'], answer['followup']
        if not a or not f or f['receipt'] or f['state'] == 'expired':
            return None
        owner = self.first_name(org, f['owner'])
        viewer = ctx['people'].get(ctx['viewer'], {})
        who = owner + (' or you (procurement lead)' if viewer.get('role') == 'lead' else ' or the procurement lead')
        return '%s emails "HOLD %s / ..." to %s before %s.' % (who, a['lot'], a['desk'], hhmm(a['cutoff']))

    def _sender_name(self, org, email):
        person = self.store.one('staff', org=org, email=email) or next(
            (p for p in self.store.find('staff', org=org) if p['email'].lower() == email.lower()), None)
        return '%s (%s)' % (person['name'], person['role']) if person else email

    def _supplier_claim(self, org, letter_id):
        mail = self.store.one('mail', org=org, id=letter_id)
        match = mail and re.search(r'increase is (-?\d+(?:\.\d+)?)%', mail['body'])
        return float(match[1]) if match else None

    @staticmethod
    def _fleet_only_bps(current, lines):
        fleet = lines.get('Fleet')
        if not fleet or not current:
            return None
        yearly = fleet['amount'] * (12 if fleet['unit'] == 'month' else 1)
        return 10000 * (yearly - current) / current

    # ------------------------------------------------------------------
    def drafts(self, question, answer, ctx):
        org, terms = question['org'], ctx.get('terms', {})
        a, f, n = answer['agreement'], answer['followup'], answer['next']
        drafts = []
        if n['reminder'] in ('create', 'keep', 'replace'):
            late = n['ring'] < fmt(parse_time(question['at']))
            drafts.append({
                'kind': 'reminder', 'audience': 'internal', 'verb': n['reminder'],
                'to': self.person(org, f['owner']), 'when': hhmm(n['ring']) + (' (overdue, show now)' if late else ''),
                'text': '%s: the written HOLD request for %s %s was promised by %s. The supplier releases the '
                        'buses at %s. %s' % (
                            self.first_name(org, f['owner']), terms.get('city', ''), terms.get('shift', '').lower(),
                            hhmm(f['due']), hhmm(a['cutoff']),
                            'Contact with the supplier is paused, so resolve that first.'
                            if n['action'] == 'pause_contact' else 'Please send it, or tell Leena now.'),
                'ledger': n['ledger']})
        elif n['reminder'] == 'cancel':
            drafts.append({'kind': 'reminder', 'audience': 'internal', 'verb': 'cancel', 'to': '-', 'when': '-',
                           'text': 'Cancel reminder %s: %s.' % (
                               n['ledger'], 'the reservation is complete' if f['receipt'] else 'the window has closed'),
                           'ledger': n['ledger']})
        if n['action'] == 'request_hold':
            viewer = self.store.one('staff', org=org, id=question['viewer'])
            sender = viewer if viewer and viewer['role'] == 'lead' else self.store.one('staff', org=org, id=f['owner'])
            body = ('HOLD %s / %s capacity request\n\n'
                    'Under the booking clause of our signed agreement, please keep the %s buses available until '
                    '%s.\nThis request reserves capacity only. It does not accept any change to the price, which '
                    'we will answer separately.\n\nRegards,\n%s\nTamarind Works' % (
                        a['lot'], terms.get('shift', 'Night shift'), terms.get('buses', ''),
                        self._long_time(terms.get('hold_until')), sender['name'] if sender else ''))
            draft = {'kind': 'supplier', 'audience': 'supplier', 'verb': 'draft',
                     'from': sender['email'] if sender else '', 'to': a['desk'], 'subject': 'HOLD ' + a['lot'],
                     'text': body}
            draft['leaks'] = self.leak_check(body, answer, ctx)
            drafts.append(draft)
        return drafts

    @staticmethod
    def _long_time(stamp):
        if not stamp:
            return 'the time in the agreement'
        moment = parse_time(stamp)
        return moment.strftime('%-d %B %Y, %H:%M' if sys.platform != 'win32' else '%#d %B %Y, %H:%M') + ' IST'

    @staticmethod
    def leak_check(text, answer, ctx):
        """List any internal figure or word found in a supplier-facing draft."""
        lowered = text.lower()
        problems = [word for word in INTERNAL_WORDS if re.search(r'(?<![a-z])' + re.escape(word), lowered)]
        figures = []
        for group in ('agreement', 'price'):
            for key, value in (answer.get(group) or {}).items():
                if isinstance(value, int) and key not in ('bps',):
                    figures.append(value)
        figures += list(ctx.get('limits', {}).values())
        if answer.get('price'):
            figures.append(answer['price']['bps'])
        digits = re.sub(r'[,\s]', '', text)
        for value in figures:
            if value and len(str(abs(value))) >= 4 and str(abs(value)) in digits:
                problems.append('figure %s' % value)
        return problems


def describe_changes(old, new):
    """Plain-English differences between two answers for the same task."""
    if not old:
        return ['First look at this renewal.']
    o, n = old['answer'], new['answer']
    if bool(o['agreement']) != bool(n['agreement']):  # access granted or lost, or terms became unreadable
        return [new.get('headline') or 'Nothing can be shown at this time.']
    notes = []
    if (o['followup'] or {}).get('state') != (n['followup'] or {}).get('state'):
        notes.append('Buses: %s -> %s' % (STATE_WORDS.get((o['followup'] or {}).get('state'), '-'),
                                         STATE_WORDS.get((n['followup'] or {}).get('state'), '-')))
    if (o['followup'] or {}).get('owner') != (n['followup'] or {}).get('owner'):
        owner = next((c['value'] for c in new['cards'] if c['key'] == 'owner'), 'someone else')
        notes.append('Owner is now %s (hand-off %s accepted)' % (owner, (n['followup'] or {}).get('handoff')))
    if (o['price'] or {}).get('quote') != (n['price'] or {}).get('quote'):
        notes.append('New valid offer: %s' % (percent(n['price']['bps']) if n['price'] else 'none'))
    for key, label in (('cleared', 'Price approval'), ('paused', 'Supplier contact paused')):
        if (o['approval'] or {}).get(key) != (n['approval'] or {}).get(key):
            notes.append('%s: %s' % (label, 'yes' if (n['approval'] or {}).get(key) else 'no'))
    if (o['next'] or {}).get('action') != (n['next'] or {}).get('action'):
        notes.append('Next step: %s' % ACTIONS[n['next']['action']][0] if n['next'] else 'Next step: none')
    if (o['next'] or {}).get('reminder') != (n['next'] or {}).get('reminder') and n['next']:
        notes.append('Reminder: %s' % n['next']['reminder'])
    return notes or ['No change.']


def timeline_stops(store, task_id, questions):
    """The moments at which this task was actually asked about, taken from the data."""
    return sorted({q['at'] for q in questions if q['task'] == task_id}, key=parse_time)


def print_log(brief):
    totals = brief.get('totals', {})
    print('\nENGINE LOG  (%s ms, %s records read out of %s in memory)' % (
        totals.get('ms', '?'), totals.get('rows', '?'), totals.get('store', '?')))
    marks = {True: '[ok]', False: '[x] ', None: '    '}
    for entry in brief.get('log', []):
        print('\n  %-24s %8.3f ms  %5d records' % (entry['title'], entry['ms'], entry['rows']))
        for line in entry['lines']:
            print('    %s %s' % (marks[line['ok']], line['text']))


def print_brief(brief):
    print('\n' + brief.get('headline', ''))
    for warning in brief['warnings']:
        print('  ! ' + warning)
    for card in brief['cards']:
        print('\n%-16s %s\n%16s %s' % (card['title'].upper(), card['value'], '', card['body']))
    if brief.get('secure_now'):
        print('\nTO SECURE THE BUSES  ' + brief['secure_now'])
    if brief['evidence']:
        print('\nEVIDENCE')
        for label, record in brief['evidence']:
            print('  %-26s %s' % (label, record))
    if brief['rejected']:
        print('\nWHY NOT? (records that look right but do not count)')
        for item in brief['rejected']:
            print('  %-9s %s %-13s %s: %s' % (item['step'], hhmm(item['at']), item['id'], item['what'],
                                               item['reason']))
    for draft in brief['drafts']:
        print('\nDRAFT %s (%s, not sent)' % (draft['kind'].upper(), draft['verb']))
        if draft['kind'] == 'supplier':
            print('  From %s  To %s  Subject %s' % (draft['from'], draft['to'], draft['subject']))
            print('  Leak check: ' + ('clean' if not draft['leaks'] else 'FOUND ' + ', '.join(draft['leaks'])))
        else:
            print('  To %s at %s' % (draft['to'], draft['when']))
        print('  ' + draft['text'].replace('\n', '\n  '))
