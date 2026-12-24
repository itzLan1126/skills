"""Map a diff into review units with stable IDs, extract units verbatim, and check agenda coverage."""
import os
import re
import sys

from fastcli import arg, build_parser, fail, new_hash, parse_args, report, run_all

GIT = ['git', '-c', 'core.quotepath=false', '-c', 'diff.autoRefreshIndex=false']  # never write the index
# --submodule=short: a user's diff.submodule=log|diff would replace the gitlink patch with a summary.
DIFF = [*GIT, 'diff', '--no-color', '--no-ext-diff', '--submodule=short', '--no-relative', '-M', '-U3', '--src-prefix=a/', '--dst-prefix=b/']
BUDGET = 400
PARALLEL = 8  # `git diff` processes at a time for untracked files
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


def output(command, result, ok=(0,)):
    """stdout of a finished git command; stop if it failed."""
    code, out, err = result
    if code not in ok:
        fail(f'git {command} failed: {err.decode("utf-8", "replace").strip()}')
    # Bytes in, surrogateescape out: non-UTF-8 content and CRLF survive verbatim.
    return out.decode('utf-8', 'surrogateescape')


def read_changes(target, staged):
    """(files, description) for a target. Moves to the top of the worktree, which untracked paths are relative to."""
    # The queries are independent, so they run at once; results are checked in the order a reader would run them.
    sep = next((sep for sep in ('...', '..') if sep in (target or '')), None)
    refs = [ref or 'HEAD' for ref in target.split(sep, 1)] if sep else ['HEAD' if target is None else target]
    commands = [[*GIT, 'rev-parse', *option, '--verify', '--quiet', '--short', f'{ref}^{{commit}}']
                for ref, option in zip(refs, (['--show-toplevel'], []))]
    commands.append([*DIFF, '-p', '--raw', '-z', *(['--cached'] if staged else []), target or 'HEAD', '--'])
    if sep == '...':
        commands.append([*GIT, 'merge-base', *refs])
    if not sep:
        commands.append([*GIT, 'ls-files', '-z', '-t', '--unmerged', *([] if staged else ['--others']),
                         '--exclude-standard', '--full-name', ':/'])
    *resolved, diff, extra = [*run_all(*commands), *([None] if sep == '..' else [])]
    top, _, first = os.fsdecode(resolved[0][1]).removesuffix('\n').rpartition('\n')
    if resolved[0][0]:
        if not first:
            fail(f'not a git repository: {os.getcwd()}')
        fail(f'invalid ref: {refs[0]}')
    if sep and resolved[1][0]:
        fail(f'invalid ref: {refs[1]}')
    os.chdir(top)

    if sep:
        base = first
        if sep == '...':
            base = output('merge-base', extra).strip()
            base = 'merge-base ' + output('rev-parse', run_all([*GIT, 'rev-parse', '--short', base])[0]).strip()
        return tracked_files(output('diff', diff)), f'{target} ({base}..{resolved[1][1].decode().strip()})'
    entries = [entry for entry in output('ls-files', extra).split('\0') if entry]
    # git diff shows a conflict as "* Unmerged path" (--staged) or a marker-filled edit (worktree).
    unmerged = sorted({entry.split('\t', 1)[1] for entry in entries if entry[0] == 'M'})
    if unmerged:
        fail(f'unmerged path: {", ".join(unmerged)}; resolve the conflict before reviewing')
    files = tracked_files(output('diff', diff)) + untracked_files(sorted(entry[2:] for entry in entries))
    return files, f'{"index" if staged else "worktree"} vs {target or "HEAD"} {first}'


def matches(name, glob):
    """fnmatchcase for globs whose only wildcard is `*`, without compiling a regex per glob."""
    first, *rest = glob.split('*')
    if not rest:
        return name == glob
    if not name.startswith(first) or not name.endswith(rest[-1]):
        return False
    start, end = len(first), len(name) - len(rest[-1])
    for part in rest[:-1]:
        found = name.find(part, start, max(end, 0))
        if found < 0:
            return False
        start = found + len(part)
    return start <= end


def category(path):
    *dirs, base = path.split('/')
    for name, globs, segments in CATEGORIES:
        if any(matches(base, g) for g in globs) or segments & set(dirs):
            return name
    return 'code'


