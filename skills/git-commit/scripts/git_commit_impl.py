"""Deterministic commit helpers: lint a message, stage hunks, commit and verify."""
import re
import sys

from fastcli import arg, fail, new_hash, parse_args, report, run_all

TYPES = ('feat', 'fix', 'docs', 'style', 'refactor', 'perf', 'test', 'build', 'ci', 'chore', 'revert')
HEADER = r'(?P<type>[^(!:\s]+)(?:\((?P<scope>[^()\s][^()]*)\))?(?P<bang>!)?: (?P<subject>.*)'
# The tree of an empty index in SHA-1 and SHA-256 repositories: what HEAD^{tree} would be before the first commit.
EMPTY_TREES = ('4b825dc642cb6eb9a060e54bf8d69288fbee4904',
               '6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321')


def output(command, result):
    """stdout of a finished git command; stop if it failed. Bytes survive the round trip, so CRLF and
    non-UTF-8 hunks can be applied."""
    code, out, err = result
    if code:
        fail(f'git {command} failed: {err.decode("utf-8", "replace").strip()}', 1)
    return out.decode('utf-8', 'surrogateescape')


def git(*args, input=None):
    return output(args[0], run_all(['git', *args], input=input)[0])


def lint_errors(text, max_header):
    lines = text.rstrip('\n').split('\n')
    header = lines[0]
    if not header.strip():
        return ['header is empty']
    errors = []
    match = re.fullmatch(HEADER, header)
    if not match:
        errors.append('header must match "type(scope)!: subject"')
    else:
        if match['type'] not in TYPES:
            errors.append(f'unknown type {match["type"]!r}; use one of: {", ".join(TYPES)}')
        subject = match['subject']
        if not subject.strip():
            errors.append('subject is empty')
        elif subject.rstrip().endswith('.'):
            errors.append('subject must not end with a period')
    if len(header) > max_header:
        errors.append(f'header is {len(header)} characters; limit is {max_header}')
    if len(lines) > 1 and lines[1].strip():
        errors.append('separate the header from the body with one blank line')
    for line in lines[1:]:
        if line.startswith(('BREAKING CHANGE', 'BREAKING-CHANGE')) and not re.fullmatch(r'BREAKING[ -]CHANGE: \S.*', line):
            errors.append(f'breaking footer must be "BREAKING CHANGE: <description>": {line!r}')
    return errors


def read_message(path):
    if path == '-':
        return sys.stdin.read()
    try:
        with open(path, encoding='utf-8') as file:
            return file.read()
    except (OSError, UnicodeDecodeError) as error:
        fail(f'cannot read {path}: {error}', 1)


def report_lint(text, max_header):
    errors = lint_errors(text, max_header)
    for error in errors:
        report('FAIL', error, sys.stderr)
    return 1 if errors else 0


def cmd_lint(args):
    return report_lint(read_message(args.message), args.max_header)


def file_hunks(path):
    diff = git('diff', '--no-color', '--no-ext-diff', '--src-prefix=a/', '--dst-prefix=b/', '--', path)
    if not diff:
        if run_all(['git', 'ls-files', '--error-unmatch', '--', path])[0][0]:
            fail(f'{path} is untracked; stage the whole file with git add', 1)
        fail(f'no unstaged changes in {path}', 1)
    if diff.count('\ndiff --git ') or not diff.startswith('diff --git '):
        fail(f'{path} must name exactly one file', 1)
    parts = re.split(r'^(?=@@ )', diff, flags=re.MULTILINE)
    if len(parts) < 2:
        fail(f'{path} has no text hunks; stage it with git add', 1)
    return parts[0], parts[1:]


def hunk_id(hunk):
    header, _, body = hunk.partition('\n')
    start = re.match(r'@@ -\S+ \+(\d+)', header)[1]
    return new_hash('sha1', f'{start}\n{body}'.encode('utf-8', 'surrogateescape')).hexdigest()[:7]


def cmd_hunks(args):
    _, hunks = file_hunks(args.path)
    sys.stdout.reconfigure(encoding='utf-8', errors='surrogateescape')
    for hunk in hunks:
        report('HUNK', hunk_id(hunk))
        print(hunk, end='' if hunk.endswith('\n') else '\n')
    return 0


def cmd_stage(args):
    header, hunks = file_hunks(args.path)
    ids = [hunk_id(hunk) for hunk in hunks]
    picks = set(args.hunks.split(','))
    for pick in picks:
        if ids.count(pick) != 1:
            fail(f'hunk {pick!r} is unknown or ambiguous; re-run hunks for current IDs', 1)
    chosen = [hunk for hunk, id_ in zip(hunks, ids) if id_ in picks]
    git('apply', '--cached', input=(header + ''.join(chosen)).encode('utf-8', 'surrogateescape'))
    report('DONE', f'staged {len(chosen)} of {len(hunks)} hunks in {args.path}')
    return 0


def operation_in_progress(refs, tree):
    for ref, found in zip(('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD'), refs):
        if not found.endswith(' missing'):
            return ref
    if tree[0] and git('ls-files', '--unmerged'):  # write-tree refuses an index with conflicts
        return 'unmerged files'
    return None


def cmd_commit(args):
    text = read_message(args.message)
    refs, tree = run_all(['git', 'cat-file', '--batch-check=%(objectname)'], ['git', 'write-tree'],
                         input=b'MERGE_HEAD\nCHERRY_PICK_HEAD\nREVERT_HEAD\nHEAD^{tree}\n')
    *refs, head_tree = output('cat-file', refs).splitlines()
    operation = operation_in_progress(refs, tree)
    if operation:
        fail(f'{operation} found; a merge, cherry-pick, revert, or conflict is in progress', 4)
    if not args.skip_lint and report_lint(text, args.max_header):
        return 1
    tree = output('write-tree', tree).strip()
    if tree == head_tree or (head_tree.endswith(' missing') and tree in EMPTY_TREES):
        fail('nothing staged', 1)
    if run_all(['git', 'commit', '-q', '-F', '-'], input=text.encode(), capture=False)[0][0]:
        fail('git commit failed; inspect the hook output and repository state', 1)
    committed, _, summary = git('log', '-1', '--no-show-signature', '--format=%T%n%h %s').partition('\n')
    report('DONE', f'committed {summary}')
    if committed != tree:
        fail('commit created, but its content differs from the staged content; a hook changed files', 3)
    return 0


MESSAGE = [arg('message', nargs='?', default='-', help='message file; default: stdin'),
           arg('--max-header', type=int, default=72)]
COMMANDS = {
    'lint': ('check a message against Conventional Commits', MESSAGE),
    'hunks': ('list unstaged hunks of one tracked file with stable IDs', [arg('path')]),
    'stage': ('stage hunks by ID, e.g. stage app.py 1a2b3c4,5d6e7f8', [arg('path'), arg('hunks')]),
    'commit': ('lint, commit the index, and verify the result', [*MESSAGE, arg('--skip-lint', action='store_true')]),
}


def main():
    args = parse_args(__doc__, COMMANDS)
    return {'lint': cmd_lint, 'hunks': cmd_hunks, 'stage': cmd_stage, 'commit': cmd_commit}[args.command](args)
