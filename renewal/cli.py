"""Command line for the renewal assistant.

    python -m renewal solve    <folder> [--baseline] [--stats FILE]   scored JSON Lines on stdout
    python -m renewal explain  <folder> <question-id>                 readable answer with evidence
    python -m renewal timeline <folder> <task-id>                     the afternoon, stop by stop
    python -m renewal replay   <folder> <question-id>                 same request twice, one reminder
    python -m renewal serve    [folder] [--port 8000]                 demo web app
    python -m renewal bench                                           baseline vs entry, both sizes
"""
import argparse
import json
import sys
import time
from pathlib import Path

from .engine import GROUPS, Engine
from .explain import Explainer, describe_changes, print_brief, print_log, timeline_stops
from .ledger import Ledger
from .loader import read_folder, read_lines
from .store import Store
from .timeutil import hhmm

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / 'data' / '1000' / 'renewal'


def find_folder(folder):
    """The folder holding questions.jsonl. Pointed one or two levels too high, we look inside, and say so."""
    folder = Path(folder)
    if not folder.is_dir():
        sys.exit('Folder not found: %s' % folder)
    if (folder / 'questions.jsonl').is_file():
        return folder
    found = sorted({p.parent for pattern in ('*/questions.jsonl', '*/*/questions.jsonl') for p in folder.glob(pattern)})
    if len(found) == 1:
        print('Using %s (the folder inside that holds questions.jsonl)' % found[0], file=sys.stderr)
        return found[0]
    if found:
        sys.exit('%s holds more than one data set. Choose one:\n  %s' % (folder, '\n  '.join(map(str, found))))
    sys.exit('No questions.jsonl in %s or the folders inside it. Point at the folder that holds questions.jsonl '
             'and the record files.' % folder)


def load(folder):
    """Read a folder once. Exit with a clear message instead of a traceback."""
    folder = find_folder(folder)
    try:
        tables, warnings = read_folder(folder)
        questions = list(read_lines(folder / 'questions.jsonl', warnings))
    except OSError as error:
        sys.exit('Could not read input: %s' % error)
    return tables, questions, warnings


def answer_all(engine, questions):
    """One bad question or record must not lose the rest of the run."""
    for question in questions:
        try:
            yield engine.decide(question)[0]
        except Exception as error:  # reported, never hidden
            print('question %s not answered: %r' % (question.get('id'), error), file=sys.stderr)
            yield dict({group: None for group in GROUPS}, q=question.get('id'))


def cmd_solve(args):
    from .perf import peak_memory_mib, time_after_update
    start = time.perf_counter()
    tables, questions, warnings = load(args.folder)
    engine = Engine(Store(tables, indexed=not args.baseline, warnings=warnings))
    out = sys.stdout
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        out = args.out.open('w', encoding='utf-8', newline='\n')
    for answer in answer_all(engine, questions):
        out.write(json.dumps(answer) + '\n')
    out.flush()
    if args.out:
        out.close()
        print('Wrote %d answers to %s' % (len(questions), args.out), file=sys.stderr)
    for warning in engine.store.warnings[:20]:
        print('warning:', warning, file=sys.stderr)
    if args.stats:
        stats = {'questions': len(questions), 'run_seconds': time.perf_counter() - start,
                 'rows_read': engine.store.rows_read, 'peak_mib': peak_memory_mib()}
        stats['update_ms'], stats['update_rows_read'] = time_after_update(engine, questions)
        args.stats.write_text(json.dumps(stats), encoding='utf-8')


def explainer_for(folder):
    tables, questions, warnings = load(folder)
    return Explainer(Engine(Store(tables, warnings=warnings))), questions


def find_question(questions, question_id):
    question = next((q for q in questions if q['id'] == question_id), None)
    if not question:
        sys.exit('Unknown question ID: %s' % question_id)
    return question


def cmd_explain(args):
    explainer, questions = explainer_for(args.folder)
    brief = explainer.brief(find_question(questions, args.question))
    print_brief(brief)
    if args.log:
        print_log(brief)


def cmd_timeline(args):
    explainer, questions = explainer_for(args.folder)
    task = next((t for t in explainer.store.tables['tasks'] if t['id'] == args.task), None)
    viewer = next((q['viewer'] for q in questions if q['task'] == args.task), None)
    if not task or not viewer:
        sys.exit('No questions were asked about task %s' % args.task)
    stops = timeline_stops(explainer.store, args.task, questions)
    ledger, previous = Ledger(), None
    ledger.seed(explainer.store, task['org'], args.task, stops[0])
    for at in stops:
        brief = explainer.brief(explainer.question(args.task, viewer, at))
        if brief['answer']['next']:
            ledger.apply(task['org'], args.task, brief['answer']['next'], brief['answer']['followup']['owner'])
        print('%s  %s   [live reminders: %d]' % (hhmm(at), brief.get('headline', ''),
                                                 ledger.count(task['org'], args.task)))
        for note in describe_changes(previous, brief):
            print('        - ' + note)
        previous = brief


