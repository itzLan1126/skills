#!/usr/bin/env python3
# Usage: review_map.py [TARGET] [--extract IDS | --check-coverage IDS] [--expect HASH]
#   TARGET: (none) worktree+index vs HEAD plus untracked | --staged | REV (vs worktree, plus untracked) | A..B | A...B
#   IDS: one comma-separated argument, e.g. H1,H2,U1
#   --expect HASH: exit 2 without output unless the map's global hash ("patch <hash>") still equals HASH
# Exit codes: 0 done (incl. coverage: complete), 1 empty diff or incomplete coverage, 2 usage error, bad ref, not a repo.
"""Map a diff into review units with stable IDs, extract units verbatim, and check agenda coverage."""
import argparse
from fnmatch import fnmatchcase
import hashlib
import os
import re
import subprocess
import sys

GIT = ['git', '-c', 'core.quotepath=false', '-c', 'diff.autoRefreshIndex=false']  # never write the index
# --submodule=short: a user's diff.submodule=log|diff would replace the gitlink patch with a summary.
DIFF = ['diff', '--no-color', '--no-ext-diff', '--submodule=short', '-M', '-U3', '--src-prefix=a/', '--dst-prefix=b/']
BUDGET = 400
LOCKS = {'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'uv.lock', 'poetry.lock', 'Cargo.lock',
         'Podfile.lock', 'go.sum'}
CATEGORIES = [  # (category, basename globs, directory segments); first hit wins
    ('generated', ['bun.lock*', '*.min.*', '*.pb.*', '*.generated.*', *LOCKS],
     {'dist', 'build', 'vendor', 'node_modules'}),
    ('test', ['test_*', '*_test.*', '*.test.*', '*.spec.*', '*Tests.swift'], {'tests', 'test', '__tests__'}),
    ('docs', ['*.md'], {'docs'}),
    ('config', ['*.yml', '*.yaml', '*.toml', '*.json', '*.ini', '.env*', 'Dockerfile'], set()),
]
KEYWORDS = [('migration', ('migration', 'migrate')),  # ponytail: substring match, so "tokenizer" hits auth
            ('auth', ('auth', 'login', 'permission', 'session', 'token', 'crypto', 'secret')),
            ('money', ('billing', 'payment', 'invoice', 'checkout'))]
DEPS = ['package.json', 'requirements*.txt', 'pyproject.toml', 'Package.swift', 'Podfile', 'build.gradle*',
        'pom.xml', 'go.mod', 'Cargo.toml']


def fail(message):
    print(f'error: {message}', file=sys.stderr)
    sys.exit(2)


def git(*args, ok=(0,)):
    result = subprocess.run([*GIT, *args], capture_output=True)
    if result.returncode not in ok:
        fail(f'git {args[0]} failed: {result.stderr.decode("utf-8", "replace").strip()}')
    # Bytes in, surrogateescape out: non-UTF-8 content and CRLF survive verbatim.
    return result.stdout.decode('utf-8', 'surrogateescape')


def short(ref):
    result = subprocess.run([*GIT, 'rev-parse', '--verify', '--quiet', '--short', f'{ref}^{{commit}}'],
                            capture_output=True, text=True)
    if result.returncode:
        fail(f'invalid ref: {ref}')
    return result.stdout.strip()


def resolve(target, staged):
    """Return (diff args, include untracked, description)."""
    if staged:
        return ['--cached', 'HEAD', '--'], False, f'index vs HEAD {short("HEAD")}'
    if target is None:
        return ['HEAD', '--'], True, f'worktree vs HEAD {short("HEAD")}'
    for sep in ('...', '..'):
        if sep in target:
            a, b = target.split(sep, 1)
            sa, sb = short(a or 'HEAD'), short(b or 'HEAD')
            base = f'merge-base {short(git("merge-base", a or "HEAD", b or "HEAD").strip())}' if sep == '...' else sa
            return [target, '--'], False, f'{target} ({base}..{sb})'
    return [target, '--'], True, f'worktree vs {target} {short(target)}'


def category(path):
    *dirs, base = path.split('/')
    for name, globs, segments in CATEGORIES:
        if any(fnmatchcase(base, g) for g in globs) or segments & set(dirs):
            return name
    return 'code'


def risks(path, status, cat, binary):
    base, low = path.rsplit('/', 1)[-1], path.lower()
    tags = []
    if path.startswith('.github/workflows/') or base in ('.gitlab-ci.yml', 'Jenkinsfile'):
        tags.append('ci')
    tags += [tag for tag, words in KEYWORDS if any(w in low for w in words)]
    if any(fnmatchcase(base, g) for g in DEPS):
        tags.append('deps')
    if status == 'D' and cat in ('code', 'config'):
        tags.append('deleted-source')
    if status == 'D' and cat == 'test':
        tags.append('deleted-test')
    if binary:
        tags.append('binary')
    return tags


