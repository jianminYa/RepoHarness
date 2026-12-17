"""Five local tool handlers for the bundled, trusted Python fixture only."""
import difflib
import hashlib
from pathlib import Path
import subprocess
import sys


PATH = 'shop/shipping.py'
BASE = """def shipping_cents(subtotal):
    return 0 if subtotal > 5000 else 600
"""
FIXED = BASE.replace('> 5000', '>= 5000')
SCHEMA = {
    'search': {'path': {'type': 'string'}, 'query': {'type': 'string'}},
    'read': {'path': {'type': 'string'}, 'start': {'type': 'integer'}, 'end': {'type': 'integer'}},
    'edit': {k: {'type': 'string'} for k in ('path', 'old', 'new')},
    'test': {'case': {'type': 'string'}},
    'finish': {},
}


def create(root):
    path = root / PATH
    path.parent.mkdir(parents=True)
    path.write_text(BASE, encoding='utf-8')


def check_cases(text, cases, timeout=5):
    """Run only the two known fixture versions. No model-provided test program."""
    if text not in (BASE, FIXED):
        raise ValueError('fixture source outside the two reviewed versions')
    program = text + '\nfor subtotal, fee in ' + repr(cases) + ':\n'
    program += '    if shipping_cents(subtotal) != fee: raise SystemExit(1)\n'
    return subprocess.run([sys.executable, '-I', '-S', '-B', '-c', program],
                          timeout=timeout, capture_output=True).returncode


class Session:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.original, self.src = {}, {}
        self.changed, self.seen = set(), set()
        self.history, self.observations = [], []
        self.src[PATH] = self.source(PATH).read_text(encoding='utf-8').splitlines()

    def source(self, path):
        file = self.root / PATH
        if path != PATH or file.resolve() != file or not file.is_file():
            raise ValueError('unknown source path')
        return file

    def patch(self):
        out = ''
        for p, old in self.original.items():
            new = self.source(p).read_text(encoding='utf-8')
            out += ''.join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                                'a/' + p, 'b/' + p))
        return out

    def execute(self, name, args, seconds):
        from runtime_core import check
        check(name, args)
        if name == 'search':
            if not args['query']:
                raise ValueError('empty query')
            found = [f'{p}:{i} {line[:230]}' for p, lines in self.src.items()
                     if args['path'] in p for i, line in enumerate(lines, 1)
                     if args['query'] in line]
            return '\n'.join(found[:20]) or 'No matches'
        if name == 'read':
            p = args['path']
            self.source(p)
            start = max(1, args['start'])
            end = min(start + 99, args['end'])
            rows = []
            for i, line in enumerate(self.src[p][start - 1:end], start):
                rows.append(f'{i} {line}')
                self.seen.add((p, i))
            return f'{p} lines {start}-{end}\n' + '\n'.join(rows)
        if name == 'edit':
            p, old, new = args['path'], args['old'], args['new']
            file = self.source(p)
            text = file.read_text(encoding='utf-8')
            if old.rstrip('\n') == new.rstrip('\n'):
                raise ValueError('Only trailing line breaks changed. Modify the faulty expression or branch.')
            if not old or text.count(old) != 1:
                raise ValueError('old must match exactly once and change')
            updated = text.replace(old, new, 1)
            if updated not in (BASE, FIXED):
                raise ValueError('unreviewed fixture version')
            self.original.setdefault(p, text)
            file.write_text(updated, encoding='utf-8')
            self.src[p] = updated.splitlines()
            self.changed.add(p)
            return f'Edited {p} version {hashlib.sha256(updated.encode()).hexdigest()[:12]}'
        if name == 'test':
            if args['case'] != 'threshold':
                raise ValueError('unknown test')
            text = self.source(PATH).read_text(encoding='utf-8')
            rc = check_cases(text, [(5000, 0)], min(5, seconds))
            return f'test exit={rc}\nthreshold'
        if name == 'finish':
            return 'submitted'
        raise ValueError('unrecognized tool')
