"""AI layer tests. No network: a fake client stands in for Gemini.

They prove the guard rails, not the AI: wrong figures are caught, nothing is sent for a viewer without
access, an AI rewrite that breaks a rule is rejected, and the scored command never loads the AI code.
"""
import subprocess
import sys
import unittest
from pathlib import Path

from renewal.ai import Reviewer, check_draft, claims, plant_mistake
from renewal.engine import Engine
from renewal.explain import Explainer
from renewal.loader import read_folder, read_lines
from renewal.store import Store

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data' / '1000' / 'renewal'
PUNE_Q = 'x29e267e6f08b'


class Fake:
    """Returns a fixed reply and counts calls, like Gemini would but offline."""
    name, model = 'Fake', 'fake-1'

    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def generate(self, system, prompt, schema):
        self.calls += 1
        self.last_prompt = prompt
        return self.reply


class AITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tables, _ = read_folder(DATA)
        questions = list(read_lines(DATA / 'questions.jsonl', []))
        cls.explainer = Explainer(Engine(Store(tables)))
        cls.question = next(q for q in questions if q['id'] == PUNE_Q)
        cls.brief = cls.explainer.brief(cls.question)
        cls.at = cls.question['at']

    def review(self, reply):
        client = Fake(reply)
        return Reviewer(client, cache_dir=None).review(self.brief, self.at), client

    def test_claims_are_normalised(self):
        found = {(k, v) for k, v, _ in claims('INR 58,08,000 is ₹58.08 lakh, +10% or 1000 bps, due 4:12 pm '
                                              '(16:12), see xd45d4a1e193d.')}
        self.assertEqual(found, {('money', 5808000), ('percent', 1000), ('time', '16:12'),
                                 ('id', 'xd45d4a1e193d')})

    def test_true_figures_pass_and_invented_ones_are_caught(self):
        review, _ = self.review({
            'explain': ['The offer is INR 58,08,000 a year, +10% on INR 52,80,000, from quote xd45d4a1e193d.',
                        'The supplier rounded it to 8%.'],
            'risks': ['The buses go at 17:00.', 'The year-one total is INR 61,00,000.'],
            'watch': ['Check the VP pause before anyone writes.', 'Quote x000000000000 is cheaper.'],
            'cards': {'buses': 'Nothing is reserved yet.', 'price': 'The real rise is 12%.',
                      'approval': 'The limit is 6%.', 'owner': 'Arjun must act.'}})
        status = {i['text']: i['status'] for s in review['sections'] for i in s['items']}
        self.assertEqual(status['The offer is INR 58,08,000 a year, +10% on INR 52,80,000, from quote '
                                'xd45d4a1e193d.'], 'verified')
        self.assertEqual(status['The supplier rounded it to 8%.'], 'verified')       # the email's own claim
        self.assertEqual(status['The buses go at 17:00.'], 'verified')
        self.assertEqual(status['The year-one total is INR 61,00,000.'], 'unverified')  # invented sum
        self.assertEqual(status['Quote x000000000000 is cheaper.'], 'unverified')        # invented record
        self.assertEqual(status['Check the VP pause before anyone writes.'], 'plain')
        self.assertEqual(review['cards']['price']['status'], 'unverified')               # 12% is wrong
        self.assertEqual(review['cards']['approval']['status'], 'verified')              # limit 600 bps
        self.assertEqual(review['tally']['unverified'], 3)

    def test_nothing_is_sent_without_access(self):
        outsider = dict(self.question, viewer='nobody-here')
        brief = self.explainer.brief(outsider)
        client = Fake({})
        result = Reviewer(client, cache_dir=None).review(brief, self.at)
        self.assertIn('skipped', result)
        self.assertEqual(client.calls, 0)

    def test_only_engine_results_are_sent(self):
        _, client = self.review({'explain': [], 'risks': [], 'watch': [], 'cards': {}})
        self.assertIn('INR 58,08,000', client.last_prompt)
        self.assertNotIn('"mail"', client.last_prompt)       # no raw tables
        self.assertNotIn('@tamarind', client.last_prompt)    # no staff email addresses

    def test_off_without_a_key(self):
        result = Reviewer(None).review(self.brief, self.at)
        self.assertFalse(result['enabled'])

    def test_same_question_is_asked_once(self):
        client = Fake({'explain': ['x'], 'risks': [], 'watch': [], 'cards': {}})
        reviewer = Reviewer(client, cache_dir=None)
        reviewer.review(self.brief, self.at)
        second = reviewer.review(self.brief, self.at)
        self.assertEqual(client.calls, 1)
        self.assertTrue(second['cached'])

    def test_planted_mistake_is_caught(self):
        review, _ = self.review({'explain': ['The real increase is +10%.'], 'risks': [], 'watch': [],
                                 'cards': {}})
        key, index, text, was, now = plant_mistake(review)
        self.assertEqual((was, now), ('+10%', '+12%'))
        self.assertNotEqual(text, review['sections'][0]['items'][0]['text'])

    def test_draft_rewrite_rules(self):
        draft = next(d for d in self.brief['drafts'] if d['kind'] == 'supplier')['text']
        first = draft.split('\n', 1)[0]
        hold = [l for l in draft.splitlines() if 'until' in l][0]
        good = '%s\n\nHello Kavya,\n\n%s\nThis reserves capacity only and does not accept any price change.' % (
            first, hold)
        self.assertTrue(all(c['ok'] for c in check_draft(good, draft, self.brief)))
        cases = {
            'drops the HOLD line': good.replace(first, 'Hello'),
            'accepts the price': good.replace('does not accept any price change', 'we accept the new price'),
            'adds a figure': good + '\nWe can stretch to INR 58,08,000.',
            'leaks a limit': good + '\nOur policy limit is tight.',
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertFalse(all(c['ok'] for c in check_draft(text, draft, self.brief)))

    def test_scored_command_never_loads_the_ai(self):
        code = ('import sys, io, contextlib; from renewal.cli import main\n'
                'with contextlib.redirect_stdout(io.StringIO()): main(["solve", %r])\n'
                'print("renewal.ai" in sys.modules)' % str(DATA))
        out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.stdout.strip().splitlines()[-1], 'False', out.stderr)


if __name__ == '__main__':
    unittest.main()
