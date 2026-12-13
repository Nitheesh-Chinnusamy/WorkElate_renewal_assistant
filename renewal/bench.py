"""Measure the baseline and our entry on the same machine.

Each run is a separate process doing the full job: load files, answer every question,
write the output. Peak memory is the process's peak working set (Windows) or max RSS.
"""
import json
import platform
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = 3


def one_run(folder, baseline):
    with tempfile.TemporaryDirectory() as tmp:
        stats, out = Path(tmp) / 'stats.json', Path(tmp) / 'out.jsonl'
        command = [sys.executable, '-m', 'renewal', 'solve', str(folder), '--stats', str(stats)]
        if baseline:
            command.append('--baseline')
        with out.open('w', encoding='utf-8') as handle:
            subprocess.run(command, stdout=handle, check=True, cwd=ROOT)
        check = subprocess.run([sys.executable, str(ROOT / 'check.py'), 'renewal', folder.parent.name, str(out)],
                               capture_output=True, text=True)
        points = next((line.split('|')[-1].strip() for line in check.stdout.splitlines()
                       if line.startswith('Correct groups')), '?')
        return json.loads(stats.read_text(encoding='utf-8')), points


def run():
    rows = []
    for size in ('1000', '10000'):
        folder = ROOT / 'data' / size / 'renewal'
        for label, baseline in (('Baseline (scan every file per lookup)', True), ('Entry (indexed by company and room)', False)):
            runs = [one_run(folder, baseline) for _ in range(RUNS)]
            stats = [r[0] for r in runs]
            rows.append({
                'people': size, 'approach': label,
                'seconds': statistics.median(s['run_seconds'] for s in stats),
                'peak_mib': statistics.median(s['peak_mib'] for s in stats),
                'update_ms': statistics.median(s['update_ms'] for s in stats),
                'update_rows': stats[0]['update_rows_read'], 'rows_read': stats[0]['rows_read'],
                'points': runs[0][1],
            })
            print('measured', size, label, file=sys.stderr)
    print('Machine: %s, %s, Python %s. Median of %d runs each.\n' % (
        platform.platform(), platform.processor() or platform.machine(), platform.python_version(), RUNS))
    print('| People | Approach | Total seconds | Peak memory in MiB | Time after one update | Records read per run | Checker points |')
    print('| ---: | --- | ---: | ---: | ---: | ---: | ---: |')
    for r in rows:
        print('| {:,} | {} | {:.2f} | {:.1f} | {:.2f} ms ({:,} records) | {:,} | {} |'.format(
            int(r['people']), r['approach'], r['seconds'], r['peak_mib'], r['update_ms'], r['update_rows'],
            r['rows_read'], r['points']))
