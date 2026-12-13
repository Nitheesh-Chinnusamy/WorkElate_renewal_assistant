"""Money and percentage formatting for people. Arithmetic stays in whole rupees."""
import re


def rupees(amount):
    """Indian digit grouping: 5808000 -> INR 58,08,000."""
    sign, digits = ('-' if amount < 0 else ''), str(abs(amount))
    head, tail = digits[:-3], digits[-3:]
    head = re.sub(r'(\d)(?=(\d\d)+$)', r'\1,', head)
    return sign + 'INR ' + (head + ',' if head else '') + tail


def percent(bps):
    return ('%+.2f' % (bps / 100)).rstrip('0').rstrip('.') + '%'
