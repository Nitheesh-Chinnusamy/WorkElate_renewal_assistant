"""Read charges and booking terms from contract and quotation text."""
import re

from .timeutil import parse_time


CHARGE = re.compile(r'^\s*(.+?)\s*\|\s*INR\s+([\d,]+)\s*\|\s*(month|year|once)\s*$')
KNOWN_CHARGES = {'Fleet', 'Dispatch', 'Mobilisation', 'Optional GPS', 'Refundable deposit',
                 'Standby vehicles', 'Service credit', 'One-time fit-out'}


def charges(document):
    """Read `label | INR amount | unit` lines. Returns (charges, unreadable, unknown labels)."""
    found, unreadable, unknown = {}, [], []
    for line in document['text'].split('\n'):
        match = CHARGE.match(line)
        if match:
            label = match[1]
            found[label] = (int(match[  2].replace(',', '')), match[3])
            if label not in KNOWN_CHARGES:
                unknown.append(label)
        elif 'INR' in line and '|' in line:
            unreadable.append(line)
    return found, unreadable, unknown


def yearly(found, label):
    amount, unit = found.get(label, (0, 'year'))
    return amount * 12 if unit == 'month' else amount


def read_terms(contract):
    """Pull the booking terms out of the signed contract. Missing terms stay None."""
    text = contract['text']

    def grab(pattern):
        match = re.search(pattern, text)
        return match[1] if match else None

    terms = {
        'lot': grab(r'Schedule\s+([\w-]+?)\.'),
        'sender': grab(r'Only offers from\s+(\S+@\S+?)\s+count'),
        'desk': grab(r'Write to\s+(\S+@\S+?)\s+before'),
        'cutoff': None,
        'hold_until': None,
        'buses': grab(r'to keep\s+(\d+)\s+buses'),
    }
    for key, pattern in (('cutoff', r'Write to\s+\S+\s+before\s+(\S+?)\s+to keep'),
                         ('hold_until', r'buses available until\s+(\S+?)\.\s')):
        value = grab(pattern)
        try:
            terms[key] = parse_time(value) if value else None
        except ValueError:
            pass
    title = [part.strip() for part in re.sub(r'\s+SIGNED$', '', contract.get('title', '')).split('/')]
    terms['city'], terms['supplier'], terms['shift'] = (title + ['', '', ''])[:3] if len(title) >= 3 else ('', '', '')
    terms['shift'] = re.sub(r'\s+renewal$', '', terms['shift'])
    return terms
