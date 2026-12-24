#!/usr/bin/env python3
"""Watch agents running in Rex panes and print one event line per change.

Usage:
  watch.py --agent NAME BLOCK REPORT [--agent ...] [--repo DIR [--branch NAME] [--allow GLOB] ... [--read-only]]
           [--stall SECONDS] [--interval SECONDS]

Events (stdout, one per line):
  REPORT <name>: <status line>      report file's last non-empty line starts with "STATUS:"; only "STATUS: DONE" is success
  ATTENTION <name>: <line>          the agent reports a blocked status (OSC 7501), or the pane may show a
                                    trust/permission/login/update prompt (capture to confirm)
  STALLED <name>: pane unchanged for <n>s (no report yet)
  EXITED <name>: exit <code>        agent process ended before its report had a STATUS line
  GONE <name>: <rex error>          pane can no longer be captured
  OUT-OF-SCOPE <path>               changed file in --repo matching no --allow glob (fnmatch; * crosses /);
                                    a move reports both paths; a path containing a newline is printed quoted;
                                    with --read-only, paths already changed at launch are flagged only if their
                                    content, executable bit, or symlink target changes again
  BRANCH <expected> -> <current>    --repo is no longer on --branch
  HEAD <launch> -> <current>        with --read-only, HEAD moved (a commit, reset, or checkout) since launch
  FINISHED done=<names> other=<names>

Exit: 0 every report says STATUS: DONE; 1 some agent is BLOCKED, EXITED or GONE;
      2 bad arguments (missing --repo for --branch/--allow/--read-only, --repo not a git repository, non-positive times,
        duplicate agent names).
"""
import argparse
import fnmatch
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

PROMPT = re.compile(
    r'do you trust|trust this folder\?|requesting permission|do you want to|would you like to|press enter to confirm'
    r'|update available|not signed in|not eligible|hooks are new or changed|\(y/n\)', re.I)
TAIL = 15


def rex(*args):
    result = subprocess.run(['rex', *args], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or f'rex exit {result.returncode}')
    return result.stdout


def status_line(report):
    try:
        lines = [line.strip() for line in Path(report).read_text(encoding='utf-8', errors='replace').splitlines() if line.strip()]
    except FileNotFoundError:
        return None
    return lines[-1] if lines and lines[-1].startswith('STATUS:') else None


def exit_code(block):
    try:
        info = json.loads(rex('block', 'call', '-b', block, 'process'))
    except (RuntimeError, ValueError):
        return None
    last = info.get('last_exit')
    if last is None or info.get('child') is not None:
        return None
    return last.get('exit_code') if isinstance(last, dict) else last


def blocked(block):
    """Text of a blocked OSC 7501 record the agent reported, or None."""
    try:
        records = json.loads(rex('block', 'call', '-b', block, 'program_status')).get('records') or []
    except (RuntimeError, ValueError):
        return None
    for record in records:
        if record.get('state') == 'blocked':
            return ' '.join(str(record[k]) for k in ('kind', 'msg') if record.get(k)) or 'blocked'
    return None


def git(repo, *args):
    return subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True, check=True).stdout


@dataclass
class Agent:
    name: str
    block: str
    report: str
    screen: str | None = None
    since: float = field(default_factory=time.monotonic)
    stalled: bool = False
    prompt: str | None = None
    succeeded: bool | None = None

def poll(agent, stall):
    line = status_line(agent.report)
    if line:
        agent.succeeded = line == 'STATUS: DONE'
        print(f'REPORT {agent.name}: {line}')
        return
    try:
        screen = rex('capture', '-b', agent.block, '--trim')
    except RuntimeError as error:
        if not status_line(agent.report):
            agent.succeeded = False
            print(f'GONE {agent.name}: {error}')
        return
    
    hits = [row.strip() for row in screen.splitlines()[-TAIL:] if PROMPT.search(row)]
    prompt = blocked(agent.block) or (hits[-1] if hits else None)
    if prompt and prompt != agent.prompt:
        print(f'ATTENTION {agent.name}: {prompt}')
    agent.prompt = prompt
    now = time.monotonic()
    if screen != agent.screen:
        agent.screen, agent.since, agent.stalled = screen, now, False
    elif not agent.stalled and now - agent.since >= stall:
        agent.stalled = True
        print(f'STALLED {agent.name}: pane unchanged for {int(now - agent.since)}s')
    code = exit_code(agent.block)
    if code is not None and not status_line(agent.report):  # else the report landed as the process exited
        agent.succeeded = False
        print(f'EXITED {agent.name}: exit {code}')


