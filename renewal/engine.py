"""Renewal decision engine: deterministic rules.

Flow for one question:  access -> agreement -> price -> approval -> follow-up -> next
Every rule sees only records that belong to the same company and task room and that
existed at the time of the question. Nothing here writes a file or sends anything.
"""
import re
import time
from datetime import datetime, timedelta

from .documents import charges, read_terms, yearly
from .money import rupees
from .store import in_effect, latest, order, visible
from .timeutil import fmt, hhmm, parse_time

STEPS = (('gate', 'Gate: access and time'), ('agreement', '1 Agreement'), ('price', '2 Price'),
         ('approval', '3 Approval'), ('followup', '4 Follow-up'), ('next', '5 Next action'))


GROUPS = ('agreement', 'price', 'approval', 'followup', 'next')


class Engine:
    def __init__(self, store):
        self.store = store

    def decide(self, question, explain=False):
        """Return (answer, trace). `trace` explains the answer and is empty unless asked for."""
        answer = {'q': question['id']}
        answer.update({group: None for group in GROUPS})
        trace = {'status': 'ok', 'warnings': [], 'rejected': [], 'context': {}, 'log': []}
        log = trace['log'] if explain else None   # the log costs nothing unless someone asks
        started, rows = time.perf_counter(), self.store.rows_read
        self._begin(log, 'gate')
        case = self._gate(question, trace, log)
        self._finish(log)
        if case:
            case['trace'] = trace if explain else None
            case['warnings'] = trace['warnings']
            case['log'] = log
            for key, step in (('agreement', self._agreement), ('price', self._price), ('approval', self._approval),
                              ('followup', self._followup), ('next', self._next)):
                self._begin(log, key)
                step(case, answer)
                self._finish(log)
            if explain:
                self._context(case, trace)
        if explain:
            trace['totals'] = {'ms': round((time.perf_counter() - started) * 1000, 3),
                               'rows': self.store.rows_read - rows,
                               'store': sum(len(t) for t in self.store.tables.values())}
        return answer, trace

    # -- engine log: what ran, in order. Only written when `explain` is on. ----
    def _begin(self, log, key):
        if log is not None:
            log.append({'step': key, 'title': dict(STEPS)[key], 'lines': [],
                        '_t': time.perf_counter(), '_rows': self.store.rows_read})

    def _finish(self, log):
        if log:
            entry = log[-1]
            entry['ms'] = round((time.perf_counter() - entry.pop('_t')) * 1000, 3)
            entry['rows'] = self.store.rows_read - entry.pop('_rows')
            if not entry['lines']:
                entry['lines'].append({'text': 'Skipped: an earlier step could not finish.', 'ok': None})

    @staticmethod
    def _say(log, text, ok=None):
        if log:
            log[-1]['lines'].append({'text': text, 'ok': ok})

    @staticmethod
    def _when(moment, now):
        """'16:05', or '13 Dec 18:00' when it falls on another day than the question."""
        here, there = fmt(moment), fmt(now)
        return hhmm(here) if here[:10] == there[:10] else '%s %s' % (moment.astimezone(now.tzinfo).strftime('%d %b'), hhmm(here))

    def _who(self, org, staff_id):
        person = self.store.one('staff', org=org, id=staff_id)
        return '%s (%s)' % (person['name'], person['role']) if person else staff_id

    # -- access ---------------------------------------------------------------
    def _gate(self, question, trace, log=None):
        now = parse_time(question['at'])
        org = question['org']
        say = lambda text, ok=None: self._say(log, text, ok)
        if log is not None:
            say('Question at %s on %s from %s' % (hhmm(fmt(now)), fmt(now)[:10], self._who(org, question['viewer'])))
        task = self.store.one('tasks', org=org, id=question['task'])
        if not task or task['_at'] > now:
            trace['status'] = 'no_task'
            say('Task %s does not exist at this time. Stop.' % question['task'], False)
            return None
        room = task['room']
        say('Task %s is in room %s. Every later lookup stays inside this room.' % (task['id'], room))
        grant = latest(visible(self.store.find('access', org=org, room=room, viewer=question['viewer']), now))
        if not grant or grant['state'] != 'grant':
            trace['status'] = 'no_access'  # deliberately reveals nothing else
            say(('No access record for this viewer' if not grant else
                 'Latest access record %s at %s says "%s"' % (grant['id'], self._when(grant['_at'], now), grant['state'])) +
                '. Stop: nothing else is read or shown.', False)
            return None
        say('Access: latest record %s at %s is a grant' % (grant['id'], self._when(grant['_at'], now)), True)
        every_doc = self.store.find('documents', org=org, room=room)
        documents = visible(every_doc, now)
        if log is not None:
            every_mail = self.store.find('mail', org=org, room=room)
            hidden = len(every_doc) + len(every_mail) - len(documents) - len(visible(every_mail, now))
            say('Visible now: %d documents and %d emails. %d later or withdrawn records are ignored.' % (
                len(documents), len(visible(every_mail, now)), hidden))
        return {
            'now': now, 'org': org, 'room': room, 'task': task, 'viewer': question['viewer'], 'grant': grant,
            'documents': documents,
            'mail': visible(self.store.find('mail', org=org, room=room), now),
            'contract': next((d for d in documents if d['id'] == task['source']
                              and d['kind'] == 'agreement' and d['status'] == 'signed'), None),
            'terms': None, 'current': None, 'quote': None, 'receipt': None, 'paused': False, 'cleared': False,
        }

    @staticmethod
    def _reject(case, step, record, what, reason):
        if case['trace'] is not None:
            case['trace']['rejected'].append(
                {'step': step, 'id': record['id'], 'what': what, 'reason': reason, 'at': fmt(record['_at'])})

    # -- 1. agreement ---------------------------------------------------------
    def _agreement(self, case, answer):
        contract, now, warnings = case['contract'], case['now'], case['warnings']
        say = lambda text, ok=None: self._say(case['log'], text, ok)
        if not contract:
            warnings.append('The signed contract for this task was not found.')
            say('No signed contract %s visible. Stop.' % case['task']['source'], False)
            return
        say('Signed contract %s: "%s"' % (contract['id'], contract.get('title', '')), True)
        terms = read_terms(contract)
        missing = [k for k in ('lot', 'sender', 'desk', 'cutoff') if not terms[k]]
        if missing:
            warnings.append('Could not read %s in the contract. A person needs to check it.' % ', '.join(missing))
            say('Could not read %s from the contract text. Stop: a person must check.' % ', '.join(missing), False)
            return
        say('From its text: schedule %s, supplier %s, desk %s, cut-off %s' % (
            terms['lot'], terms['sender'], terms['desk'], hhmm(fmt(terms['cutoff']))), True)
        case['terms'] = terms

        base, unreadable, unknown = charges(contract)
        series = {}
        for doc in case['documents']:
            if doc['kind'] != 'amendment':
                continue
            if doc.get('parent') != contract['id']:
                self._reject(case, 'agreement', doc, 'rider', 'changes a different document, not the signed contract')
            elif doc['status'] != 'signed':
                self._reject(case, 'agreement', doc, 'rider', 'not signed (%s)' % doc['status'])
            elif not in_effect(doc, now):
                self._reject(case, 'agreement', doc, 'rider', 'signed but not yet in effect')
            else:
                match = re.search(r'Change\s+(\w+)\.', doc['text'])
                key = doc.get('series') or (match[1] if match else doc['id'])
                series.setdefault(key, []).append(doc)

        riders = []
        for key in sorted(series):
            chosen = latest(series[key])
            riders.append(chosen)
            for older in series[key]:
                if older is not chosen:
                    self._reject(case, 'agreement', older, 'rider', 'replaced by a later signed copy of change %s' % key)

        original = current = yearly(base, 'Fleet')
        if 'Fleet' not in base:
            unreadable.append('Fleet')
        for rider in riders:
            found, bad, extra = charges(rider)
            unreadable += bad
            unknown += extra
            current += yearly(found, 'Standby vehicles') - yearly(found, 'Service credit')
        for label in unknown:
            warnings.append('Unrecognised charge "%s" is not included in the figures. Please check it.' % label)
        if unreadable or current <= 0:
            warnings.append('Could not read the contract charges. A person needs to check them.')
            say('Could not read the charges. Stop: a person must check.', False)
            return
        if case['log'] is not None:
            amendments = [d for d in case['documents'] if d['kind'] == 'amendment']
            say('Riders: %d looked at, %d kept (%s), %d rejected' % (
                len(amendments), len(riders), ', '.join('%s %s' % (k, latest(series[k])['id']) for k in sorted(series))
                or 'none', len(amendments) - len(riders)), True if riders else None)
            say('Original yearly cost: fleet %s' % rupees(original))
            say('Current yearly cost: fleet + standby - service credit = %s' % rupees(current), True)
        case['current'] = current
        case['riders'] = riders
        answer['agreement'] = {
            'source': contract['id'], 'riders': sorted(r['id'] for r in riders), 'lot': terms['lot'],
            'desk': terms['desk'].lower(), 'cutoff': fmt(terms['cutoff']),
            'original': original, 'current': current,
        }

    # -- 2. price -------------------------------------------------------------
    def _price(self, case, answer):
        if not answer['agreement']:
            return
        now, terms, contract = case['now'], case['terms'], case['contract']
        attached = {}
        for mail in case['mail']:
            for file_id in mail['files']:
                attached.setdefault(file_id, []).append(mail)

        candidates = []
        for doc in case['documents']:
            if doc['kind'] != 'quotation':
                continue
            lot = doc.get('lot')
            if not lot:
                match = re.search(r'Tariff letter\s+([\w-]+?)\.', doc['text'])
                lot = match[1] if match else None
            revision = doc.get('revision')
            if revision is None:
                match = re.search(r'\br(\d+)\s*$', doc.get('title', ''))
                revision = int(match[1]) if match else 0
            mails = attached.get(doc['id'], [])
            letters = [m for m in mails if m['delivery'] == 'received'
                       and m['sender'].lower() == terms['sender'].lower()]
            if doc['status'] != 'issued':
                reason = 'not issued (%s)' % doc['status']
            elif doc.get('parent') != contract['id']:
                reason = 'belongs to a different agreement'
            elif lot != terms['lot']:
                reason = 'for schedule %s, not %s' % (lot, terms['lot'])
            elif not in_effect(doc, now):
                reason = 'not yet in effect'
            elif not letters:
                others = sorted({m['sender'] for m in mails})
                reason = ('never received from %s%s' % (
                    terms['sender'], '; only from ' + ', '.join(others) if others else ''))
            else:
                candidates.append((revision, latest(letters), doc))
                continue
            self._reject(case, 'price', doc, 'quote r%s' % revision, reason)

        quotes = sum(1 for d in case['documents'] if d['kind'] == 'quotation')
        say = lambda text, ok=None: self._say(case['log'], text, ok)
        say('Quotations: %d looked at, %d valid, %d rejected' % (quotes, len(candidates), quotes - len(candidates)),
            bool(candidates))
        if not candidates:
            case['warnings'].append('No valid offer from the named supplier sender yet.')
            say('No valid offer from %s yet. Price stays empty.' % terms['sender'], False)
            return
        revision, letter, quote = max(candidates, key=lambda c: (c[0], order(c[1]), c[2]['id']))
        for other_revision, _, other in candidates:
            if other is not quote:
                self._reject(case, 'price', other, 'quote r%s' % other_revision,
                             'older than the latest valid offer r%s' % revision)

        found, unreadable, unknown = charges(quote)
        for label in unknown:
            case['warnings'].append('Unrecognised charge "%s" in the offer is not included. Please check it.' % label)
        missing = [k for k in ('Fleet', 'Dispatch') if k not in found]
        if unreadable or missing:
            case['warnings'].append('Could not read the latest offer %s. A person needs to check it.' % quote['id'])
            return
        current = case['current']
        annual = yearly(found, 'Fleet') + yearly(found, 'Dispatch')
        increase = annual - current
        # Basis points, rounded half away from zero using integers only.
        bps = (abs(increase) * 20000 + current) // (2 * current)
        answer['price'] = {
            'quote': quote['id'], 'letter': letter['id'], 'annual': annual, 'increase': increase,
            'bps': bps if increase >= 0 else -bps,
            'year_one': annual + found.get('Mobilisation', (0, 'once'))[0],
        }
        case['quote'] = quote
        case['lines'] = found
        if case['log'] is not None:
            p = answer['price']
            say('Chose revision %s (%s), received in email %s' % (revision, quote['id'], letter['id']), True)
            say('New yearly cost: fleet %s + dispatch %s = %s' % (
                rupees(yearly(found, 'Fleet')), rupees(yearly(found, 'Dispatch')), rupees(annual)))
            say('Increase: %s - %s = %s, which is %d bps (%.2f%%)' % (
                rupees(annual), rupees(current), rupees(increase), p['bps'], p['bps'] / 100), True)
            say('Year one: %s + mobilisation %s = %s' % (
                rupees(annual), rupees(found.get('Mobilisation', (0, 'once'))[0]), rupees(p['year_one'])))

    # -- 3. approval ----------------------------------------------------------
    def _approval(self, case, answer):
        task, now = case['task'], case['now']
        where = {'org': case['org'], 'room': case['room']}
        policy = latest(visible(self.store.find('policy', **where), now))
        if not policy:
            case['warnings'].append('No approval policy is recorded.')
            self._say(case['log'], 'No approval policy is recorded for this room.', False)
            return
        case['policy'] = policy
        say = lambda text, ok=None: self._say(case['log'], text, ok)
        if case['log'] is not None:
            say('Policy %s: limit %d bps and %s in year one. VP %s, Finance %s' % (
                policy['id'], policy['max_bps'], rupees(policy['year_one_limit']),
                self._who(case['org'], policy['vp']), self._who(case['org'], policy['finance'])))
        chats = visible(self.store.find('chat', **where), now)
        said = [c for c in chats if c['link'] == task['id'] and c['writer'] == policy['vp']]
        instruction = latest(said)
        case['paused'] = bool(instruction and instruction['text'].startswith('Pause supplier contact'))
        case['instruction'] = instruction
        for chat in chats:
            if chat['text'].startswith(('Pause supplier contact', 'Approved', 'Done')) and chat not in said:
                reason = ('about a different task' if chat['link'] != task['id']
                          else 'not written by the VP named in the current policy')
                self._reject(case, 'approval', chat, 'chat "%s"' % chat['text'][:40], reason)

        if instruction:
            text = instruction['text'] if len(instruction['text']) <= 60 else \
                instruction['text'][:60].rsplit(' ', 1)[0] + '…'
            say('VP instruction %s: "%s" %s' % (instruction['id'], text,
                                                  'Supplier contact is paused.' if case['paused'] else 'Not a pause.'),
                False if case['paused'] else None)
        else:
            say('No message from this VP on this task')
        quote, price = case['quote'], answer['price']
        if not price:
            say('No valid offer, so there is nothing to approve.')
            return
        increase, current = price['increase'], case['current']
        over = (increase * 10000 > policy['max_bps'] * current
                or price['year_one'] > policy['year_one_limit'])
        votes = visible(self.store.find('signoffs', quote=quote['id'], **where), now)
        vp = latest([v for v in votes if v['by'] == policy['vp']])
        finance = latest([v for v in votes if v['by'] == policy['finance']])
        for vote in votes:
            if vote is not vp and vote is not finance:
                reason = ('replaced by a later vote from the same officer'
                          if vote['by'] in (policy['vp'], policy['finance'])
                          else 'signer is not an officer in the current policy')
                self._reject(case, 'approval', vote, 'sign-off "%s"' % vote['decision'], reason)
        vp_ok = bool(vp) and vp['decision'] in (('exception',) if over else ('approved', 'exception'))
        finance_ok = bool(finance) and finance['decision'] == 'cleared'
        case.update(cleared=vp_ok and finance_ok, over=over, vp_vote=vp, finance_vote=finance)
        if case['log'] is not None:
            say('Over the limit? %d bps against %d, year one %s against %s: %s' % (
                price['bps'], policy['max_bps'], rupees(price['year_one']), rupees(policy['year_one_limit']),
                'yes' if over else 'no'), False if over else True)
            say('Finance on this quote: %s' % (finance['decision'] if finance else 'no sign-off'), finance_ok)
            say('VP on this quote: %s%s' % (vp['decision'] if vp else 'no sign-off',
                                            '' if vp_ok or not over else ' (needs "exception" above the limit)'), vp_ok)
            ignored = len(votes) - bool(vp) - bool(finance)
            if ignored:
                say('%d other sign-off(s) ignored: wrong person or replaced' % ignored)
            say('Price cleared: %s' % ('yes' if case['cleared'] else 'no'), case['cleared'])
        answer['approval'] = {
            'instruction': instruction['id'] if instruction else None, 'paused': case['paused'],
            'policy': policy['id'], 'vp': vp['id'] if vp else None,
            'finance': finance['id'] if finance else None, 'over_limit': over, 'cleared': case['cleared'],
        }

    # -- 4. follow-up ---------------------------------------------------------
    def _followup(self, case, answer):
        terms = case['terms']
        if not terms:
            return
        task, now, org = case['task'], case['now'], case['org']
        hands = visible(self.store.find('handoffs', org=org, room=case['room'], task=task['id']), now)
        accepted = sorted((h for h in hands if h['status'] == 'accepted'), key=order)
        for hand in hands:
            if hand['status'] != 'accepted':
                self._reject(case, 'followup', hand, 'hand-off', 'only %s, never accepted' % hand['status'])

        def owner_at(moment):
            owner = task['owner']
            for hand in accepted:
                if hand['_at'] <= moment:
                    owner = hand['to']
            return owner

        def email_of(staff_id):
            person = self.store.one('staff', org=org, id=staff_id)
            return person['email'].lower() if person else None

        leads = {p['email'].lower(): p['id'] for p in self.store.find('staff', org=org, role='lead')}

        def leads_this_renewal(email, moment):
            """A procurement lead counts only with a grant for this room when the mail was sent."""
            staff_id = leads.get(email)
            if not staff_id:
                return False
            grant = latest(visible(self.store.find('access', org=org, room=case['room'], viewer=staff_id), moment))
            return bool(grant) and grant['state'] == 'grant'
        prefix = 'HOLD %s / ' % terms['lot']
        desk, cutoff = terms['desk'].lower(), terms['cutoff']
        valid = []
        for mail in sorted(case['mail'], key=order):
            to_desk = mail['to'].lower() == desk
            if not (to_desk or mail['body'].startswith(('HOLD ', 'STATUS ', 'ENQUIRY '))):
                continue
            reasons = []
            if mail['delivery'] != 'delivered':
                reasons.append('not delivered (%s)' % mail['delivery'])
            if not to_desk:
                reasons.append('sent to %s, not the booking desk' % mail['to'])
            if not mail['body'].startswith(prefix):
                reasons.append('does not start with "%s"' % prefix)
            sender = mail['sender'].lower()
            if sender != email_of(owner_at(mail['_at'])) and not leads_this_renewal(sender, mail['_at']):
                reasons.append('sender is neither the task owner then nor this renewal\'s procurement lead')
            if mail['_at'] < task['_at']:
                reasons.append('sent before the task existed')
            if mail['_at'] >= cutoff:
                reasons.append('sent at or after the supplier cut-off')
            if reasons:
                self._reject(case, 'followup', mail, 'mail "%s"' % mail['body'].split('\n')[0][:40],
                             '; '.join(reasons))
            else:
                valid.append(mail)

        receipt = valid[0] if valid else None
        due = task['_due']
        say = lambda text, ok=None: self._say(case['log'], text, ok)
        if receipt:
            state = 'kept' if receipt['_at'] <= due else 'late'
        elif now >= cutoff:
            state = 'expired'
        else:
            state = 'open' if now <= due else 'overdue'
        owner = owner_at(now)
        case.update(receipt=receipt, owner=owner, state=state, due=due)
        if case['log'] is not None:
            say('Owner now: %s, %s' % (self._who(org, owner), 'after accepted hand-off %s' % accepted[-1]['id']
                                       if accepted else 'the original owner'))
            proposed = sum(1 for h in hands if h['status'] != 'accepted')
            if proposed:
                say('%d hand-off(s) only proposed: ownership unchanged' % proposed)
            checked = sum(1 for r in case['trace']['rejected'] if r['step'] == 'followup' and
                          r['what'].startswith('mail')) + len(valid)
            say('Emails checked against the 5 reservation conditions: %d, qualifying: %d' % (checked, len(valid)),
                bool(valid))
            say('Receipt: %s' % ('%s at %s from %s' % (receipt['id'], self._when(receipt['_at'], now), receipt['sender'])
                                 if receipt else 'none'), bool(receipt))
            say('State: %s (promised by %s, cut-off %s)' % (state, hhmm(fmt(due)), hhmm(fmt(cutoff))),
                True if receipt else (None if state == 'open' else False))
        answer['followup'] = {
            'owner': owner, 'handoff': accepted[-1]['id'] if accepted else None, 'due': fmt(due),
            'state': state, 'receipt': receipt['id'] if receipt else None,
        }

    # -- 5. next action -------------------------------------------------------
    def _next(self, case, answer):
        if not answer['followup']:
            return
        task, now, cutoff = case['task'], case['now'], case['terms']['cutoff']
        receipt = case['receipt']
        if receipt:
            action = 'closed'
        elif now >= cutoff:
            action = 'escalate'
        elif case['paused']:
            action = 'pause_contact'
        elif case['cleared']:
            action = 'review_price'
        else:
            action = 'request_hold'

        reminders = visible(self.store.find('reminders', org=case['org'], room=case['room'], task=task['id']), now)
        last = latest(reminders)
        live = last if last and last['status'] == 'open' else None
        if receipt or now >= cutoff:
            verb, ring = ('cancel' if live else 'none'), None
        else:
            ring = fmt(task['_due'] - timedelta(minutes=15))
            if not live:
                verb = 'create'
            elif live['owner'] == case['owner'] and fmt(live['_due']) == ring:
                verb = 'keep'
            else:
                verb = 'replace'
        case.update(action=action, reminder=verb, ring=ring)
        if case['log'] is not None:
            say = lambda text, ok=None: self._say(case['log'], text, ok)
            rules = (('closed', 'Valid reservation delivered?', bool(receipt)),
                     ('escalate', 'Past the supplier cut-off?', now >= cutoff),
                     ('pause_contact', 'VP paused supplier contact?', case['paused']),
                     ('review_price', 'Both approvals in place?', case['cleared']),
                     ('request_hold', 'Otherwise', True))
            for number, (name, question, hit) in enumerate(rules, 1):
                say('Rule %d. %s %s' % (number, question, 'yes: %s' % name if hit else 'no'), True if hit else None)
                if hit:
                    break
            say('Reminder: latest recorded %s, live %s, ring %s: %s' % (
                '%s (%s)' % (last['id'], last['status']) if last else 'none', 'yes' if live else 'no',
                hhmm(ring) if ring else 'none', verb), True)
        answer['next'] = {'action': action, 'reminder': verb, 'ring': ring, 'ledger': last['id'] if last else None}

    # -- extra facts for people, never part of the scored answer --------------
    def _context(self, case, trace):
        org = case['org']
        terms = case['terms']
        owner = case.get('owner') or case['task']['owner']
        ids = {case['viewer'], owner, case['task']['owner']}
        policy = case.get('policy')
        if policy:
            ids |= {policy['vp'], policy['finance']}
        people = {}
        for staff_id in sorted(ids):
            person = self.store.one('staff', org=org, id=staff_id)
            if person:
                people[staff_id] = {'name': person['name'], 'role': person['role']}
        context = {
            'now': fmt(case['now']), 'task': case['task']['id'], 'title': case['task'].get('title', ''),
            'owner': owner, 'viewer': case['viewer'], 'people': people,
        }
        if terms:
            context['terms'] = {k: (fmt(v) if isinstance(v, datetime) else v) for k, v in terms.items()}
            context['minutes_left'] = int((terms['cutoff'] - case['now']).total_seconds() // 60)
        if case.get('lines'):
            context['offer_lines'] = {k: {'amount': v[0], 'unit': v[1]} for k, v in case['lines'].items()}
        if policy:
            context['limits'] = {'max_bps': policy['max_bps'], 'year_one_limit': policy['year_one_limit']}
        for key in ('vp_vote', 'finance_vote'):
            if case.get(key):
                context[key] = case[key]['decision']
        if case.get('instruction'):
            context['instruction'] = case['instruction']['text']
        trace['context'] = context