class File:
    def __init__(self, status, path, display, patch):
        self.status, self.path, self.display, self.patch = status, path, display, patch
        parts = re.split(r'^(?=@@ )', patch, flags=re.MULTILINE)
        self.header, self.hunks = parts[0], parts[1:]
        body = [line for hunk in self.hunks for line in hunk.split('\n')[1:]]
        self.adds = sum(line.startswith('+') for line in body)
        self.dels = sum(line.startswith('-') for line in body)
        self.binary = not self.hunks and bool(re.search(r'^Binary files .* differ$', self.header, re.MULTILINE))
        self.cat = category(path)
        self.risks = risks(path, status, self.cat, self.binary)
        self.hash = hashlib.sha256(patch.encode('utf-8', 'surrogateescape')).hexdigest()[:8]
        self.units = []  # (id, label, text to extract)


def quote(name):
    """Git's C-style quoting of a patch header path; core.quotepath=false leaves non-ASCII alone."""
    if not re.search(r'[\x00-\x1f"\\\x7f]', name):
        return name
    escapes = {'\a': 'a', '\b': 'b', '\t': 't', '\n': 'n', '\v': 'v', '\f': 'f', '\r': 'r', '"': '"', '\\': '\\'}
    return '"' + ''.join(f'\\{escapes[c]}' if c in escapes else f'\\{ord(c):03o}' if c < ' ' or c == '\x7f'
                         else c for c in name) + '"'


def tracked_files(diff_args):
    # One call, one snapshot: NUL-separated raw entries, an empty field, then the patch text.
    raw, _, patch = git(*DIFF, '-p', '--raw', '-z', *diff_args).partition('\0\0')
    fields = raw.split('\0') if raw else []
    patches = re.split(r'^(?=diff --git )', patch, flags=re.MULTILINE)[1:]
    files, i, p = [], 0, 0
    while i < len(fields):
        status = fields[i].split()[-1][0]
        old, new = (fields[i + 1], fields[i + 2]) if status in 'RC' else (fields[i + 1],) * 2
        i += 3 if status in 'RC' else 2
        head = f'diff --git {quote("a/" + old)} {quote("b/" + new)}\n'
        # Pair by header: a stat-only entry (index not refreshed, content same) has no patch;
        # a type change (file <-> symlink) has two, deletion then addition.
        while p < len(patches) and patches[p].startswith(head):
            files.append(File(status, new, f'{old} → {new}' if status in 'RC' else new, patches[p]))
            p += 1
            if status != 'T':
                break
    if p != len(patches):
        fail(f'{len(patches) - p} patches match no changed path (unmerged files?)')
    return files


def untracked_files():
    paths = sorted(p for p in git('ls-files', '--others', '--exclude-standard', '-z').split('\0') if p)
    # --no-index exits 1 when files differ; a nested repository ("sub/") yields no patch.
    return [File('??', p, p, '' if p.endswith('/') else git(*DIFF, '--no-index', '--', '/dev/null', p, ok=(0, 1)))
            for p in paths]


def assign_ids(files):
    counts = {}

    def next_id(letter):
        counts[letter] = counts.get(letter, 0) + 1
        return f'{letter}{counts[letter]}'

    for f in files:
        if f.cat == 'generated':
            f.units = [(next_id('G'), '', f.patch)]
        elif f.binary:
            f.units = [(next_id('B'), '', f.patch)]
        elif f.status == '??' and f.patch:
            f.units = [(next_id('U'), 'new file', f.patch)]
        elif not f.hunks:
            label = 'nested repository, not diffed' if f.status == '??' else '; '.join(
                line for line in f.header.split('\n')[1:] if line and not line.startswith(('index ', 'similarity ')))
            f.units = [(next_id('E'), label, f.patch)]
        else:
            for hunk in f.hunks:
                m = re.match(r'(@@ -\S+ \+\S+ @@) ?(.*)', hunk)
                f.units.append((next_id('H'), m[1] + (f' near {m[2]}' if m[2] else ''), hunk))


def plural(n):
    return f'{n} file' if n == 1 else f'{n} files'


def counts(f):
    return ' '.join(s for s in (f.adds and f'+{f.adds}', f.dels and f'−{f.dels}') if s)


