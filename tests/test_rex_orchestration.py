"""watch.py against a fake `rex` on PATH and a temp git repo."""
from pathlib import Path
import os
import queue
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest

SKILL_DIR = Path(os.environ.get('SKILL_DIR') or Path(__file__).resolve().parents[1] / 'skills' / 'rex-orchestration')
SCRIPT = SKILL_DIR / 'scripts' / 'watch.py'

# Fake rex: `capture -b B` prints <state>/<B>.screen; `block call -b B M` prints <state>/<B>.<M> (process, program_status).
FAKE_REX = textwrap.dedent('''\
    #!/usr/bin/env python3
    import os, sys
    from pathlib import Path
    args = sys.argv[1:]
    block = args[args.index('-b') + 1].replace(':', '_')
    state = Path(os.environ['FAKE_REX_STATE'])
    if args[0] == 'capture':
        hook = state / (block + '.oncapture')
        if hook.exists():
            target, content = hook.read_text().split('\\n', 1)
            Path(target).write_text(content)
            sys.exit('block closed')
        f = state / (block + '.screen')
        if not f.exists():
            sys.exit('block not found')
        print(f.read_text(), end='')
    elif args[:2] == ['block', 'call']:
        f = state / (block + '.' + args[-1])
        default = {'process': '{"last_exit": null, "child": {"pid": 1}}', 'program_status': '{"records": []}'}
        print(f.read_text() if f.exists() else default[args[-1]])
    ''')


class Watcher:
    """A running watch.py whose stdout lines can be awaited instead of slept for."""

    def __init__(self, proc):
        self.proc, self.lines, self.queue = proc, [], queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.queue.put(line.rstrip('\n'))
        self.queue.put(None)

    def expect(self, prefix, timeout=10):
        """Return once any line so far starts with prefix; fail after timeout."""
        deadline = time.monotonic() + timeout
        while not any(line.startswith(prefix) for line in self.lines):
            line = self.queue.get(timeout=max(0, deadline - time.monotonic()))
            if line is None:
                raise AssertionError(f'watcher exited before {prefix!r}: {self.lines}')
            self.lines.append(line)

    def finish(self, timeout=10):
        self.proc.wait(timeout=timeout)
        while (line := self.queue.get(timeout=timeout)) is not None:
            self.lines.append(line)
        return '\n'.join(self.lines)


class WatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'rex').write_text(FAKE_REX)
        (bin_dir / 'rex').chmod(0o755)
        self.state = self.root / 'state'
        self.state.mkdir()
        self.env = {**os.environ, 'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
                    'FAKE_REX_STATE': str(self.state), 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
                    'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
                    'GIT_COMMITTER_EMAIL': 't@t'}

    def pane(self, block, text):
        (self.state / (block.replace(':', '_') + '.screen')).write_text(text)

    def exited(self, block, code, child='null'):
        (self.state / (block.replace(':', '_') + '.process')).write_text(f'{{"last_exit": {{"exit_code": {code}}}, "child": {child}}}')

    def report(self, name, text):
        path = self.root / f'{name}-report.md'
        path.write_text(text)
        return path

    def agent(self, name, block):
        return ['--agent', name, block, str(self.root / f'{name}-report.md')]

    def run_watch(self, *args, timeout=10):
        return subprocess.run([sys.executable, str(SCRIPT), '--interval', '0.05', *args], env=self.env,
                              capture_output=True, text=True, timeout=timeout)

    def start_watch(self, *args):
        proc = subprocess.Popen([sys.executable, str(SCRIPT), '--interval', '0.05', *args], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return Watcher(proc)

    def test_all_done_exits_zero(self):
        self.pane('block:a', 'working\n')
        self.pane('block:b', 'working\n')
        self.report('claude', '# Report\nchanged x\n\nSTATUS: DONE\n\n')
        self.report('gemini', 'notes\nSTATUS: DONE')
        r = self.run_watch(*self.agent('claude', 'block:a'), *self.agent('gemini', 'block:b'))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('[REPORT] claude: STATUS: DONE', r.stdout)
        self.assertIn('[REPORT] gemini: STATUS: DONE', r.stdout)
        self.assertIn('[FINISHED] done=claude,gemini other=-', r.stdout)

    def test_status_only_counts_on_last_line_of_report(self):
        self.pane('block:a', '> ...last line must be STATUS: DONE\n')
        self.report('claude', 'STATUS: DONE\nstill writing...\n')
        watch = self.start_watch('--stall', '0.1', *self.agent('claude', 'block:a'))
        watch.expect('[STALLED] claude')
        self.report('claude', 'final\nSTATUS: DONE\n')
        out = watch.finish()
        self.assertEqual(watch.proc.returncode, 0)
        self.assertEqual(out.count('[REPORT] claude'), 1)

    def test_blocked_and_exited_exit_one(self):
        self.pane('block:a', 'x\n')
        self.pane('block:b', 'Traceback\n')
        self.report('claude', 'STATUS: BLOCKED spec section missing\n')
        self.exited('block:b', 3)
        r = self.run_watch(*self.agent('claude', 'block:a'), *self.agent('codex', 'block:b'))
        self.assertEqual(r.returncode, 1)
        self.assertIn('[REPORT] claude: STATUS: BLOCKED spec section missing', r.stdout)
        self.assertIn('[EXITED] codex: exit 3', r.stdout)
        self.assertIn('[FINISHED] done=- other=claude,codex', r.stdout)

    def test_gone_pane(self):
        r = self.run_watch(*self.agent('claude', 'block:missing'))
        self.assertEqual(r.returncode, 1)
        self.assertIn('[GONE] claude: block not found', r.stdout)

    def test_attention_once_per_prompt_and_no_status_bar_false_positive(self):
        self.pane('block:a', 'Accessing workspace\nDo you trust the contents of this folder?\n> Yes, I trust this folder\n')
        self.pane('block:b', 'Ran 3 commands\n                 auto-approved · Gemini · high\n')
        watch = self.start_watch('--stall', '0.1', *self.agent('gemini', 'block:a'), *self.agent('other', 'block:b'))
        watch.expect('[ATTENTION] gemini')
        watch.expect('[STALLED] gemini')
        watch.expect('[STALLED] other')
        self.report('gemini', 'STATUS: DONE\n')
        self.report('other', 'STATUS: DONE\n')
        out = watch.finish()
        self.assertEqual(out.count('[ATTENTION] gemini: Do you trust the contents of this folder?'), 1)
        self.assertNotIn('[ATTENTION] other', out)

    def test_attention_on_codex_trust_prompt_and_blocked_status(self):
        self.pane('block:a', 'Folder access\n  Trust this folder? Codex can read, edit, and run files here\n')
        self.pane('block:b', 'working\n')
        (self.state / 'block_b.program_status').write_text(
            '{"records": [{"state": "blocked", "kind": "permission", "msg": "Run rm -rf build?"}]}')
        watch = self.start_watch('--stall', '0.1', *self.agent('codex', 'block:a'), *self.agent('claude', 'block:b'))
        watch.expect('[ATTENTION] codex')
        watch.expect('[STALLED] claude')
        self.report('codex', 'STATUS: DONE\n')
        self.report('claude', 'STATUS: DONE\n')
        out = watch.finish()
        self.assertIn('[ATTENTION] codex: Trust this folder? Codex can read, edit, and run files here', out)
        self.assertEqual(out.count('[ATTENTION] claude: permission Run rm -rf build?'), 1)

    def test_undecodable_report_still_reports_status(self):
        self.pane('block:a', 'x\n')
        (self.root / 'claude-report.md').write_bytes(b'caf\xe9\nSTATUS: DONE\n')
        r = self.run_watch(*self.agent('claude', 'block:a'))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('[REPORT] claude: STATUS: DONE', r.stdout)

    def test_stall_reported_once(self):
        self.pane('block:a', 'idle prompt\n')
        watch = self.start_watch('--stall', '0.1', *self.agent('claude', 'block:a'))
        watch.expect('[STALLED] claude')
        time.sleep(0.3)
        self.report('claude', 'STATUS: DONE\n')
        out = watch.finish()
        self.assertEqual(out.count('[STALLED] claude'), 1)

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), *args], env=self.env, check=True, capture_output=True)

    def test_scope_and_branch(self):
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        (self.repo / 'README.md').write_text('a\n')
        (self.repo / 'old.txt').write_text('o\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'init')
        self.git('switch', '-qc', 'feat/x')
        self.pane('block:a', 'working\n')
        watch = self.start_watch('--repo', str(self.repo), '--branch', 'feat/x', '--allow', 'skills/x/*',
                                 '--allow', 'README.md', *self.agent('claude', 'block:a'))
        (self.repo / 'skills' / 'x' / 'scripts').mkdir(parents=True)
        (self.repo / 'skills' / 'x' / 'scripts' / 'a.py').write_text('x\n')
        (self.repo / 'README.md').write_text('b\n')
        (self.repo / 'other.py').write_text('y\n')
        self.git('mv', 'old.txt', 'new.txt')
        for path in ('other.py', 'old.txt', 'new.txt'):
            watch.expect(f'[OUT-OF-SCOPE] {path}')
        self.git('switch', '-q', 'main')
        watch.expect('[BRANCH] feat/x -> main')
        self.report('claude', 'STATUS: DONE\n')
        out = watch.finish()
        self.assertEqual(watch.proc.returncode, 0)
        flagged = sorted(l for l in out.splitlines() if l.startswith('[OUT-OF-SCOPE]'))
        self.assertEqual(flagged, ['[OUT-OF-SCOPE] new.txt', '[OUT-OF-SCOPE] old.txt', '[OUT-OF-SCOPE] other.py'])
        self.assertEqual(out.count('[BRANCH] feat/x -> main'), 1)

    def test_read_only_flags_only_changes_after_launch(self):
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        (self.repo / 'a.txt').write_text('a\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'init')
        (self.repo / 'a.txt').write_text('user edit\n')
        (self.repo / 'notes').mkdir()
        (self.repo / 'notes' / 'u.txt').write_text('untracked\n')
        self.pane('block:a', 'reviewing\n')
        watch = self.start_watch('--stall', '0.1', '--repo', str(self.repo), '--read-only',
                                 *self.agent('codex', 'block:a'))
        watch.expect('[STALLED] codex')
        self.git('add', 'notes/u.txt')
        (self.repo / 'a.txt').write_text('agent edit\n')
        (self.repo / 'b.txt').write_text('new\n')
        watch.expect('[OUT-OF-SCOPE] a.txt')
        watch.expect('[OUT-OF-SCOPE] b.txt')
        self.report('codex', 'STATUS: DONE\n')
        out = watch.finish()
        self.assertNotIn('notes/u.txt', out)

    def test_read_only_flags_mode_symlink_and_commit(self):
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        (self.repo / 'run.sh').write_text('echo hi\n')
        (self.repo / 'run.sh').chmod(0o755)
        (self.repo / 'a.txt').write_text('a\n')
        (self.repo / 'same.txt').write_text('user\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'init')
        for name in ('run.sh', 'a.txt'):  # pre-existing user work
            with (self.repo / name).open('a') as f:
                f.write('user\n')
        (self.repo / 'same.txt').write_text('a\nuser\n')  # user work matching a.txt
        self.pane('block:a', 'reviewing\n')
        watch = self.start_watch('--stall', '0.1', '--repo', str(self.repo), '--read-only',
                                 *self.agent('codex', 'block:a'))
        watch.expect('[STALLED] codex')
        (self.repo / 'run.sh').chmod(0o644)
        (self.repo / 'a.txt').unlink()
        (self.repo / 'a.txt').write_text('a\nuser\n')  # same content, new file: not an edit
        (self.repo / 'same.txt').unlink()
        (self.repo / 'same.txt').symlink_to('a.txt')  # same content behind a symlink
        watch.expect('[OUT-OF-SCOPE] run.sh')
        watch.expect('[OUT-OF-SCOPE] same.txt')
        self.git('commit', '-qam', 'agent commit')
        watch.expect('[HEAD] ')
        self.report('codex', 'STATUS: DONE\n')
        out = watch.finish()
        self.assertNotIn('[OUT-OF-SCOPE] a.txt', out)
        self.assertEqual(out.count('[HEAD] '), 1)

    def test_rename_into_allowed_dir_flags_source(self):
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        (self.repo / 'secret.cfg').write_text('s\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'init')
        (self.repo / 'skills' / 'x').mkdir(parents=True)
        self.git('mv', 'secret.cfg', 'skills/x/secret.cfg')
        self.pane('block:a', 'w\n')
        self.report('claude', 'STATUS: DONE\n')
        r = self.run_watch('--repo', str(self.repo), '--allow', 'skills/x/*', *self.agent('claude', 'block:a'))
        self.assertIn('[OUT-OF-SCOPE] secret.cfg', r.stdout)
        self.assertNotIn('skills/x/secret.cfg', r.stdout)

    def test_done_requires_exact_status_line(self):
        self.pane('block:a', 'x\n')
        self.report('claude', 'STATUS: DONE_WITH_ERRORS\n')
        r = self.run_watch(*self.agent('claude', 'block:a'))
        self.assertEqual(r.returncode, 1)
        self.assertIn('[FINISHED] done=- other=claude', r.stdout)

    def test_report_landing_as_pane_closes_is_not_gone(self):
        report = self.root / 'claude-report.md'
        (self.state / 'block_a.oncapture').write_text(f'{report}\nfinal\nSTATUS: DONE\n')
        r = self.run_watch(*self.agent('claude', 'block:a'))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn('[GONE]', r.stdout)

    def test_stale_exit_with_live_child_is_not_exited(self):
        self.pane('block:a', 'working\n')
        self.exited('block:a', 0, child='{"pid": 7}')
        watch = self.start_watch('--stall', '0.1', *self.agent('claude', 'block:a'))
        watch.expect('[STALLED] claude')
        self.report('claude', 'STATUS: DONE\n')
        out = watch.finish()
        self.assertEqual(watch.proc.returncode, 0)
        self.assertNotIn('[EXITED]', out)

    def test_bad_arguments_exit_two(self):
        not_git = self.root / 'not-git'
        not_git.mkdir()
        for extra in (['--interval', '-1'], ['--stall', '0'], self.agent('claude', 'block:b'),
                      ['--allow', '*'], ['--read-only'], ['--repo', str(not_git)]):
            with self.subTest(extra=extra):
                r = self.run_watch(*self.agent('claude', 'block:a'), *extra)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_branch_without_repo_is_usage_error(self):
        r = self.run_watch('--branch', 'x', *self.agent('claude', 'block:a'))
        self.assertEqual(r.returncode, 2)

    def test_repo_checks_leave_the_index_to_the_agents(self):  # a refresh would take index.lock under their commits
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        (self.repo / 'a.txt').write_text('a\n')
        self.git('add', '.')
        self.git('commit', '-q', '-m', 'init')
        os.utime(self.repo / 'a.txt', (1, 1))  # stale stat data is what makes `git status` rewrite the index
        index = (self.repo / '.git' / 'index').read_bytes()
        self.pane('block:a', 'x\n')
        self.report('claude', 'STATUS: DONE\n')
        r = self.run_watch('--repo', str(self.repo), '--read-only', *self.agent('claude', 'block:a'))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual((self.repo / '.git' / 'index').read_bytes(), index)


if __name__ == '__main__':
    unittest.main()
