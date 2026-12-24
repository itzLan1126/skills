"""Watch agents running in Rex panes and print one event line per change.

Usage:
  watch.py --agent NAME BLOCK REPORT [--agent ...] [--repo DIR [--branch NAME] [--allow GLOB] ... [--read-only]]
           [--stall SECONDS] [--interval SECONDS]

Events (stdout, one per line):
  [REPORT] <name>: <status line>    report file's last non-empty line starts with "STATUS:"; only "STATUS: DONE" is success
  [ATTENTION] <name>: <line>        the agent reports a blocked status (OSC 7501), or the pane may show a
                                    trust/permission/login/update prompt (capture to confirm)
  [STALLED] <name>: pane unchanged for <n>s (no report yet)
  [EXITED] <name>: exit <code>      agent process ended before its report had a STATUS line
  [GONE] <name>: <rex error>        pane can no longer be captured
  [OUT-OF-SCOPE] <path>             changed file in --repo matching no --allow glob (fnmatch; * crosses /);
                                    a move reports both paths; a path with line breaks, tabs, or outer spaces is quoted;
                                    with --read-only, paths already changed at launch are flagged only if their
                                    content, executable bit, or symlink target changes again
  [BRANCH] <expected> -> <current>  --repo is no longer on --branch
  [HEAD] <launch> -> <current>      with --read-only, HEAD moved (a commit, reset, or checkout) since launch
  [FINISHED] done=<names> other=<names>

Exit: 0 every report says STATUS: DONE; 1 some agent is BLOCKED, EXITED or GONE;
      2 bad arguments (missing --repo for --branch/--allow/--read-only, --repo not a git repository, non-positive times,
        duplicate agent names).
"""
import os
import re
import stat
import sys
import time

from fastcli import arg, build_parser, fail, new_hash, one_line, parse_args, report, run_all

PROMPT = (r'do you trust|trust this folder\?|requesting permission|do you want to|would you like to|press enter to confirm'
          r'|update available|not signed in|not eligible|hooks are new or changed|\(y/n\)')
TAIL = 15


def status_line(report):
    try:
        with open(report, encoding='utf-8', errors='replace') as file:
            lines = [line.strip() for line in file.read().splitlines() if line.strip()]
    except FileNotFoundError:
        return None
    return lines[-1] if lines and lines[-1].startswith('STATUS:') else None


def rex_json(result):
    """The object a `rex block call` printed, or {} if it failed or printed something else."""
    import json
    code, out, _ = result
    try:
        value = {} if code else json.loads(out)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def exit_code(info):
    last = info.get('last_exit')
    if last is None or info.get('child') is not None:
        return None
    return last.get('exit_code') if isinstance(last, dict) else last


def blocked(status):
    """Text of a blocked OSC 7501 record the agent reported, or None."""
    for record in status.get('records') or []:
        if record.get('state') == 'blocked':
            return ' '.join(str(record[k]) for k in ('kind', 'msg') if record.get(k)) or 'blocked'
    return None


class Agent:
    def __init__(self, name, block, report):
        self.name, self.block, self.report = name, block, report
        self.screen = self.prompt = self.succeeded = None
        self.since, self.stalled = time.monotonic(), False

    def queries(self):
        call = ['rex', 'block', 'call', '-b', self.block]
        return [['rex', 'capture', '-b', self.block, '--trim'], [*call, 'program_status'], [*call, 'process']]

    def reported(self):
        """Emit REPORT if the report has its STATUS line."""
        line = status_line(self.report)
        if line:
            self.succeeded = line == 'STATUS: DONE'
            report('REPORT', f'{self.name}: {line}')
        return bool(line)

    def update(self, stall, capture, status, process):
        """Emit events from the results of queries()."""
        code, out, err = capture
        if code:
            if not status_line(self.report):
                self.succeeded = False
                reason = (err or out).decode('utf-8', 'replace').strip() or f'rex exit {code}'
                report('GONE', f'{self.name}: {reason}')
            return
        screen = out.decode('utf-8', 'replace')
        hits = [row.strip() for row in screen.splitlines()[-TAIL:] if re.search(PROMPT, row, re.I)]
        prompt = blocked(rex_json(status)) or (hits[-1] if hits else None)
        if prompt and prompt != self.prompt:
            report('ATTENTION', f'{self.name}: {prompt}')
        self.prompt = prompt
        now = time.monotonic()
        if screen != self.screen:
            self.screen, self.since, self.stalled = screen, now, False
        elif not self.stalled and now - self.since >= stall:
            self.stalled = True
            report('STALLED', f'{self.name}: pane unchanged for {int(now - self.since)}s')
        code = exit_code(rex_json(process))
        if code is not None and not status_line(self.report):  # else the report landed as the process exited
            self.succeeded = False
            report('EXITED', f'{self.name}: exit {code}')


def fingerprint(repo, path):
    file = os.path.join(repo, path)
    try:
        mode = os.lstat(file).st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        return 'link', os.readlink(file)
    if not stat.S_ISREG(mode):
        return 'other'
    with open(file, 'rb') as content:
        return bool(mode & stat.S_IXUSR), new_hash('sha1', content.read()).hexdigest()