def risks(path, status, cat, binary):
    base, low = path.rsplit('/', 1)[-1], path.lower()
    tags = []
    if path.startswith('.github/workflows/') or base in ('.gitlab-ci.yml', 'Jenkinsfile'):
        tags.append('ci')
    tags += [tag for tag, words in KEYWORDS if any(w in low for w in words)]
    if any(matches(base, g) for g in DEPS):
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
        self.adds = sum(hunk.count('\n+') for hunk in self.hunks)
        self.dels = sum(hunk.count('\n-') for hunk in self.hunks)
        self.binary = not self.hunks and bool(re.search(r'^Binary files .* differ$', self.header, re.MULTILINE))
        self.cat = category(path)
        self.risks = risks(path, status, self.cat, self.binary)
        self.hash = new_hash('sha256', patch.encode('utf-8', 'surrogateescape')).hexdigest()[:8]
        self.units = []  # (id, label, text to extract)


def quote(name):
    """Git's C-style quoting of a patch header path; core.quotepath=false leaves non-ASCII alone."""
    if not re.search(r'[\x00-\x1f"\\\x7f]', name):
        return name
    escapes = {'\a': 'a', '\b': 'b', '\t': 't', '\n': 'n', '\v': 'v', '\f': 'f', '\r': 'r', '"': '"', '\\': '\\'}
    return '"' + ''.join(f'\\{escapes[c]}' if c in escapes else f'\\{ord(c):03o}' if c < ' ' or c == '\x7f'
                         else c for c in name) + '"'


def tracked_files(diff):
    # One call, one snapshot: NUL-separated raw entries, an empty field, then the patch text.
    raw, _, patch = diff.partition('\0\0')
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


def untracked_files(paths):
    patches = {}  # a nested repository ("sub/") yields no patch
    regular = [path for path in paths if not path.endswith('/')]
    for i in range(0, len(regular), PARALLEL):
        batch = regular[i:i + PARALLEL]
        results = run_all(*[[*DIFF, '--no-index', '--', '/dev/null', path] for path in batch])
        for path, result in zip(batch, results):
            patches[path] = output('diff', result, ok=(0, 1))  # --no-index exits 1 when files differ
    return [File('??', path, path, patches.get(path, '')) for path in paths]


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
    return new_hash('sha256', fingerprint.encode('utf-8', 'surrogateescape')).hexdigest()[:12]


def print_map(files, description):
    review = [f for f in files if f.cat != 'generated']
    skim = [f for f in files if f.cat == 'generated']
    adds, dels = sum(f.adds for f in review), sum(f.dels for f in review)
    report('SUMMARY', f'target: {description} · patch {global_hash(files)}')
    report('SUMMARY', f'reviewable: {adds + dels} lines (+{adds} −{dels}) in {plural(len(review))}'
           f' · skim: {plural(len(skim))} ({sum(f.adds + f.dels for f in skim)} lines)')
    if adds + dels > BUDGET:
        report('WARN', f'over budget: {adds + dels} reviewable lines > {BUDGET} — split into rounds')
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
    problems = [('missing', [i for i in known if i not in given]),
                ('duplicate', list(dict.fromkeys(i for i in ids if ids.count(i) > 1))),
                ('unknown', list(dict.fromkeys(i for i in ids if i not in known)))]
    problems = [f'{name}: {",".join(items)}' for name, items in problems if items]
    for problem in problems:
        report('FAIL', problem)
    if not problems:
        report('PASS', 'coverage: complete')
    return 1 if problems else 0


SPEC = [
    arg('target', nargs='?', help='REV, A..B, or A...B; default: worktree and index vs HEAD'),
    arg('--staged', action='store_true', help='index vs HEAD, no untracked files'),
    arg('--extract', metavar='IDS', group=('mode', False), help='print these units verbatim, in order'),
    arg('--check-coverage', metavar='IDS', group=('mode', False), help='compare these IDs with the map'),
    arg('--expect', metavar='HASH', help='stop unless the map still has this global hash'),
]


def main():
    args = parse_args(__doc__, SPEC)
    if args.staged and args.target:
        build_parser(__doc__, SPEC).error('give either --staged or TARGET, not both')
    sys.stdout.reconfigure(encoding='utf-8', errors='surrogateescape')

    files, description = read_changes(args.target, args.staged)
    if not files:
        report('NOTE', f'empty diff: {description}', sys.stderr)
        return 1
    assign_ids(files)
    current = global_hash(files)
    if args.expect is not None and args.expect != current:
        fail(f'map changed: expected {args.expect}, now {current}; rerun the map')
    if args.extract is not None:
        extract(files, parse_ids(args.extract))
        return 0
    if args.check_coverage is not None:
        return check_coverage(files, parse_ids(args.check_coverage))
    print_map(files, description)
    return 0

