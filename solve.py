"""Answer every question in a data folder:  python3 solve.py <folder> > answers.jsonl

Shortcut for `python -m renewal solve`. See `python -m renewal --help` for the other commands.
"""
import sys

from renewal.cli import main

if __name__ == '__main__':
    main(['solve'] + sys.argv[1:])
