"""Measurement helpers: peak memory and the cost of answering again after an update."""
import statistics
import sys
import time

from .documents import read_terms
from .timeutil import fmt, parse_time


def peak_memory_mib():
    """Peak resident memory of this process, without extra packages."""
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in (
                    'PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage',
                    'QuotaPeakNonPagedPoolUsage', 'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(
            wintypes.HANDLE(ctypes.windll.kernel32.GetCurrentProcess()), ctypes.byref(counters), counters.cb)
        return counters.PeakWorkingSetSize / 2 ** 20 if ok else None
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (2 ** 20 if sys.platform == 'darwin' else 2 ** 10)


def time_after_update(engine, questions, samples=5):
    """Add one new email to a task room, then answer the same question again."""
    timings, reread = [], []
    for question in questions:
        task = engine.store.one('tasks', org=question['org'], id=question['task'])
        contract = task and engine.store.one('documents', org=task['org'], id=task['source'])
        terms = contract and read_terms(contract)
        if not (terms and terms['desk'] and engine.decide(question)[0]['followup']):
            continue
        now = parse_time(question['at'])
        update = {'id': 'probe-%d' % len(timings), 'org': task['org'], 'room': task['room'], 'at': fmt(now),
                  'sender': 'probe@tamarind.example', 'to': terms['desk'], 'body': 'STATUS probe',
                  'delivery': 'delivered', 'files': []}
        start = time.perf_counter()
        engine.store.add('mail', update)
        before = engine.store.rows_read
        engine.decide(question)
        timings.append(time.perf_counter() - start)
        reread.append(engine.store.rows_read - before)
        if len(timings) == samples:
            break
    if not timings:
        return None, None
    return statistics.median(timings) * 1000, int(statistics.median(reread))
