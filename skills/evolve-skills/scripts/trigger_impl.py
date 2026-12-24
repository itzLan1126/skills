"""`verify.py trigger`: ask real `claude -p` runs whether a description makes the skill fire."""
from collections import deque
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import time

from fastcli import fail, report
from skill_source_impl import read_bytes, runs_root, write_text
from verify_impl import frontmatter, load_json

PARALLEL = 4  # each run waits seconds for the model; more at once risks rate limits, which count as errors


def skill_hit(event, name):
    """True if a stream-json event contains a Skill tool_use whose skill names the temp command."""
    if isinstance(event, dict):
        if event.get('type') == 'tool_use' and event.get('name') == 'Skill':
            return name in str((event.get('input') or {}).get('skill', ''))
        return any(skill_hit(v, name) for v in event.values())
    if isinstance(event, list):
        return any(skill_hit(v, name) for v in event)
    return False


class Attempt:
    """One `claude -p` run in a project that holds only its own temporary command."""

    def __init__(self, claude, proj, skill, query, timeout):
        self.proj, self.proc, self.buf, self.valid = proj, None, b'', False
        self.name = f"{skill['name']}-{os.urandom(4).hex()}"
        self.command = f'{proj}/.claude/commands/{self.name}.md'
        try:
            write_text(self.command,
                       f"---\nname: {self.name}\ndescription: {json.dumps(skill['description'])}\n---\n")
            # --permission-mode manual + --permission-prompts none: anything that would ask for permission is denied
            # (documented in `claude --help`), so a real history prompt cannot edit files or run commands.
            self.proc = subprocess.Popen([claude, '-p', query, '--output-format', 'stream-json', '--verbose',
                                          '--permission-mode', 'manual', '--permission-prompts', 'none'], cwd=proj,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, start_new_session=True)
        except BaseException:
            self.stop()
            raise
        self.deadline = time.monotonic() + timeout

    def read(self):
        """Take the output that is ready. 'hit', 'miss' or 'error' once that settles the run, else None."""
        chunk = os.read(self.proc.stdout.fileno(), 65536)
        if not chunk:
            try:
                code = self.proc.wait(timeout=max(self.deadline - time.monotonic(), 0.1))
            except subprocess.TimeoutExpired:
                code = 0
            return 'error' if code else self.unsettled()
        *lines, self.buf = (self.buf + chunk).split(b'\n')
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            self.valid = True
            if skill_hit(event, self.name):
                return 'hit'
        return None

    def unsettled(self):
        """The outcome when the output ends or time runs out without a hit."""
        return 'miss' if self.valid else 'error'

    def stop(self):
        if self.proc:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            self.proc.wait()
            self.proc.stdout.close()
        if os.path.lexists(self.command):
            os.unlink(self.command)


def attempt_all(claude, projects, skill, queries, timeout):
    """'hit', 'miss' or 'error' (non-zero exit, or no valid stream-json at all) per query, one run per project at a
    time."""
    outcomes, waiting, free, active = [None] * len(queries), deque(enumerate(queries)), list(projects), {}
    with selectors.DefaultSelector() as ready:
        try:
            while waiting or active:
                while waiting and free:
                    index, query = waiting.popleft()
                    try:
                        attempt = Attempt(claude, free[-1], skill, query, timeout)
                    except OSError as error:
                        report('WARN', f'could not start {claude}: {error}', sys.stderr)
                        outcomes[index] = 'error'
                        continue
                    active[index] = attempt
                    free.pop()
                    ready.register(attempt.proc.stdout, selectors.EVENT_READ, index)
                if not active:
                    break
                left = min(attempt.deadline for attempt in active.values()) - time.monotonic()
                for key, _ in ready.select(max(left, 0)):
                    outcomes[key.data] = active[key.data].read()
                for index, attempt in list(active.items()):
                    if outcomes[index] is None and time.monotonic() >= attempt.deadline:
                        outcomes[index] = attempt.unsettled()
                    if outcomes[index]:
                        ready.unregister(attempt.proc.stdout)
                        free.append(active.pop(index).proj)
                        attempt.stop()
        finally:
            for attempt in active.values():
                attempt.stop()
    return outcomes


def run_trigger(args):
    run, root = os.path.realpath(args.run), runs_root()
    if not run.startswith(root + os.sep):
        fail(f'--run must be a run directory under {root}, so the temporary project stays out of user repos')
    claude = shutil.which('claude')
    if not claude:
        fail('`claude` is not on PATH, so the T2 trigger test cannot run; skip T2 and say so in the report')
    meta, error = frontmatter(read_bytes(args.skill_md).decode()) if os.path.isfile(args.skill_md) \
        else (None, f'{args.skill_md} not found')
    if error or not isinstance(meta.get('name'), str) or not isinstance(meta.get('description'), str):
        fail(error or f'{args.skill_md} needs a name and a description')
    queries = load_json(args.queries)
    if not isinstance(queries, list) or not all(isinstance(q, dict) and isinstance(q.get('query'), str)
                                                and isinstance(q.get('should_trigger'), bool) for q in queries):
        fail('--queries must be a JSON array of {"query": str, "should_trigger": bool}')
    texts = [q['query'] for q in queries for _ in range(args.runs)]
    projects = [f'{run}/trigger/proj' + (f'-{n}' if n > 1 else '') for n in range(1, PARALLEL + 1)]
    projects = projects[:max(len(texts), 1)]
    for proj in projects:
        os.makedirs(f'{proj}/.claude/commands', exist_ok=True)
    outcomes = attempt_all(claude, projects, meta, texts, args.timeout)
    results = []
    for i, q in enumerate(queries):
        own = outcomes[i * args.runs:(i + 1) * args.runs]
        hits, errors = own.count('hit'), own.count('error')
        results.append({'query': q['query'], 'should_trigger': q['should_trigger'], 'hits': hits, 'errors': errors,
                        'runs': args.runs,
                        'pass': errors == 0 and (hits / args.runs >= 0.5) == q['should_trigger']})
    write_text(f'{run}/trigger-result.json', json.dumps(results, ensure_ascii=False, indent=2) + '\n')
    summary = {}
    for label, want in (('positive', True), ('negative', False)):
        group = [r for r in results if r['should_trigger'] == want]
        summary[label] = {'passed': sum(r['pass'] for r in group), 'total': len(group)}
    errors = sum(r['errors'] for r in results)
    print(json.dumps({**summary, 'errors': errors, 'result': f'{run}/trigger-result.json'}, indent=2))
    if errors:
        report('ERROR', f'{errors} run(s) failed to start or produced no stream-json; those queries are not counted as '
               'misses. Check `claude -p` works in a terminal.', sys.stderr)
        return 1
    return 0