class Repo:
    def __init__(self, path, branch, allow, read_only):
        self.path, self.branch, self.allow, self.read_only = path, branch, allow, read_only
        self.baseline, self.flagged = None, set()
        self.launch_head = self.branch_seen = self.head_seen = None

    def query(self):
        # Without --no-optional-locks a background `git status` can hold index.lock and make an agent's git fail.
        return ['git', '-C', self.path, '--no-optional-locks', 'status', '--porcelain=v2', '--branch',
                '--no-ahead-behind', '-z', '--untracked-files=all', '--no-renames']

    def allowed(self, path):
        from fnmatch import fnmatch
        return any(fnmatch(path, glob) for glob in self.allow)

    def check(self, result):
        """Emit BRANCH, HEAD, and OUT-OF-SCOPE events for changes since the last pass, from the result of query()."""
        code, out, err = result
        if code and self.baseline is None:
            usage_error(f'--repo {self.path} is not a git repository')
        if code:
            fail(f'git status failed: {err.decode("utf-8", "replace").strip()}', 1)
        branch, head, changed = parse_status(out.decode('utf-8', 'surrogateescape'))
        if self.baseline is None:
            self.baseline = {path: fingerprint(self.path, path) for path in changed} if self.read_only else {}
            self.launch_head = head
        if self.branch:
            if branch != self.branch and branch != self.branch_seen:
                report('BRANCH', f'{self.branch} -> {branch or "(detached)"}')
            self.branch_seen = branch
        if self.read_only:
            if head != self.launch_head and head != self.head_seen:
                report('HEAD', f'{self.launch_head[:12]} -> {head[:12]}')
            self.head_seen = head
        for path in sorted((changed | self.baseline.keys()) - self.flagged):
            if self.allowed(path):
                continue
            if path in self.baseline and fingerprint(self.path, path) == self.baseline[path]:
                continue
            self.flagged.add(path)
            report('OUT-OF-SCOPE', path if path == one_line(path) else repr(path))


def parse_status(text):
    """(branch or '', commit or '(none)', changed paths) from `git status --porcelain=v2 --branch -z`."""
    branch, head, changed = '', '(none)', set()
    for entry in text.split('\0'):
        kind = entry[:2]
        if entry.startswith('# branch.oid ') and entry[13:] != '(initial)':
            head = entry[13:]
        elif entry.startswith('# branch.head ') and entry[14:] != '(detached)':
            branch = entry[14:]
        elif kind in ('1 ', 'u '):  # the path follows 8 fields, or 10 for an unmerged entry
            changed.add(entry.split(' ', 8 if kind == '1 ' else 10)[-1])
        elif kind == '? ':
            changed.add(entry[2:])
    return branch, head, changed


SPEC = [
    arg('--agent', nargs=3, action='append', required=True, default=[], metavar=('NAME', 'BLOCK', 'REPORT')),
    arg('--repo'),
    arg('--branch'),
    arg('--allow', action='append', default=[]),
    arg('--read-only', action='store_true'),
    arg('--stall', type=float, default=300),
    arg('--interval', type=float, default=15),
]


def usage_error(message):
    build_parser(__doc__, SPEC).error(message)


def main():
    sys.stdout.reconfigure(line_buffering=True, errors='surrogateescape')
    args = parse_args(__doc__, SPEC)
    if (args.branch or args.allow or args.read_only) and not args.repo:
        usage_error('--branch, --allow and --read-only need --repo')
    if args.stall <= 0 or args.interval <= 0:
        usage_error('--stall and --interval must be positive')
    names = [name for name, _, _ in args.agent]
    if len(set(names)) != len(names):
        usage_error('--agent names must be unique')

    agents = [Agent(*agent) for agent in args.agent]
    repo = Repo(args.repo, args.branch, args.allow, args.read_only) if args.repo else None
    if args.read_only:
        repo.check(run_all(repo.query())[0])  # the launch state must not include anything the agents do from here on
    while True:
        # Reports are read before `git status` starts, so the edits of an agent that reported are always seen.
        waiting = [agent for agent in agents if agent.succeeded is None and not agent.reported()]
        results = run_all(*([repo.query()] if repo else []), *(query for agent in waiting for query in agent.queries()))
        if repo:
            repo.check(results.pop(0))
        for i, agent in enumerate(waiting):
            agent.update(args.stall, *results[3 * i:3 * i + 3])
        if repo and any(agent.succeeded is not None for agent in waiting):
            repo.check(run_all(repo.query())[0])  # an agent ended without a report, maybe after that `git status`
        if all(agent.succeeded is not None for agent in agents):
            done = [agent.name for agent in agents if agent.succeeded]
            other = [agent.name for agent in agents if not agent.succeeded]
            report('FINISHED', f'done={",".join(done) or "-"} other={",".join(other) or "-"}')
            return 1 if other else 0
        time.sleep(args.interval)