def global_hash(files):
    # IDs are part of the fingerprint: staging a new file keeps its patch bytes but renumbers the units.
    fingerprint = ''.join(f'{f.path}\0{f.hash}\0{",".join(u[0] for u in f.units)}\n' for f in files)
    return hashlib.sha256(fingerprint.encode('utf-8', 'surrogateescape')).hexdigest()[:12]


def print_map(files, description):
    review = [f for f in files if f.cat != 'generated']
    skim = [f for f in files if f.cat == 'generated']
    adds, dels = sum(f.adds for f in review), sum(f.dels for f in review)
    print(f'target: {description} · patch {global_hash(files)}')
    print(f'reviewable: {adds + dels} lines (+{adds} −{dels}) in {plural(len(review))}'
          f' · skim: {plural(len(skim))} ({sum(f.adds + f.dels for f in skim)} lines)')
    if adds + dels > BUDGET:
        print(f'over budget: {adds + dels} reviewable lines > {BUDGET} — split into rounds')
    width = max(len(f.display) for f in files)
    cwidth = max(len(counts(f)) for f in files)
    for f in files:
        line = f'{f.status:<4}{f.display:<{width}} {counts(f):<{cwidth}}  {f.cat:<10} #{f.hash}'
        if f.risks:
            line += f'  risk: {", ".join(f.risks)}'
        if f.cat == 'generated':
            line += '  (skim)'
        print(line)
        for unit_id, label, _ in f.units:
            print(f'    {unit_id} {label}'.rstrip())


def parse_ids(text):
    ids = [part.strip() for part in text.split(',')]
    if not all(ids):
        fail(f'bad ID list: {text!r}; use one comma-separated argument like H1,H2,U1')
    return ids


def extract(files, ids):
    units = {unit_id: (f, unit_id[0] == 'H', text) for f in files for unit_id, _, text in f.units}
    unknown = [i for i in ids if i not in units]
    if unknown:
        fail(f'unknown ID: {",".join(unknown)}; re-run the map for current IDs')
    previous = None
    for unit_id in ids:
        f, is_hunk, text = units[unit_id]
        # A hunk needs its file header; repeat it only when the previous unit came from another file.
        if is_hunk and previous is not f:
            sys.stdout.write(f.header)
        sys.stdout.write(text)
        previous = f if is_hunk else None


def check_coverage(files, ids):
    known = [unit_id for f in files for unit_id, _, _ in f.units]
    given = set(ids)
    report = [('missing', [i for i in known if i not in given]),
              ('duplicate', list(dict.fromkeys(i for i in ids if ids.count(i) > 1))),
              ('unknown', list(dict.fromkeys(i for i in ids if i not in known)))]
    lines = [f'{name}: {",".join(items)}' for name, items in report if items]
    print('\n'.join(lines) if lines else 'coverage: complete')
    return 1 if lines else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', nargs='?', help='REV, A..B, or A...B; default: worktree and index vs HEAD')
    parser.add_argument('--staged', action='store_true', help='index vs HEAD, no untracked files')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--extract', metavar='IDS', help='print these units verbatim, in order')
    mode.add_argument('--check-coverage', metavar='IDS', help='compare these IDs with the map')
    parser.add_argument('--expect', metavar='HASH', help='stop unless the map still has this global hash')
    args = parser.parse_args()
    if args.staged and args.target:
        parser.error('give either --staged or TARGET, not both')
    sys.stdout.reconfigure(encoding='utf-8', errors='surrogateescape')

    top = subprocess.run(['git', 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
    if top.returncode:
        fail(f'not a git repository: {os.getcwd()}')
    os.chdir(top.stdout.removesuffix('\n'))
    diff_args, with_untracked, description = resolve(args.target, args.staged)
    if '..' not in (args.target or ''):  # targets that read the index or worktree
        # git diff shows a conflict as "* Unmerged path" (--staged) or a marker-filled edit (worktree).
        unmerged = sorted({e.split('\t', 1)[1] for e in git('ls-files', '--unmerged', '-z').split('\0') if e})
        if unmerged:
            fail(f'unmerged path: {", ".join(unmerged)}; resolve the conflict before reviewing')
    files = tracked_files(diff_args) + (untracked_files() if with_untracked else [])
    if not files:
        print(f'empty diff: {description}', file=sys.stderr)
        return 1
    assign_ids(files)
    current = global_hash(files)
    if args.expect is not None and args.expect != current:
        print(f'map changed: expected {args.expect}, now {current}; rerun the map', file=sys.stderr)
        return 2
    if args.extract is not None:
        extract(files, parse_ids(args.extract))
        return 0
    if args.check_coverage is not None:
        return check_coverage(files, parse_ids(args.check_coverage))
    print_map(files, description)
    return 0


if __name__ == '__main__':
    sys.exit(main())