def changed_paths(repo):
    # Without --no-optional-locks this can hold index.lock and make an agent's git fail.
    status = git(repo, '--no-optional-locks', 'status', '--porcelain', '-z', '--untracked-files=all', '--no-renames')
    return {entry[3:] for entry in status.split('\0') if entry[3:]}


def fingerprint(repo, path):
    file = Path(repo) / path
    try:
        mode = file.lstat().st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        return 'link', os.readlink(file)
    if not stat.S_ISREG(mode):
        return 'other'
    return bool(mode & stat.S_IXUSR), hashlib.sha1(file.read_bytes()).hexdigest()


def head(repo):
    return subprocess.run(['git', '-C', repo, 'rev-parse', '-q', '--verify', 'HEAD'],
                          capture_output=True, text=True).stdout.strip() or None


@dataclass
class Repo:
    path: str
    branch: str | None
    allow: list[str]
    baseline: dict = field(default_factory=dict)
    flagged: set = field(default_factory=set)
    branch_seen: str | None = None
    launch_head: str | None = None
    head_seen: str | None = None

    def check(self):
        """Emit BRANCH, HEAD, and OUT-OF-SCOPE events for changes since the last pass."""
        if self.branch:
            current = git(self.path, 'branch', '--show-current').strip()
            if current != self.branch and current != self.branch_seen:
                print(f'BRANCH {self.branch} -> {current or "(detached)"}')
            self.branch_seen = current
        if self.launch_head:
            current = head(self.path) or '(none)'
            if current != self.launch_head and current != self.head_seen:
                print(f'HEAD {self.launch_head[:12]} -> {current[:12]}')
            self.head_seen = current
        changed = changed_paths(self.path)
        for path in changed | self.baseline.keys():
            if path in self.flagged or any(fnmatch.fnmatch(path, g) for g in self.allow):
                continue
            if path in self.baseline and fingerprint(self.path, path) == self.baseline[path]:
                continue
            self.flagged.add(path)
            print(f'OUT-OF-SCOPE {path!r}' if '\n' in path else f'OUT-OF-SCOPE {path}')


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--agent', nargs=3, action='append', required=True, metavar=('NAME', 'BLOCK', 'REPORT'))
    parser.add_argument('--repo')
    parser.add_argument('--branch')
    parser.add_argument('--allow', action='append', default=[])
    parser.add_argument('--read-only', action='store_true')
    parser.add_argument('--stall', type=float, default=300)
    parser.add_argument('--interval', type=float, default=15)
    args = parser.parse_args()
    if (args.branch or args.allow or args.read_only) and not args.repo:
        parser.error('--branch, --allow and --read-only need --repo')
    if args.repo and subprocess.run(['git', '-C', args.repo, 'rev-parse'], capture_output=True).returncode:
        parser.error(f'--repo {args.repo} is not a git repository')
    if args.stall <= 0 or args.interval <= 0:
        parser.error('--stall and --interval must be positive')
    names = [name for name, _, _ in args.agent]
    if len(set(names)) != len(names):
        parser.error('--agent names must be unique')
    return args


def main():
    sys.stdout.reconfigure(line_buffering=True)
    args = parse_args()
    agents = [Agent(*agent) for agent in args.agent]
    repo = Repo(args.repo, args.branch, args.allow) if args.repo else None
    if repo and args.read_only:
        repo.baseline = {path: fingerprint(repo.path, path) for path in changed_paths(repo.path)}
        repo.launch_head = head(repo.path) or '(none)'
    while True:
        for agent in agents:
            if agent.succeeded is None:
                poll(agent, args.stall)
        if repo:
            repo.check()
        if all(agent.succeeded is not None for agent in agents):
            done = [agent.name for agent in agents if agent.succeeded]
            other = [agent.name for agent in agents if not agent.succeeded]
            print(f'FINISHED done={",".join(done) or "-"} other={",".join(other) or "-"}')
            return 1 if other else 0
        time.sleep(args.interval)


if __name__ == '__main__':
    sys.exit(main())