def cmd_replay(args):
    explainer, questions = explainer_for(args.folder)
    question = find_question(questions, args.question)
    ledger = Ledger()
    ledger.seed(explainer.store, question['org'], question['task'], question['at'])
    print('Live reminders before: %d' % ledger.count(question['org'], question['task']))
    for attempt in (1, 2):
        brief = explainer.brief(question)
        nxt = brief['answer']['next']
        changed = bool(nxt) and ledger.apply(question['org'], question['task'], nxt,
                                             brief['answer']['followup']['owner'])
        print('Attempt %d: next=%s reminder=%s -> board changed: %s, live reminders: %d' % (
            attempt, nxt and nxt['action'], nxt and nxt['reminder'], changed,
            ledger.count(question['org'], question['task'])))


def cmd_serve(args):
    import webbrowser
    from http.server import ThreadingHTTPServer
    from .web.server import Demo, make_handler
    args.folder = find_folder(args.folder)
    demo = Demo(args.folder)

    class Server(ThreadingHTTPServer):  # one thread per request, so a slow AI call never blocks the page
        daemon_threads = True
        # Windows lets a second server share a busy port, so an old one would keep answering.
        allow_reuse_address = sys.platform != 'win32'

    try:
        server = Server(('127.0.0.1', args.port), make_handler(demo))
    except OSError:
        sys.exit('Port %d is busy, probably an earlier server. Stop it with Ctrl+C in its terminal, '
                 'or use --port %d.' % (args.port, args.port + 1))
    url = 'http://127.0.0.1:%d' % args.port
    print('Renewal assistant running at %s  (data: %s). Press Ctrl+C to stop.' % (url, args.folder))
    ai = demo.reviewer.status()
    print('AI reviewer: ' + ('on, %s %s' % (ai['provider'], ai['model']) if ai['enabled'] else ai['reason']))
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


def cmd_ai(args):
    """Check the AI reviewer end to end on the first question: key, model, reply and claim check."""
    from .ai import AIError, Reviewer, make_client
    reviewer = Reviewer(make_client())
    status = reviewer.status()
    if not status['enabled']:
        sys.exit(status['reason'] + ' Put GEMINI_API_KEY=... in Renewal/.env or the environment.')
    tables, questions, warnings = load(args.folder)
    question = next(q for q in questions if q['id'] == args.question) if args.question else questions[0]
    brief = Explainer(Engine(Store(tables, warnings=warnings))).brief(question)
    print('Asking %s %s about %s at %s ...' % (status['provider'], status['model'], question['task'], question['at']))
    try:
        review = reviewer.review(brief, question['at'])
    except AIError as error:
        sys.exit('AI reviewer failed: %s' % error)
    if review.get('skipped'):
        sys.exit(review['skipped'])
    marks = {'verified': '[verified]', 'plain': '[no figures]', 'unverified': '[NOT IN ENGINE]'}
    for section in review['sections']:
        print('\n' + section['title'].upper())
        for item in section['items']:
            print('  %-15s %s' % (marks[item['status']], item['text']))
    print('\nCARD NOTES')
    for key, item in review['cards'].items():
        print('  %-15s %-9s %s' % (marks[item['status']], key, item['text']))
    print('\n%(verified)d verified, %(plain)d without figures, %(unverified)d not backed by the engine' % review['tally']
          + ('  (from cache)' if review['cached'] else '  (%d ms)' % review['ms']))


def cmd_bench(args):
    from .bench import run
    run()


def build_parser():
    cli = argparse.ArgumentParser(prog='python -m renewal', description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest='command', required=True)

    p = sub.add_parser('solve', help='answer every question as JSON Lines')
    p.add_argument('folder', type=Path, help='directory containing questions.jsonl and the record files')
    p.add_argument('--out', type=Path, help='write answers to this file (safe in Windows PowerShell, unlike ">")')
    p.add_argument('--baseline', action='store_true', help='no indexes: scan every file for every lookup')
    p.add_argument('--stats', type=Path, help='also write timing and memory figures to this JSON file')
    p.set_defaults(run=cmd_solve)

    p = sub.add_parser('explain', help='readable answer for one question')
    p.add_argument('folder', type=Path)
    p.add_argument('question')
    p.add_argument('--log', action='store_true', help='also print the engine log: every step, in order')
    p.set_defaults(run=cmd_explain)

    p = sub.add_parser('timeline', help='move the clock through the afternoon for one task')
    p.add_argument('folder', type=Path)
    p.add_argument('task')
    p.set_defaults(run=cmd_timeline)

    p = sub.add_parser('replay', help='answer the same request twice')
    p.add_argument('folder', type=Path)
    p.add_argument('question')
    p.set_defaults(run=cmd_replay)

    p = sub.add_parser('serve', help='start the demo web app')
    p.add_argument('folder', nargs='?', type=Path, default=PILOT)
    p.add_argument('--port', type=int, default=8000)
    p.add_argument('--no-browser', action='store_true')
    p.set_defaults(run=cmd_serve)

    p = sub.add_parser('ai', help='check the optional AI reviewer (Gemini) on one question')
    p.add_argument('folder', nargs='?', type=Path, default=PILOT)
    p.add_argument('question', nargs='?', help='question id; default: the first question')
    p.set_defaults(run=cmd_ai)

    p = sub.add_parser('bench', help='measure baseline and entry at both sizes')
    p.set_defaults(run=cmd_bench)
    return cli


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.run(args)
