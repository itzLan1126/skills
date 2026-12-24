"""evolve-skills scripts: sessions.py, skill_source.py, verify.py against synthetic fixtures in temp dirs.

Every subprocess gets HOME, XDG_DATA_HOME and TMPDIR pointing into a temp directory, so no test reads or
writes the real ~/.claude, ~/.codex, ~/.gemini, ~/.agents or ~/.local/share.
"""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills' / 'evolve-skills' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import skill_source  # noqa: E402  (shared hash helpers; in-process tests patch it)
import verify  # noqa: E402
FIX = Path(__file__).resolve().parent / 'fixtures' / 'evolve_skills'
SID_MAIN = 'aaaaaaaa-1111-4111-8111-111111111111'
SID_CODEX = 'eeeeeeee-5555-4555-8555-555555555555'
AG_IDE = '11111111-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
AG_AUTO = '22222222-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
AG_MANUAL = '33333333-cccc-4ccc-8ccc-cccccccccccc'
FAKE_TOKEN = 'sk-' + 'test1234567890abcdefXYZ'


class Sandbox(unittest.TestCase):
    """Temp HOME / XDG_DATA_HOME / TMPDIR / cwd for each test."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home, self.xdg, self.tmp, self.work = (self.root / n for n in ('home', 'xdg', 'tmp', 'work'))
        for d in (self.home, self.xdg, self.tmp, self.work):
            d.mkdir()
        self.env = {'HOME': str(self.home), 'XDG_DATA_HOME': str(self.xdg), 'TMPDIR': str(self.tmp),
                    'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'LANG': 'C.UTF-8'}

    def run_script(self, script, *args, env=None, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True,
                              text=True, cwd=cwd or self.work, env={**self.env, **(env or {})}, timeout=120)

    def ok(self, script, *args, **kw):
        result = self.run_script(script, *args, **kw)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def install(self, fixture, dest, **subs):
        text = (FIX / fixture).read_text(encoding='utf-8').replace('{{HOME}}', str(self.home))
        for key, value in subs.items():
            text = text.replace('{{%s}}' % key, str(value))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding='utf-8')
        return dest


class SessionsBase(Sandbox):
    def setUp(self):
        super().setUp()
        projects = self.home / '.claude' / 'projects' / '-proj'
        self.main = self.install('claude_main.jsonl', projects / f'{SID_MAIN}.jsonl')
        self.install('claude_commit.jsonl', projects / 'bbbbbbbb-2222-4222-8222-222222222222.jsonl')
        self.install('claude_gc.jsonl', projects / 'cccccccc-3333-4333-8333-333333333333.jsonl')
        self.install('claude_nouser.jsonl', projects / 'dddddddd-4444-4444-8444-444444444444.jsonl')
        codex = self.home / '.codex' / 'sessions' / '2026' / '11' / '02'
        self.codex = self.install('codex_user.jsonl', codex / f'rollout-2026-11-02T09-00-00-{SID_CODEX}.jsonl')
        self.install('codex_guardian.jsonl', codex / 'rollout-2026-11-02T09-00-00-ffffffff-6666-4666-8666-666666666666.jsonl')
        self.install('codex_subagent.jsonl', codex / 'rollout-2026-11-02T09-00-00-99999999-7777-4777-8777-777777777777.jsonl')
        logs = Path('.system_generated', 'logs', 'transcript_full.jsonl')
        self.ide = self.install('antigravity_ide.jsonl', self.home / '.gemini' / 'antigravity' / 'brain' / AG_IDE / logs)
        cli = self.home / '.gemini' / 'antigravity-cli'
        self.install('antigravity_cli_auto.jsonl', cli / 'brain' / AG_AUTO / logs)
        self.install('antigravity_cli_manual.jsonl', cli / 'brain' / AG_MANUAL / logs)
        self.install('antigravity_history.jsonl', cli / 'history.jsonl')

    def digest(self, target, *args):
        out = self.root / 'evidence'
        summary = self.ok('sessions.py', 'digest', target, *args, '--out', out)
        sid8 = summary['sid8']
        md = (out / f'{sid8}.md').read_text(encoding='utf-8')
        signals = json.loads((out / f'{sid8}.signals.json').read_text(encoding='utf-8'))
        return summary, md, signals

    @staticmethod
    def refs(signals, kind):
        return sorted(s['ref'] for s in signals if s['type'] == kind)

    def write_claude(self, name, messages, when='2026-11-05T10:00:00Z'):
        """A minimal Claude Code session: strings are user messages, dicts are message objects."""
        sid = f'{name}-0000-4000-8000-000000000000'
        path = self.home / '.claude' / 'projects' / '-tmp' / f'{sid}.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{'type': m.get('role', 'user') if isinstance(m, dict) else 'user', 'sessionId': sid, 'cwd': '/tmp',
                 'timestamp': when, 'message': m if isinstance(m, dict) else {'role': 'user', 'content': m}}
                for m in messages]
        path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
        return path


class ClaudeSessionsTest(SessionsBase):
    def test_filters_injected_and_meta_messages(self):  # 6.5 #1
        _, md, _ = self.digest(self.main)
        for hidden in ('reminder text', 'task done', 'Caveat', 'sidechain prompt', 'hidden',
                       'Base directory for this skill'):
            self.assertNotIn(hidden, md)
        self.assertIn('aaaaaaaa#1', md)
        self.assertIn('帮我修复登录 bug', md.split('aaaaaaaa#2')[0])

    def test_activation_nesting_and_clear_boundary(self):  # 6.5 #2
        summary, md, signals = self.digest(self.main, '--skill', 'outer')
        self.assertEqual(summary['skills'], ['outer', 'inner'])
        at10 = next(s for s in signals if s['ref'] == 'aaaaaaaa#10' and s['type'] == 'correction_candidate')
        self.assertEqual(at10['skill'], 'outer')  # nested /inner did not close outer
        self.assertEqual(at10['turns_since_activation'], 8)
        self.assertEqual(at10['active_skills'], ['outer', 'inner'])
        at16 = next(s for s in signals if s['ref'] == 'aaaaaaaa#16')
        self.assertIsNone(at16['skill'])
        self.assertEqual(at16['active_skills'], [])
        self.assertRegex(md, r'boundary: /clear')
        self.assertLess(md.index('aaaaaaaa#14'), md.index('boundary: /clear'))

    def test_signal_classification(self):  # 6.5 #3
        _, _, signals = self.digest(self.main)
        self.assertEqual(self.refs(signals, 'interrupt'), ['aaaaaaaa#9'])
        self.assertEqual(self.refs(signals, 'tool_rejected'), ['aaaaaaaa#9'])
        self.assertEqual(self.refs(signals, 'noise'), ['aaaaaaaa#6', 'aaaaaaaa#7'])
        self.assertEqual(self.refs(signals, 'tool_error'), [])
        script_err = [s for s in signals if s['type'] == 'skill_script_error']
        self.assertEqual([(s['ref'], s['skill']) for s in script_err], [('aaaaaaaa#4', 'inner')])
        self.assertEqual(self.refs(signals, 'skill_file_edit'), ['aaaaaaaa#8'])
        self.assertEqual(self.refs(signals, 'standing_rule'), ['aaaaaaaa#12'])

    def test_correction_regex(self):  # 6.5 #4: common false positives do not match at all
        _, _, signals = self.digest(self.main)
        self.assertEqual(self.refs(signals, 'correction_candidate'), ['aaaaaaaa#10', 'aaaaaaaa#16'])
        positives = ['不对，用另一个', '不是这个文件', '改回去', '回滚吧', '撤销这次修改', '不要加注释', '别动 README',
                     '错了', '重新生成', '应该是 utf-8', 'No, use tabs', 'wrong file', 'please revert', 'undo that',
                     'actually use bun', 'use pnpm instead', 'stop']
        negatives = ['这个图形不对称', 'stop the server', '区别是什么', '要不要加测试', '分别列出', 'there is no file',
                     '别人写的代码', '特别好']
        reply = {'role': 'assistant', 'content': [{'type': 'text', 'text': 'done'}]}
        path = self.write_claude('c0ffee00', ['不要动 README，先看看', reply] + positives + negatives)
        _, _, signals = self.digest(path)
        hits = {int(s['ref'].split('#')[1]) for s in signals if s['type'] == 'correction_candidate'}
        self.assertEqual(hits, set(range(3, len(positives) + 3)))  # the opening request is not a correction
        piped = self.write_claude('c0ffee01', [
            'run it', reply, '<bash-input>gh pr create</bash-input>',
            '<bash-stdout></bash-stdout><bash-stderr>pull request create failed: wrong base</bash-stderr>'])
        _, md, signals = self.digest(piped)
        self.assertEqual(self.refs(signals, 'correction_candidate'), [])
        self.assertNotIn('wrong base', md)

    def test_retry_and_rollback(self):  # 6.5 #5
        _, _, signals = self.digest(self.main)
        self.assertEqual(self.refs(signals, 'retry'), ['aaaaaaaa#5'])
        self.assertEqual(self.refs(signals, 'rollback'), ['aaaaaaaa#17'])  # the rejected git restore (#9) never ran
        agent = {'role': 'assistant', 'id': 'm1', 'content': [{'type': 'tool_use', 'id': 'x1', 'name': 'Agent', 'input': {
            'description': 'Fix review', 'prompt': 'If tests fail, run git reset --hard and retry.'}}]}
        _, _, signals = self.digest(self.write_claude('ab0ab000', ['fix it', agent]))
        self.assertEqual(self.refs(signals, 'rollback'), [])  # text inside a prompt is not a command

    def test_clear_resets_retry(self):  # S4
        def call(i):
            return {'role': 'assistant', 'id': f'm{i}', 'content': [
                {'type': 'tool_use', 'id': f'x{i}', 'name': 'Bash', 'input': {'command': 'make'}}]}

        def fail(i):
            return {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': f'x{i}', 'content': 'Exit code 2',
                                                 'is_error': True}]}
        path = self.write_claude('c1ea0000', ['build', call(1), fail(1), '<command-name>/clear</command-name>',
                                              'build again', call(2)])
        _, _, signals = self.digest(path)
        self.assertEqual(self.refs(signals, 'retry'), [])

    def test_late_result_keeps_call_time_skills(self):  # S4
        call = {'role': 'assistant', 'id': 'm1', 'content': [
            {'type': 'tool_use', 'id': 'x1', 'name': 'Bash', 'input': {'command': 'make'}}]}
        late = {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'x1', 'content': 'Exit code 2',
                                             'is_error': True}]}
        path = self.write_claude('1a7e0000', ['build', call, '<command-name>/late</command-name>', late])
        _, _, signals = self.digest(path, '--skill', 'late')
        error = next(s for s in signals if s['type'] == 'tool_error')
        self.assertEqual((error['ref'], error['skill'], error['turns_since_activation'], error['active_skills']),
                         ('1a7e0000#2', None, None, []))
        for s in signals:
            self.assertTrue(s['turns_since_activation'] is None or s['turns_since_activation'] >= 0, s)

    def test_digest_ids_cannot_escape_out_dir(self):  # 9
        sid = '../../evil-id'
        path = self.home / '.claude' / 'projects' / '-tmp' / 'evil.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'type': 'user', 'sessionId': sid, 'timestamp': '2026-11-05T10:00:00Z',
                                    'message': {'role': 'user', 'content': 'hi'}}) + '\n')
        out = self.root / 'deep' / 'out'
        summary = self.ok('sessions.py', 'digest', path, '--out', out)
        safe = hashlib.sha1(sid.encode()).hexdigest()[:8]
        self.assertEqual(summary['sid8'], safe)
        self.assertEqual(sorted(p.name for p in out.iterdir()), [f'{safe}.md', f'{safe}.signals.json'])
        self.assertFalse(any(p.name.startswith('ev') for p in self.root.iterdir()))
        victim = self.root / 'victim.md'
        victim.write_text('keep')
        (out / f'{safe}.md').unlink()
        (out / f'{safe}.md').symlink_to(victim)
        result = self.run_script('sessions.py', 'digest', path, '--out', out)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(victim.read_text(), 'keep')

    def test_quoted_secrets_are_redacted(self):  # 10
        reply = {'role': 'assistant', 'content': [{'type': 'text', 'text': 'ok'}]}
        path = self.write_claude('5ec00000', ['set env', reply,
                                              'export API_TOKEN="alpha bravo charlie" DB_PASSWORD=\'delta echo\' '
                                              'APP_SECRET=foxtrot99'])
        _, md, signals = self.digest(path)
        for leaked in ('alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot99'):
            self.assertNotIn(leaked, md)
            self.assertNotIn(leaked, json.dumps(signals))

    def test_turn_markers_carry_nonce_and_metadata_is_inside(self):  # S1
        _, md, _ = self.digest(self.main)
        nonce = next(line for line in md.splitlines() if line.startswith('<<<SESSION-DATA '))[16:-3]
        self.assertIn(f'<!-- turn aaaaaaaa#1 nonce={nonce} -->', md)
        head, body = md.split(f'<<<SESSION-DATA {nonce}>>>')
        self.assertNotIn('outer', head)
        self.assertNotIn('~/proj', head)
        self.assertIn('outer', body)

    def test_naive_timestamps_and_zero_hit_notes(self):  # S5
        self.write_claude('0a1e0000', ['hello'], when='2026-11-05T10:00:00')
        result = self.ok('sessions.py', 'scan', '--since', '2026-11-05T09:00:00', '--source', 'claude')
        self.assertIn('0a1e0000', [s['sid8'] for s in result])
        result = self.run_script('sessions.py', 'list', '--skill', 'nothing-uses-me', '--since', '2026-01-01')
        self.assertEqual((result.returncode, json.loads(result.stdout)), (0, []))
        self.assertIn('0 sessions', result.stderr)
        self.assertIn('last 30 days', result.stderr)
        summary, _, _ = self.digest(self.home / '.claude' / 'projects' / '-proj' /
                                    'bbbbbbbb-2222-4222-8222-222222222222.jsonl')
        self.assertTrue(any('no skill activation' in w for w in summary['warnings']), summary)

    def test_list_without_skill_tool_grep(self):  # 6.5 #7
        result = self.ok('sessions.py', 'list', '--without-skill', 'git-commit', '--tool-grep', 'git commit',
                         '--since', '2026-01-01', '--source', 'claude')
        self.assertEqual([s['sid8'] for s in result], ['bbbbbbbb'])
        result = self.ok('sessions.py', 'list', '--skill', 'git-commit', '--since', '2026-01-01')
        self.assertEqual([s['sid8'] for s in result], ['cccccccc'])
        result = self.ok('sessions.py', 'list', '--without-skill', 'git-commit', '--grep', '提交',
                         '--since', '2026-01-01')
        self.assertEqual([s['sid8'] for s in result], ['bbbbbbbb'])

    def test_list_falls_back_to_30_days(self):
        now = datetime.now(timezone.utc)
        path = self.write_claude('5eed0000', ['<command-name>/demo</command-name>'],
                                 when=(now - timedelta(days=5)).strftime('%Y-%m-%dT%H:%M:%SZ'))
        since = (now - timedelta(days=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        result = self.run_script('sessions.py', 'list', '--skill', 'demo', '--since', since)
        self.assertEqual(result.returncode, 0, result.stderr)
        sessions = json.loads(result.stdout)
        self.assertEqual([s['sid8'] for s in sessions], ['5eed0000'])
        self.assertTrue(sessions[0]['before_window'])
        self.assertIn('0 sessions', result.stderr)
        self.assertTrue(path.exists())

    def test_redaction_and_nonce(self):  # 6.5 #8
        _, md, signals = self.digest(self.main)
        self.assertNotIn(FAKE_TOKEN, md)
        self.assertNotIn(str(self.home), md)
        self.assertIn('~/proj/log.txt', md)
        self.assertNotIn(str(self.home), json.dumps(signals))
        _, md2, _ = self.digest(self.main)
        nonce = [line for line in md.splitlines() if line.startswith('<<<SESSION-DATA ')]
        nonce2 = [line for line in md2.splitlines() if line.startswith('<<<SESSION-DATA ')]
        self.assertEqual(len(nonce), 1)
        self.assertNotEqual(nonce, nonce2)
        self.assertIn(nonce[0].replace('<<<SESSION-DATA', '<<<END-SESSION-DATA'), md)

    def test_bad_lines_empty_file_and_zero_hits_warn(self):  # 6.5 #9
        summary, _, _ = self.digest(self.main, '--skill', 'never-used')
        self.assertTrue(any('malformed' in w for w in summary['warnings']), summary)
        self.assertTrue(any('never-used' in w for w in summary['warnings']), summary)
        empty = self.home / '.claude' / 'projects' / '-proj' / 'eeeeeeee-0000-4000-8000-000000000000.jsonl'
        empty.write_text('')
        summary, _, signals = self.digest(empty)
        self.assertEqual(signals, [])
        self.assertTrue(any('empty' in w for w in summary['warnings']), summary)
        result = self.run_script('sessions.py', 'scan', '--since', '2026-01-01', '--source', 'claude')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('warning', result.stderr)
        self.assertIn('no user messages', result.stderr)
        ids = [s['sid8'] for s in json.loads(result.stdout)]
        self.assertIn('aaaaaaaa', ids)
        self.assertNotIn('dddddddd', ids)

    def test_scan_record_and_filters(self):
        result = self.ok('sessions.py', 'scan', '--since', '2026-01-01', '--source', 'claude')
        main = next(s for s in result if s['sid8'] == 'aaaaaaaa')
        self.assertEqual(main['session_id'], SID_MAIN)
        self.assertEqual(main['source'], 'claude')
        self.assertEqual(main['project'], '~/proj')
        self.assertTrue(main['path'].startswith('~/.claude/projects/'))
        self.assertEqual(main['started_at'], '2026-11-01T10:01:00Z')
        self.assertTrue(main['first_user_msg'].startswith('帮我修复登录 bug'))
        self.assertEqual(main['user_turns'], 8)
        self.assertEqual(main['signal_counts']['correction_candidate'], 2)
        self.assertEqual(self.ok('sessions.py', 'scan', '--since', '2026-11-02', '--source', 'claude'), [])
        self.assertEqual(self.ok('sessions.py', 'scan', '--since', '2026-01-01', '--project', 'nowhere'), [])
        self.assertEqual(self.run_script('sessions.py', 'scan', '--since', 'yesterday').returncode, 2)

    def test_digest_by_session_id_and_missing(self):
        summary, _, _ = self.digest('aaaaaaaa')
        self.assertEqual(summary['session_id'], SID_MAIN)
        self.assertEqual(self.run_script('sessions.py', 'digest', 'deadbeef', '--out', self.root / 'x').returncode, 2)

    def test_claude_shell_reads_activate(self):  # PR #4 review
        def call(i, command):
            return {'role': 'assistant', 'id': f'a{i}', 'content': [
                {'type': 'tool_use', 'id': f't{i}', 'name': 'Bash', 'input': {'command': command}}]}
        path = self.write_claude('eeeeeeee', ['go', call(1, 'cat /p/skills/reader/SKILL.md'),
                                              call(2, 'echo x >> /p/skills/writer/SKILL.md')])
        summary, _, _ = self.digest(path)
        self.assertEqual(summary['skills'], ['reader'])

    def test_half_an_emoji_does_not_stop_the_scan(self):  # a log truncated inside a surrogate pair
        path = self.write_claude('eeee0002', ['HALF', 'PAIR'])
        text = path.read_text(encoding='utf-8').replace('HALF', 'cut \\ud83d here').replace('PAIR', 'ok \\ud83d\\ude00')
        path.write_text(text, encoding='utf-8')
        found = {s['sid8']: s for s in self.ok('sessions.py', 'scan', '--since', '2020-01-01')}
        self.assertEqual(found['eeee0002']['first_user_msg'], 'cut ? here')
        _, md, _ = self.digest(path)
        self.assertIn('ok \U0001f600', md)

    def test_unicode_line_separators_inside_a_message(self):  # JSON allows these unescaped; only \n ends a row
        path = self.write_claude('eeee0001', ['before\u2028after \x85 end', 'second message'])
        result = self.run_script('sessions.py', 'digest', path, '--out', self.root / 'evidence')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('skipped', result.stderr)
        text = (self.root / 'evidence' / 'eeee0001.md').read_text(encoding='utf-8')
        self.assertIn('before', text)
        self.assertIn('second message', text)


class CodexSessionsTest(SessionsBase):
    def test_excludes_automated_threads_and_detects_activation(self):  # 6.5 #6
        result = self.ok('sessions.py', 'scan', '--since', '2026-01-01', '--source', 'codex')
        self.assertEqual([s['sid8'] for s in result], ['eeeeeeee'])
        self.assertNotIn('git-commit', result[0]['skills'])  # mentioned only in AGENTS.md instructions
        self.assertIn('review', result[0]['skills'])  # read via a tool call
        self.assertNotIn('edited', result[0]['skills'])  # an edit of a SKILL.md is not an activation
        _, _, signals = self.digest(self.codex)
        self.assertEqual(len(self.refs(signals, 'interrupt')), 1)
        self.assertEqual(self.refs(signals, 'tool_error'), ['eeeeeeee#4'])
        self.assertEqual(self.refs(signals, 'correction_candidate'), ['eeeeeeee#5'])
        self.assertEqual(self.refs(signals, 'skill_file_edit'), ['eeeeeeee#6'])

    def test_digest_rejects_excluded_threads(self):  # S3
        guardian = next((self.home / '.codex').rglob('*ffffffff-6666*.jsonl'))
        result = self.run_script('sessions.py', 'digest', guardian, '--out', self.root / 'ev')
        self.assertEqual(result.returncode, 2)
        self.assertIn('guardian_review', result.stderr)

    def test_user_message_filter_is_marker_based(self):  # 6.5 #19
        _, md, _ = self.digest(self.codex)
        self.assertIn('<div>hello</div> 帮我看看这段 HTML', md)
        for injected in ('<cwd>', 'INSTRUCTIONS', 'AGENTS.md instructions', '<skill>'):
            self.assertNotIn(injected, md)


class AntigravitySessionsTest(SessionsBase):
    def test_transcript_parsing(self):  # 6.5 #20
        summary, md, signals = self.digest(self.ide)
        self.assertIn('修复构建', md)
        for hidden in ('ADDITIONAL_METADATA', 'USER_REQUEST', 'USER_SETTINGS_CHANGE', 'task finished', 'API error'):
            self.assertNotIn(hidden, md)
        self.assertEqual(summary['skills'], ['builder'])
        self.assertEqual(self.refs(signals, 'noise'), ['11111111#3'])
        self.assertEqual(self.refs(signals, 'tool_error'), ['11111111#4'])
        self.assertEqual(self.refs(signals, 'interrupt'), ['11111111#5'])

    def test_only_reads_activate(self):  # S3
        rows = [{'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'status': 'DONE', 'created_at': '2026-11-03T08:00:00Z',
                 'content': '<USER_REQUEST>go</USER_REQUEST>'},
                {'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'status': 'DONE', 'created_at': '2026-11-03T08:00:01Z',
                 'tool_calls': [{'name': 'run_command', 'args': {'CommandLine': "sed -n '1,40p' skills/reader/SKILL.md"}},
                                {'name': 'run_command', 'args': {'CommandLine': 'echo x >> skills/writer/SKILL.md'}},
                                {'name': 'write_file', 'args': {'TargetFile': 'skills/maker/SKILL.md'}}]}]
        path = self.home / '.gemini' / 'antigravity' / 'brain' / '44444444-dddd-4ddd-8ddd-dddddddddddd' / \
            '.system_generated' / 'logs' / 'transcript_full.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        summary, _, _ = self.digest(path)
        self.assertEqual(summary['skills'], ['reader'])

    def test_cli_automated_sessions_hidden_by_default(self):  # 6.5 #21
        result = self.ok('sessions.py', 'scan', '--since', '2026-01-01', '--source', 'antigravity')
        self.assertEqual(sorted(s['sid8'] for s in result), ['11111111', '33333333'])
        manual = next(s for s in result if s['sid8'] == '33333333')
        self.assertEqual(manual['project'], '~/Downloads')
        result = self.ok('sessions.py', 'scan', '--since', '2026-01-01', '--source', 'antigravity',
                         '--include-automated')
        auto = next(s for s in result if s['sid8'] == '22222222')
        self.assertTrue(auto['automated'])
        self.assertEqual(len(result), 3)



class ParallelReadTest(SessionsBase):
    PROBE = """
import sys; sys.path.insert(0, sys.argv.pop(1))
import sessions_impl
sessions_impl.MAX_WORKERS, sessions_impl.WORKER_BYTES = int(sys.argv.pop(1)), 1
if sys.argv[1] == 'boom':
    def work(job):
        if job == 5:
            raise ValueError('job 5')
        return job
    print(sessions_impl.spread(work, list(range(int(sys.argv[2]))), [1] * int(sys.argv[2])))
else:
    sessions_impl.main()
"""

    def probe(self, workers, *args):
        result = subprocess.run([sys.executable, '-c', self.PROBE, str(SCRIPTS), str(workers), *args], text=True,
                                capture_output=True, cwd=self.work, env=self.env, timeout=60)
        return result.returncode, result.stdout, result.stderr

    def test_same_output_as_one_process(self):
        self.write_claude('ffff0001', ['odd text \u2028 中文', 'x' * 200_000])
        self.write_claude('ffff0002', [])
        self.write_claude('ffff0003', ['bad']).write_text('{broken\n')
        for args in (['scan', '--since', '2020-01-01', '--include-automated'], ['scan', '--since', '2020-01-01', '--project', 'proj'],
                     ['list', '--skill', 'demo', '--since', '2020-01-01'], ['list', '--without-skill', 'demo', '--since', '3d']):
            with self.subTest(args=args):
                one = self.probe(1, *args)
                self.assertEqual(one[0], 0, one[2])
                self.assertEqual(self.probe(8, *args), one)

    def test_worker_failure_is_reported(self):
        self.assertEqual(self.probe(3, 'boom', '5')[:2], (0, '[0, 1, 2, 3, 4]\n'))
        code, out, err = self.probe(3, 'boom', '6')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('job 5', err)
        self.assertIn('worker process stopped', err)


class SkillSourceBase(Sandbox):
    def setUp(self):
        super().setUp()
        self.d1, self.d2, self.src = self.root / 'agents-skills', self.root / 'claude-skills', self.root / 'src'
        for d in (self.d1, self.d2, self.src):
            d.mkdir()
        self.lock = self.install('skill-lock.json', self.root / 'lock.json', SRC=self.src)

    def make_skill(self, parent, name, files=None):
        skill = parent / name
        files = files or {'SKILL.md': f'---\nname: {name}\ndescription: Demo. Use when testing.\n---\nBody\n'}
        for rel, text in files.items():
            (skill / rel).parent.mkdir(parents=True, exist_ok=True)
            (skill / rel).write_text(text, encoding='utf-8')
        return skill

    def locate(self, name, *args):
        return self.run_script('skill_source.py', 'locate', name, '--lock', self.lock,
                               '--dirs', self.d1, self.d2, *args)

    @staticmethod
    def snapshot(directory):
        return {p.relative_to(directory).as_posix(): p.read_bytes()
                for p in sorted(Path(directory).rglob('*')) if p.is_file()}

    @staticmethod
    def approve(run):
        """Stand-in for a passing `verify.py changes`: bind approval to the current draft."""
        (Path(run) / 'verified.json').write_text(json.dumps(
            {'draft_hash': skill_source.draft_hash(Path(run) / 'draft'), 'verified_at': '2026-12-09T00:00:00Z'}))

    def state(self, data, run):
        return json.loads((data / 'backups' / Path(run).name / 'state.json').read_text())


class LocateTest(SkillSourceBase):
    def test_ownership_from_lock(self):  # 6.5 #10
        self.make_skill(self.d1, 'remote-skill')
        result = self.locate('remote-skill')
        self.assertEqual(result.returncode, 1)
        out = json.loads(result.stdout)
        self.assertEqual(out, {'name': 'remote-skill', 'owned': False, 'origin': 'github', 'source': 'someone/skills'})
        self.assertFalse((self.tmp / 'evolve-skills').exists())

        src = self.make_skill(self.src, 'local-skill')
        self.make_skill(self.d1, 'local-skill')
        result = self.locate('local-skill')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual((out['owned'], out['origin'], out['path']), (True, 'local', str(src)))
        self.assertEqual(out['source'], str(src))

        mine = self.make_skill(self.d1, 'mine')
        result = self.locate('mine')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual((out['owned'], out['origin'], out['path']), (True, 'unrecorded', str(mine)))
        run = Path(out['run_dir'])
        self.assertTrue(run.is_dir())
        self.assertEqual(run.stat().st_mode & 0o777, 0o700)
        self.assertEqual(run.parent, (self.tmp / 'evolve-skills').resolve())
        self.assertRegex(run.name, r'^mine-\d{8}T\d{6}Z')

    def test_copies_and_symlinks(self):  # 6.5 #11
        self.make_skill(self.d1, 'dup')
        self.make_skill(self.d2, 'dup')
        out = json.loads(self.locate('dup').stdout)
        self.assertIsNone(out['path'])
        self.assertEqual(sorted(c['path'] for c in out['copies']), sorted([str(self.d1 / 'dup'), str(self.d2 / 'dup')]))
        self.assertTrue(all(c['same_as_path'] for c in out['copies']))  # identical content

        real = self.make_skill(self.d1, 'linked')
        (self.d2 / 'linked').symlink_to(real)
        out = json.loads(self.locate('linked').stdout)
        self.assertEqual(out['path'], str(real))
        self.assertEqual(out['copies'], [{'path': str(real), 'same_as_path': True, 'window_start': out['window_start']}])

    def test_window_start_and_drift(self):  # 6.5 #14
        self.make_skill(self.src, 'local-skill')
        installed = self.make_skill(self.d1, 'local-skill')
        out = json.loads(self.locate('local-skill').stdout)
        self.assertEqual(out['window_start'], '2026-06-29T09:54:49.062Z')
        self.assertFalse(out['installed_drift'])
        (installed / 'SKILL.md').write_text('---\nname: local-skill\ndescription: Old copy.\n---\n')
        out = json.loads(self.locate('local-skill').stdout)
        self.assertTrue(out['installed_drift'])
        self.assertEqual(sorted(c['same_as_path'] for c in out['copies']), [False, True])

        mine = self.make_skill(self.d1, 'mine', {'SKILL.md': 'x', 'scripts/a.py': 'y'})
        os.utime(mine / 'SKILL.md', (1767225600, 1767225600))  # 2026-01-01T00:00:00Z
        os.utime(mine / 'scripts' / 'a.py', (1772323200.5, 1772323200.5))  # 2026-03-01T00:00:00.5Z
        out = json.loads(self.locate('mine').stdout)
        self.assertEqual(out['window_start'], '2026-03-01T00:00:00.500000Z')  # S5: sub-second precision kept

    def test_locate_new(self):  # 6.5 #13 (names)
        self.make_skill(self.d2, 'taken')
        result = self.locate('taken', '--new')
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.d2 / 'taken'), result.stdout + result.stderr)
        self.assertEqual(self.locate('remote-skill', '--new').returncode, 1)  # in the lock
        for bad in ('Bad_Name', 'a--b', 'x' * 65):
            self.assertEqual(self.locate(bad, '--new').returncode, 1, bad)
        result = self.locate('fresh', '--new')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertIn(str(self.d1), [c['path'] for c in out['candidates']])
        self.assertTrue(Path(out['run_dir']).is_dir())

    def test_missing_skill(self):
        self.assertEqual(self.locate('ghost').returncode, 2)

    def test_malformed_lock_is_an_error(self):  # 6
        self.make_skill(self.d1, 'mine')
        for text in ('[]', '{"version": 3}', '{"skills": []}', '{"skills": {"mine": "github"}}',
                     '{"skills": {"mine": {}}}', '{"skills": {"mine": {"source": "x"}}}'):
            self.lock.write_text(text)
            result = self.locate('mine')
            self.assertEqual(result.returncode, 2, text)
            self.assertIn('lock', result.stderr)

    def test_concurrent_locates_get_their_own_run_dir(self):
        self.make_skill(self.d1, 'mine')
        argv = [sys.executable, str(SCRIPTS / 'skill_source.py'), 'locate', 'mine', '--lock', str(self.lock),
                '--dirs', str(self.d1)]
        procs = [subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.work,
                                  env=self.env) for _ in range(12)]
        done = [(*proc.communicate(timeout=60), proc.returncode) for proc in procs]
        self.assertEqual([err for _, err, code in done if code], [])
        self.assertEqual(len({json.loads(out)['run_dir'] for out, _, _ in done}), len(procs))


class WorkspaceApplyTest(SkillSourceBase):
    def setUp(self):
        super().setUp()
        self.skill = self.make_skill(self.d1, 'mine', {
            'SKILL.md': '---\nname: mine\ndescription: Demo.\n---\nOld body\n',
            'scripts/a.py': 'print(1)\n', 'old.md': 'old\n'})
        self.data = self.xdg / 'evolve-skills' / 'mine'
        (self.data / 'evals').mkdir(parents=True)
        (self.data / 'tests').mkdir()
        (self.data / 'evals' / 'cases.json').write_text('[]\n')
        (self.data / 'tests' / 'test_a.py').write_text('assert True\n')
        self.before_skill, self.before_data = self.snapshot(self.skill), self.snapshot(self.data)
        self.run_dir = Path(json.loads(self.locate('mine').stdout)['run_dir'])
        self.ws = self.ok('skill_source.py', 'workspace', 'mine', '--run', self.run_dir, '--path', self.skill)

    def edit_draft(self):
        draft = self.run_dir / 'draft'
        (draft / 'skill' / 'SKILL.md').write_text('---\nname: mine\ndescription: Demo.\n---\nNew body\n')
        (draft / 'skill' / 'new.md').write_text('new\n')
        (draft / 'skill' / 'old.md').unlink()
        (draft / 'data' / 'evals' / 'cases.json').write_text('[{"id": "g1"}]\n')
        (draft / 'data' / 'tests' / 'test_b.py').write_text('assert 1\n')
        (draft / 'data' / 'tests' / 'test_a.py').unlink()

    def test_workspace_layout(self):
        ws = json.loads((self.run_dir / 'workspace.json').read_text())
        self.assertEqual({**ws, 'warnings': []}, self.ws)
        self.assertEqual((ws['skill'], ws['mode'], ws['target']), ('mine', 'refine', str(self.skill)))
        self.assertEqual(ws['data'], str(self.data))
        self.assertEqual(len(ws['target_hash']), 64)
        self.assertEqual(self.snapshot(self.run_dir / 'base' / 'skill'), self.before_skill)
        self.assertEqual(self.snapshot(self.run_dir / 'draft' / 'data'), self.before_data)
        self.assertFalse(os.access(self.run_dir / 'base' / 'skill' / 'SKILL.md', os.W_OK))
        self.assertTrue(os.access(self.run_dir / 'draft' / 'skill' / 'SKILL.md', os.W_OK))

    def test_apply_refuses_when_target_changed(self):  # 6.5 #12
        self.edit_draft()
        self.approve(self.run_dir)
        (self.skill / 'SKILL.md').write_text('edited by user\n')
        user_state = self.snapshot(self.skill)
        result = self.run_script('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.snapshot(self.skill), user_state)
        self.assertEqual(self.snapshot(self.data), self.before_data)
        self.assertFalse((self.data / 'backups').exists())

    def test_apply_refuses_when_data_changed(self):  # 6.5 #12, 4 (meta.json is part of the data hash)
        self.edit_draft()
        self.approve(self.run_dir)
        for rel, text in (('evals/cases.json', '[1]\n'), ('meta.json', '{"path": "/other"}')):
            (self.data / rel).write_text(text)
            data_state = self.snapshot(self.data)
            result = self.run_script('skill_source.py', 'apply', '--run', self.run_dir)
            self.assertEqual(result.returncode, 1, rel)
            self.assertEqual(self.snapshot(self.skill), self.before_skill)
            self.assertEqual(self.snapshot(self.data), data_state)
        self.assertFalse((self.data / 'backups').exists())

    def test_apply_requires_verified_draft(self):  # 7
        self.edit_draft()
        result = self.run_script('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertEqual(result.returncode, 1)
        self.approve(self.run_dir)
        (self.run_dir / 'draft' / 'skill' / 'late.md').write_text('edited after review\n')
        result = self.run_script('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertEqual(result.returncode, 1)
        self.assertIn('verify.py changes', result.stderr)
        self.assertEqual(self.snapshot(self.skill), self.before_skill)
        self.assertFalse((self.data / 'backups').exists())

    def test_baseline_hash_comes_from_base_snapshot(self):  # 4
        self.assertEqual(self.ws['target_hash'], skill_source.skill_hash(self.run_dir / 'base' / 'skill'))
        self.assertEqual(self.snapshot(self.run_dir / 'draft' / 'skill'), self.snapshot(self.run_dir / 'base' / 'skill'))

    def test_missing_draft_is_not_an_empty_draft(self):  # 2
        self.approve(self.run_dir)
        shutil.rmtree(self.run_dir / 'draft' / 'skill')
        result = self.run_script('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.snapshot(self.skill), self.before_skill)

    def test_renames_and_type_swaps_round_trip(self):  # 2
        draft = self.run_dir / 'draft' / 'skill'
        (draft / 'SKILL.md').rename(draft / 'skill.tmp')
        (draft / 'skill.tmp').rename(draft / 'Skill.md')  # case-only rename
        (draft / 'old.md').unlink()
        (draft / 'old.md').mkdir()  # file -> directory
        (draft / 'old.md' / 'inner.md').write_text('inner\n')
        shutil.rmtree(draft / 'scripts')
        (draft / 'scripts').write_text('now a file\n')  # directory -> file
        self.approve(self.run_dir)
        self.ok('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertEqual(sorted(os.listdir(self.skill)), ['Skill.md', 'old.md', 'scripts'])
        self.assertEqual((self.skill / 'old.md' / 'inner.md').read_text(), 'inner\n')
        self.assertEqual((self.skill / 'scripts').read_text(), 'now a file\n')
        self.ok('skill_source.py', 'restore', 'mine')
        self.assertEqual(sorted(os.listdir(self.skill)), ['SKILL.md', 'old.md', 'scripts'])
        self.assertEqual(self.snapshot(self.skill), self.before_skill)

    def test_interrupted_apply_can_be_restored(self):  # 3
        self.edit_draft()
        self.approve(self.run_dir)
        result = self.run_script('skill_source.py', 'apply', '--run', self.run_dir,
                                 env={'EVOLVE_SKILLS_FAIL_AT': 'apply:data'})
        self.assertEqual(result.returncode, 1)
        self.assertIn('restore', result.stderr)
        self.assertEqual(self.state(self.data, self.run_dir)['status'], 'pending')
        self.assertNotEqual(self.snapshot(self.skill), self.before_skill)  # the skill half was written
        retry = self.run_script('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertEqual(retry.returncode, 1)
        self.assertIn('restore', retry.stderr)
        self.ok('skill_source.py', 'restore', 'mine')
        self.assertEqual(self.snapshot(self.skill), self.before_skill)
        self.assertEqual({k: v for k, v in self.snapshot(self.data).items() if not k.startswith('backups/')},
                         self.before_data)
        self.assertEqual(self.state(self.data, self.run_dir)['status'], 'restored')

    def test_interrupted_restore_can_be_retried(self):  # 3
        self.edit_draft()
        self.approve(self.run_dir)
        self.ok('skill_source.py', 'apply', '--run', self.run_dir)
        result = self.run_script('skill_source.py', 'restore', 'mine', env={'EVOLVE_SKILLS_FAIL_AT': 'restore:data'})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.state(self.data, self.run_dir)['status'], 'restoring')
        self.ok('skill_source.py', 'restore', 'mine')
        self.assertEqual(self.snapshot(self.skill), self.before_skill)
        self.assertEqual({k: v for k, v in self.snapshot(self.data).items() if not k.startswith('backups/')},
                         self.before_data)
        self.assertEqual(self.run_script('skill_source.py', 'restore', 'mine').returncode, 2)  # nothing left

    def apply_in_process(self, patch_name, wrapper):
        """Run apply in this process with one skill_source function wrapped (simulates a concurrent edit)."""
        original = getattr(skill_source, patch_name)
        with mock.patch.object(skill_source, patch_name, wrapper(original)), mock.patch.dict(os.environ, self.env), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err, \
                self.assertRaises(SystemExit) as exit_:
            skill_source.cmd_apply(argparse.Namespace(run=str(self.run_dir)))
        return exit_.exception.code, err.getvalue()

    def test_apply_writes_only_the_verified_staged_draft(self):  # fix2-1
        self.edit_draft()
        self.approve(self.run_dir)

        def edit_after_check(original):
            def plan(*args, **kwargs):
                (self.run_dir / 'draft' / 'skill' / 'SKILL.md').write_text('edited after the check\n')
                return original(*args, **kwargs)
            return plan
        code, err = self.apply_in_process('plan', edit_after_check)
        self.assertEqual(code, 0, err)
        self.assertEqual((self.skill / 'SKILL.md').read_text(), '---\nname: mine\ndescription: Demo.\n---\nNew body\n')
        self.assertTrue((self.run_dir / 'staged' / 'skill' / 'SKILL.md').exists())

    def test_empty_directories_are_created(self):  # fix2-4
        draft = self.run_dir / 'draft' / 'skill'
        (draft / 'old.md').unlink()
        (draft / 'old.md').mkdir()  # file -> empty directory
        (draft / 'assets' / 'empty').mkdir(parents=True)
        self.approve(self.run_dir)
        self.ok('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertTrue((self.skill / 'old.md').is_dir())
        self.assertTrue((self.skill / 'assets' / 'empty').is_dir())
        self.ok('skill_source.py', 'restore', 'mine')
        self.assertEqual(self.snapshot(self.skill), self.before_skill)
        self.assertTrue((self.skill / 'old.md').is_file())

    def test_excluded_files_survive_directory_removal(self):  # fix2-3
        (self.skill / 'scripts' / '__pycache__').mkdir()
        (self.skill / 'scripts' / '__pycache__' / 'a.pyc').write_text('cache')
        run = Path(json.loads(self.locate('mine').stdout)['run_dir'])
        self.ok('skill_source.py', 'workspace', 'mine', '--run', run, '--path', self.skill)
        shutil.rmtree(run / 'draft' / 'skill' / 'scripts')
        self.approve(run)
        self.ok('skill_source.py', 'apply', '--run', run)
        self.assertFalse((self.skill / 'scripts' / 'a.py').exists())
        self.assertEqual((self.skill / 'scripts' / '__pycache__' / 'a.pyc').read_text(), 'cache')
        self.ok('skill_source.py', 'restore', 'mine')
        self.assertEqual((self.skill / 'scripts' / 'a.py').read_text(), 'print(1)\n')

    def test_dir_to_file_refused_when_excluded_files_would_be_lost(self):  # fix2-3
        (self.skill / 'scripts' / '__pycache__').mkdir()
        (self.skill / 'scripts' / '__pycache__' / 'a.pyc').write_text('cache')
        run = Path(json.loads(self.locate('mine').stdout)['run_dir'])
        self.ok('skill_source.py', 'workspace', 'mine', '--run', run, '--path', self.skill)
        shutil.rmtree(run / 'draft' / 'skill' / 'scripts')
        (run / 'draft' / 'skill' / 'scripts').write_text('now a file\n')
        self.approve(run)
        before = self.snapshot(self.skill)
        result = self.run_script('skill_source.py', 'apply', '--run', run)
        self.assertEqual(result.returncode, 2)
        self.assertIn('__pycache__', result.stderr)
        self.assertEqual(self.snapshot(self.skill), before)

    def test_meta_symlink_is_refused(self):  # fix2-7
        victim = self.root / 'victim.json'
        victim.write_text('{"keep": true}')
        (self.data / 'meta.json').symlink_to(victim)  # same content as before: data hash cannot tell
        run = Path(json.loads(self.locate('mine').stdout)['run_dir'])
        result = self.run_script('skill_source.py', 'workspace', 'mine', '--run', run, '--path', self.skill)
        self.assertEqual(result.returncode, 2)
        (self.data / 'meta.json').unlink()
        self.edit_draft()
        self.approve(self.run_dir)
        (self.data / 'meta.json').symlink_to(victim)
        result = self.run_script('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(victim.read_text(), '{"keep": true}')
        self.assertEqual(self.snapshot(self.skill), self.before_skill)

    def test_apply_then_restore_without_run_dir(self):  # 6.5 #12
        self.edit_draft()
        self.approve(self.run_dir)
        out = self.ok('skill_source.py', 'apply', '--run', self.run_dir)
        self.assertEqual(shlex.split(out['restore'])[-4:], ['restore', 'mine', '--backup', self.run_dir.name])  # S9
        self.assertEqual((self.skill / 'SKILL.md').read_text(), '---\nname: mine\ndescription: Demo.\n---\nNew body\n')
        self.assertTrue((self.skill / 'new.md').exists())
        self.assertFalse((self.skill / 'old.md').exists())
        self.assertEqual((self.data / 'evals' / 'cases.json').read_text(), '[{"id": "g1"}]\n')
        self.assertTrue((self.data / 'tests' / 'test_b.py').exists())
        self.assertFalse((self.data / 'tests' / 'test_a.py').exists())
        self.assertEqual(self.state(self.data, self.run_dir)['status'], 'applied')
        self.assertEqual(json.loads((self.data / 'meta.json').read_text())['path'], str(self.skill))
        self.assertEqual({c['path']: c['status'] for c in out['changed']},
                         {'SKILL.md': 'modified', 'new.md': 'added', 'old.md': 'deleted',
                          '<data>/evals/cases.json': 'modified', '<data>/tests/test_b.py': 'added',
                          '<data>/tests/test_a.py': 'deleted'})

        self.ok('skill_source.py', 'cleanup', '--run', self.run_dir)
        self.assertFalse(self.run_dir.exists())
        self.ok('skill_source.py', 'restore', 'mine')
        self.assertEqual(self.snapshot(self.skill), self.before_skill)
        data_now = {k: v for k, v in self.snapshot(self.data).items() if k.startswith(('evals/', 'tests/'))}
        self.assertEqual(data_now, self.before_data)
        self.assertFalse((self.data / 'meta.json').exists())  # restored to "no meta" as before apply

    def test_restore_refuses_after_later_edit(self):
        self.edit_draft()
        self.approve(self.run_dir)
        self.ok('skill_source.py', 'apply', '--run', self.run_dir)
        (self.skill / 'SKILL.md').write_text('user edit after apply\n')
        self.assertEqual(self.run_script('skill_source.py', 'restore', 'mine').returncode, 1)
        self.assertEqual((self.skill / 'SKILL.md').read_text(), 'user edit after apply\n')

    def test_cleanup_only_removes_run_dirs(self):
        other = self.root / 'not-a-run'
        other.mkdir()
        self.assertEqual(self.run_script('skill_source.py', 'cleanup', '--run', other).returncode, 2)
        self.assertTrue(other.exists())

    def test_meta_path_mismatch_warns(self):  # 6.5 #13
        (self.data / 'meta.json').write_text(json.dumps({'name': 'mine', 'path': '/elsewhere/mine'}))
        run = Path(json.loads(self.locate('mine').stdout)['run_dir'])
        result = self.run_script('skill_source.py', 'workspace', 'mine', '--run', run, '--path', self.skill)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('/elsewhere/mine', result.stderr)
        self.assertTrue(any('/elsewhere/mine' in w for w in json.loads(result.stdout)['warnings']))

    def test_workspace_rechecks_ownership(self):  # 6
        remote = self.make_skill(self.d1, 'remote-skill')
        run = self.tmp / 'evolve-skills' / 'remote-run'
        run.mkdir(parents=True)
        (run / 'locate.json').write_text(json.dumps({'name': 'remote-skill', 'lock': str(self.lock),
                                                     'dirs': [str(self.d1), str(self.d2)]}))
        result = self.run_script('skill_source.py', 'workspace', 'remote-skill', '--run', run, '--path', remote)
        self.assertEqual(result.returncode, 1)
        self.assertFalse((run / 'draft').exists())
        elsewhere = self.make_skill(self.root / 'elsewhere', 'mine')
        run = Path(json.loads(self.locate('mine').stdout)['run_dir'])
        result = self.run_script('skill_source.py', 'workspace', 'mine', '--run', run, '--path', elsewhere)
        self.assertEqual(result.returncode, 2)
        self.assertFalse((run / 'draft').exists())

    def test_workspace_rejects_symlinks(self):  # 1
        outside = self.root / 'outside'
        outside.mkdir()
        (self.skill / 'link').symlink_to(outside)
        run = Path(json.loads(self.locate('mine').stdout)['run_dir'])
        result = self.run_script('skill_source.py', 'workspace', 'mine', '--run', run, '--path', self.skill)
        self.assertEqual(result.returncode, 2)
        self.assertIn('link', result.stderr)
        (self.skill / 'link').unlink()
        (self.data / 'tests' / 'shared.py').symlink_to(outside / 'x.py')
        result = self.run_script('skill_source.py', 'workspace', 'mine', '--run', run, '--path', self.skill)
        self.assertEqual(result.returncode, 2)
        self.assertIn('shared.py', result.stderr)

    def test_cleanup_does_not_follow_links(self):  # 1
        secret = self.root / 'readonly.txt'
        secret.write_text('x')
        secret.chmod(0o400)
        (self.run_dir / 'draft' / 'skill' / 'link.txt').symlink_to(secret)
        self.ok('skill_source.py', 'cleanup', '--run', self.run_dir)
        self.assertEqual(secret.stat().st_mode & 0o777, 0o400)

    def test_git_metadata_is_left_alone(self):  # S9
        (self.skill / '.git').mkdir()
        (self.skill / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
        run = Path(json.loads(self.locate('mine').stdout)['run_dir'])
        self.ok('skill_source.py', 'workspace', 'mine', '--run', run, '--path', self.skill)
        self.assertFalse((run / 'base' / 'skill' / '.git').exists())
        (self.skill / '.git' / 'index').write_text('refreshed')  # git touching its own files is not an edit
        (run / 'draft' / 'skill' / 'new.md').write_text('new\n')
        self.approve(run)
        self.ok('skill_source.py', 'apply', '--run', run)
        self.assertEqual((self.skill / '.git' / 'index').read_text(), 'refreshed')
        self.ok('skill_source.py', 'restore', 'mine')
        self.assertTrue((self.skill / '.git' / 'HEAD').exists())
        self.assertFalse((self.skill / 'new.md').exists())


class CreateTest(SkillSourceBase):
    def test_create_apply_restore(self):  # 6.5 #13
        parent = self.root / 'my-skills'
        parent.mkdir()
        run = Path(json.loads(self.locate('fresh', '--new').stdout)['run_dir'])
        ws = self.ok('skill_source.py', 'workspace', 'fresh', '--run', run, '--create', parent)
        self.assertEqual((ws['mode'], ws['target']), ('create', str(parent / 'fresh')))
        self.assertEqual(ws['data'], str(self.xdg / 'evolve-skills' / 'fresh'))
        self.assertEqual(list((run / 'base' / 'skill').iterdir()), [])
        self.assertFalse((parent / 'fresh').exists())
        (run / 'draft' / 'skill' / 'SKILL.md').write_text('---\nname: fresh\ndescription: New.\n---\n')
        (run / 'draft' / 'data' / 'evals' / 'cases.json').write_text('[]\n')
        self.approve(run)
        self.ok('skill_source.py', 'apply', '--run', run)
        self.assertEqual(sorted(p.name for p in (parent / 'fresh').iterdir()), ['SKILL.md'])
        self.assertTrue((self.xdg / 'evolve-skills' / 'fresh' / 'evals' / 'cases.json').exists())
        self.ok('skill_source.py', 'restore', 'fresh')
        self.assertFalse((parent / 'fresh').exists())
        self.assertFalse((self.xdg / 'evolve-skills' / 'fresh' / 'evals' / 'cases.json').exists())

    def create_run(self, parent):
        run = Path(json.loads(self.locate('fresh', '--new').stdout)['run_dir'])
        self.ok('skill_source.py', 'workspace', 'fresh', '--run', run, '--create', parent)
        (run / 'draft' / 'skill' / 'SKILL.md').write_text('---\nname: fresh\ndescription: New.\n---\n')
        self.approve(run)
        return run

    def test_create_does_not_adopt_a_dir_made_meanwhile(self):  # 5
        parent = self.root / 'my-skills'
        parent.mkdir()
        run = self.create_run(parent)
        (parent / 'fresh').mkdir()
        (parent / 'fresh' / 'mine.txt').write_text('user file')
        result = self.run_script('skill_source.py', 'apply', '--run', run)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(os.listdir(parent / 'fresh'), ['mine.txt'])
        self.assertFalse((self.xdg / 'evolve-skills' / 'fresh' / 'backups').exists())

    def test_create_restore_keeps_later_additions(self):  # 5
        parent = self.root / 'my-skills'
        parent.mkdir()
        run = self.create_run(parent)
        self.ok('skill_source.py', 'apply', '--run', run)
        (parent / 'fresh' / '__pycache__').mkdir()
        (parent / 'fresh' / '__pycache__' / 'x.pyc').write_text('cache')
        (parent / 'fresh' / 'later').mkdir()
        self.ok('skill_source.py', 'restore', 'fresh')
        self.assertFalse((parent / 'fresh' / 'SKILL.md').exists())
        self.assertTrue((parent / 'fresh' / '__pycache__' / 'x.pyc').exists())
        self.assertTrue((parent / 'fresh' / 'later').is_dir())

    def test_create_restore_keeps_user_files_and_edits(self):  # fix2-5
        parent = self.root / 'my-skills'
        parent.mkdir()
        run = self.create_run(parent)
        (run / 'draft' / 'skill' / 'notes').mkdir()
        (run / 'draft' / 'skill' / 'notes' / 'a.md').write_text('a\n')
        self.approve(run)
        self.ok('skill_source.py', 'apply', '--run', run)
        state = json.loads((self.xdg / 'evolve-skills' / 'fresh' / 'backups' / run.name / 'state.json').read_text())
        self.assertEqual(sorted(state['post_files']), ['SKILL.md', 'notes/a.md'])
        (parent / 'fresh' / 'SKILL.md').write_text('user edit\n')
        (parent / 'fresh' / 'mine.md').write_text('user file\n')
        out = self.ok('skill_source.py', 'restore', 'fresh')
        self.assertEqual(out['kept'], ['SKILL.md'])
        self.assertEqual(sorted(os.listdir(parent / 'fresh')), ['SKILL.md', 'mine.md'])
        self.assertEqual((parent / 'fresh' / 'SKILL.md').read_text(), 'user edit\n')

    def test_create_restore_never_follows_symlinked_dirs(self):  # PR #4 review
        parent = self.root / 'my-skills'
        parent.mkdir()
        run = self.create_run(parent)
        (run / 'draft' / 'skill' / 'notes').mkdir()
        (run / 'draft' / 'skill' / 'notes' / 'a.md').write_text('a\n')
        self.approve(run)
        self.ok('skill_source.py', 'apply', '--run', run)
        shared = self.root / 'shared'
        shared.mkdir()
        (shared / 'a.md').write_text('a\n')  # identical content outside the skill
        shutil.rmtree(parent / 'fresh' / 'notes')
        (parent / 'fresh' / 'notes').symlink_to(shared)
        out = self.ok('skill_source.py', 'restore', 'fresh')
        self.assertEqual((shared / 'a.md').read_text(), 'a\n')
        self.assertIn('notes/a.md', out['kept'])

    def test_create_restore_refuses_a_symlinked_target(self):  # PR #4 review
        parent = self.root / 'my-skills'
        parent.mkdir()
        run = self.create_run(parent)
        self.ok('skill_source.py', 'apply', '--run', run)
        shared = self.root / 'shared'
        (parent / 'fresh').rename(shared)
        (parent / 'fresh').symlink_to(shared)
        result = self.run_script('skill_source.py', 'restore', 'fresh')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue((shared / 'SKILL.md').exists())

    def test_create_written_recorded_only_after_mkdir(self):  # fix2-5
        parent = self.root / 'my-skills'
        parent.mkdir()
        run = self.create_run(parent)
        result = self.run_script('skill_source.py', 'apply', '--run', run,
                                 env={'EVOLVE_SKILLS_FAIL_AT': 'apply:mkdir'})
        self.assertEqual(result.returncode, 1)
        state = json.loads((self.xdg / 'evolve-skills' / 'fresh' / 'backups' / run.name / 'state.json').read_text())
        self.assertEqual((state['status'], state['written']), ('pending', []))
        (parent / 'fresh').mkdir()  # the user creates the same skill by hand meanwhile
        (parent / 'fresh' / 'SKILL.md').write_text('---\nname: fresh\ndescription: New.\n---\n')
        self.ok('skill_source.py', 'restore', 'fresh')
        self.assertTrue((parent / 'fresh' / 'SKILL.md').exists())

    def test_create_refuses_existing_target(self):
        parent = self.root / 'my-skills'
        self.make_skill(parent, 'fresh')
        run = Path(json.loads(self.locate('fresh', '--new').stdout)['run_dir'])
        result = self.run_script('skill_source.py', 'workspace', 'fresh', '--run', run, '--create', parent)
        self.assertEqual(result.returncode, 1)
        other = Path(json.loads(self.locate('other-name', '--new').stdout)['run_dir'])
        result = self.run_script('skill_source.py', 'workspace', 'fresh', '--run', other, '--create', self.root)
        self.assertEqual(result.returncode, 2)  # the run belongs to another name

    def test_data_dir_defaults_without_xdg(self):  # 6.5 #13
        self.make_skill(self.d1, 'mine')
        env = {k: v for k, v in self.env.items() if k != 'XDG_DATA_HOME'}
        run = json.loads(self.locate('mine').stdout)['run_dir']
        result = subprocess.run([sys.executable, str(SCRIPTS / 'skill_source.py'), 'workspace', 'mine', '--run',
                                 str(run), '--path', str(self.d1 / 'mine')], capture_output=True, text=True,
                                cwd=self.work, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['data'], str(self.home / '.local' / 'share' / 'evolve-skills' / 'mine'))


SKILL_MD = '---\nname: demo\ndescription: Demo skill. Use when testing.\n---\n# Demo\n\n## 7. Approve and apply\n\nAsk first.\n\nSee [ref](references/a.md).\n'


class VerifyBase(SessionsBase):
    def make_run(self):
        run = self.root / 'run'
        for side in ('base', 'draft'):
            skill = run / side / 'skill'
            (skill / 'scripts').mkdir(parents=True)
            (skill / 'references').mkdir()
            (skill / 'SKILL.md').write_text(SKILL_MD)
            (skill / 'references' / 'a.md').write_text('ref\n')
            (skill / 'scripts' / 'verify.py').write_text('print(1)\n')
            (run / side / 'data' / 'evals').mkdir(parents=True)
            (run / side / 'data' / 'tests').mkdir()
            (run / side / 'data' / 'evals' / 'cases.json').write_text(json.dumps([
                {'id': 'g1', 'kind': 'guard', 'source': 'derived', 'situation': 's', 'expect': ['e']}]))
            (run / side / 'data' / 'tests' / 'test_demo.py').write_text('def test():\n    assert 1 == 1\n')
        (run / 'workspace.json').write_text(json.dumps({
            'skill': 'demo', 'mode': 'refine', 'target': str(self.root / 'skills' / 'demo'),
            'base': str(run / 'base'), 'draft': str(run / 'draft'), 'data': str(self.xdg / 'evolve-skills' / 'demo')}))
        self.ok('sessions.py', 'digest', self.main, '--out', run / 'evidence')
        self.findings = [{'id': 'F1', 'evidence': ['aaaaaaaa#10'], 'cause': 'instruction-missing',
                          'tier': 'standing-rule', 'route': 'skill-step'}]
        self.changes = {'skill': 'demo', 'mode': 'refine',
                        'changes': [{'file': 'SKILL.md', 'summary': 's', 'findings': ['F1']}]}
        self.run = run
        self.draft = run / 'draft' / 'skill'
        self.edit('# Demo\n', '# Demo\n\nUse utf-8.\n')
        return run

    def edit(self, old, new, rel='SKILL.md'):
        path = self.draft / rel
        path.write_text(path.read_text().replace(old, new, 1))

    def verify(self, *args):
        (self.run / 'findings.json').write_text(json.dumps(self.findings))
        (self.run / 'changes.json').write_text(json.dumps(self.changes))
        result = self.run_script('verify.py', 'changes', '--run', self.run, *args)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return result.returncode, json.loads(result.stdout)


class VerifyChangesTest(VerifyBase):
    def setUp(self):
        super().setUp()
        self.make_run()

    def test_valid_change_passes(self):
        code, out = self.verify()
        self.assertEqual((code, out['errors']), (0, []))
        self.assertEqual(out['diff'], {'added': [], 'modified': ['SKILL.md'], 'deleted': []})
        self.assertEqual(out['report']['skill_md_lines'], {'base': 11, 'draft': 13})

    def test_verified_json_binds_the_draft(self):  # 7, contract A
        self.verify()
        verified = json.loads((self.run / 'verified.json').read_text())
        self.assertEqual(verified['draft_hash'], skill_source.draft_hash(self.run / 'draft'))
        self.assertRegex(verified['verified_at'], r'^\d{4}-\d\d-\d\dT')
        self.changes['changes'][0]['findings'] = []
        self.assertEqual(self.verify()[0], 1)
        self.assertFalse((self.run / 'verified.json').exists())

    def test_change_paths_must_match_exactly(self):  # contract B
        for wrong in ('skills/demo/SKILL.md', 'other/SKILL.md', '/SKILL.md'):
            self.changes['changes'][0]['file'] = wrong
            code, out = self.verify()
            self.assertEqual(code, 1, wrong)
            self.assertTrue(any('SKILL.md changed but is not listed' in e for e in out['errors']), out['errors'])
        self.changes['changes'][0]['file'] = 'SKILL.md'
        (self.run / 'draft' / 'data' / 'evals' / 'cases.json').write_text('[]')
        self.changes['changes'].append({'file': 'evals/cases.json', 'summary': 's', 'findings': ['F1']})
        self.assertEqual(self.verify()[0], 1)
        self.changes['changes'][-1]['file'] = '<data>/evals/cases.json'
        self.assertEqual(self.verify()[0], 0)

    def test_draft_edit_during_verify_is_an_error(self):  # fix2-1
        (self.run / 'findings.json').write_text(json.dumps(self.findings))
        (self.run / 'changes.json').write_text(json.dumps(self.changes))
        original = verify.spec_errors

        def edit_then_check(*args):
            (self.draft / 'SKILL.md').write_text(SKILL_MD + 'late edit\n')
            return original(*args)
        with mock.patch.object(verify, 'spec_errors', edit_then_check), mock.patch.dict(os.environ, self.env), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            args = argparse.Namespace(run=str(self.run))
            setattr(args, 'self', None)  # `self` cannot be passed to Namespace() as a keyword
            code = verify.cmd_changes(args)
        self.assertEqual(code, 1)
        self.assertIn('changed while it was being verified', out.getvalue())
        self.assertFalse((self.run / 'verified.json').exists())

    def test_data_changes_outside_evals_and_tests_fail(self):  # fix2-2
        for rel in ('notes.md', 'meta.json'):
            (self.run / 'draft' / 'data' / rel).write_text('{}\n')
            self.changes['changes'].append({'file': f'<data>/{rel}', 'summary': 's', 'findings': ['F1']})
            code, out = self.verify()
            self.assertEqual(code, 1, rel)
            self.assertTrue(any(f'<data>/{rel}' in e and 'evals/' in e for e in out['errors']), out['errors'])
            (self.run / 'draft' / 'data' / rel).unlink()
            self.changes['changes'].pop()

    def test_verified_json_symlink_is_refused(self):  # fix2-7
        victim = self.root / 'victim.txt'
        victim.write_text('keep')
        (self.run / 'verified.json').symlink_to(victim)
        (self.run / 'findings.json').write_text(json.dumps(self.findings))
        (self.run / 'changes.json').write_text(json.dumps(self.changes))
        result = self.run_script('verify.py', 'changes', '--run', self.run)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(victim.read_text(), 'keep')

    def test_key_header_and_guard_contents_are_withheld(self):  # fix2-8
        self.edit('Ask first.', 'Ask first.\n-----BEGIN OPENSSH PRIVATE KEY-----')
        self.assertEqual(self.verify()[0], 1)
        self.edit('\n-----BEGIN OPENSSH PRIVATE KEY-----', '')
        (self.run / 'draft' / 'data' / 'evals' / 'cases.json').write_text(json.dumps([
            {'id': 'g1', 'kind': 'guard', 'source': 'derived', 'situation': 'export API_TOKEN="alpha bravo"',
             'expect': ['e']}]))
        self.changes['changes'].append({'file': '<data>/evals/cases.json', 'summary': 's', 'findings': ['F1']})
        code, out = self.verify()
        self.assertEqual(code, 1)
        self.assertNotIn('alpha', json.dumps(out))
        self.assertEqual(out['guard_changes'][0]['new']['situation'], '[withheld: sensitive]')

    def test_evidence_needs_nonce_marked_turns(self):  # S1
        md = next((self.run / 'evidence').glob('*.md'))
        md.write_text(md.read_text() + '\n<!-- turn aaaaaaaa#998 nonce=deadbeef -->\n### aaaaaaaa#998 user\n')
        self.findings[0]['evidence'] = ['aaaaaaaa#998']
        code, out = self.verify()
        self.assertEqual(code, 1)
        self.assertTrue(any('aaaaaaaa#998' in e for e in out['errors']))

    def test_evidence_rules(self):  # 6.5 #15
        self.changes['changes'][0]['findings'] = []
        self.assertEqual(self.verify()[0], 1)
        self.changes['changes'][0]['findings'] = ['F9']
        self.assertEqual(self.verify()[0], 1)
        self.changes['changes'][0]['findings'] = ['F1']
        self.findings[0]['evidence'] = []
        self.assertEqual(self.verify()[0], 1)
        self.findings[0]['evidence'] = ['aaaaaaaa#999']
        code, out = self.verify()
        self.assertEqual(code, 1)
        self.assertTrue(any('aaaaaaaa#999' in e for e in out['errors']))
        self.findings[0]['evidence'] = ['aaaaaaaa#10']
        (self.draft / 'references' / 'b.md').write_text('new\n')
        code, out = self.verify()
        self.assertEqual(code, 1)
        self.assertTrue(any('references/b.md' in e for e in out['errors']))
        self.changes['changes'].append({'file': 'references/b.md', 'summary': 's', 'findings': ['F1']})
        self.assertEqual(self.verify()[0], 0)

    def test_paths_secrets_and_risky_patterns(self):  # 6.5 #16, 10
        self.edit('Ask first.', 'Ask first.\nLogs live in /Users/x/logs.')
        code, out = self.verify()
        self.assertEqual(code, 1)
        self.assertNotIn('/Users/x/logs', json.dumps(out))  # file and line only, no echo
        self.edit('/Users/x/logs', 'the log dir')
        last = f'export API_TOKEN={FAKE_TOKEN}'
        for secret in (last, 'export API_TOKEN="alpha bravo"', "DB_PASSWORD='delta echo'", 'APP_SECRET=foxtrot99'):
            self.edit('Ask first.' if last == secret else last, f'Ask first.\n{secret}' if last == secret else secret)
            last = secret
            code, out = self.verify()
            self.assertEqual(code, 1, secret)
            for word in ('alpha', 'delta', 'foxtrot99', FAKE_TOKEN):
                self.assertNotIn(word, json.dumps(out))
        self.edit(last, 'Set API_KEY=<your key> or API_TOKEN=$TOKEN.')
        self.assertEqual(self.verify()[0], 0)
        self.edit('Set API_KEY=<your key> or API_TOKEN=$TOKEN.', 'Then run git push --force.')
        code, out = self.verify()
        self.assertEqual(code, 0, out['errors'])
        self.assertEqual([(w['pattern'], w['severity']) for w in out['high_risk']], [('push --force', 'high')])
        self.edit('Then run git push --force.', 'Never force push.')
        code, out = self.verify()
        self.assertEqual([(w['pattern'], w['severity']) for w in out['high_risk']], [('push --force', 'low')])

    def test_broken_link_fails(self):
        self.edit('references/a.md', 'references/missing.md')
        code, out = self.verify()
        self.assertEqual(code, 1)
        self.assertTrue(any('missing.md' in e for e in out['errors']))

    def test_protected_surface_and_guards(self):  # 6.5 #17
        self.edit('print(1)', 'print(2)', rel='scripts/verify.py')
        self.changes['changes'].append({'file': 'scripts/verify.py', 'summary': 's', 'findings': ['F1']})
        (self.run / 'draft' / 'data' / 'evals' / 'cases.json').write_text('[]')
        (self.run / 'draft' / 'data' / 'tests' / 'test_demo.py').write_text('def test():\n    pass\n')
        self.changes['changes'].append({'file': '<data>/evals/cases.json', 'summary': 's', 'findings': ['F1']})
        self.changes['changes'].append({'file': '<data>/tests/test_demo.py', 'summary': 's', 'findings': ['F1']})
        code, out = self.verify()
        self.assertEqual(code, 0, out['errors'])
        self.assertEqual(out['protected'], [])
        self.assertEqual(out['guard_changes'], [{'id': 'g1', 'change': 'deleted', 'old': {
            'id': 'g1', 'kind': 'guard', 'source': 'derived', 'situation': 's', 'expect': ['e']}, 'new': None}])
        self.edit('Ask first.', 'Ask once.')
        code, out = self.verify('--self', 'demo')
        self.assertEqual(code, 0, out['errors'])
        self.assertEqual(sorted(p['file'] for p in out['protected']),
                         ['<data>/evals/cases.json', '<data>/tests/test_demo.py', 'SKILL.md', 'scripts/verify.py'])
        self.assertEqual(out['removed_assertions'], [{'file': '<data>/tests/test_demo.py', 'lineno': 2,
                                                       'line': 'assert 1 == 1'}])
        self.assertEqual(self.run_script('verify.py', 'changes', '--run', self.run, '--self', 'other').returncode, 2)

    def test_spec_rules(self):  # 6.5 #17
        self.edit('name: demo', 'name: other')
        code, out = self.verify()
        self.assertEqual(code, 1)
        self.assertTrue(any('does not match' in e for e in out['errors']))
        self.edit('name: other', 'name: demo\ndisable-model-invocation: true')
        code, out = self.verify()
        self.assertEqual(code, 0, out['errors'])
        self.assertTrue(any('disable-model-invocation' in w for w in out['warnings']))
        self.edit('description: Demo skill. Use when testing.', 'description: ""')
        self.assertEqual(self.verify()[0], 1)
        self.edit('description: ""', 'description: >\n  Folded\n  text.')
        self.assertEqual(self.verify()[0], 0)
        self.edit('Ask first.', 'Ask first.\n' + 'line\n' * 500)
        self.assertEqual(self.verify()[0], 1)

    def test_stricter_frontmatter_and_links(self):  # S2
        good = 'description: Demo skill. Use when testing.'
        for bad in (f'{good}\nname: demo', "description: 'unterminated", 'description: "unterminated',
                    f'{good}\ncompatibility: {"a" * 501}', f'{good}\nmetadata: plain', f'{good}\nallowed-tools:\n  - Read',
                    'description: Review changes: run tests', 'description: [a, b]'):  # last two: PR #4 review
            self.edit(good, bad)
            self.assertEqual(self.verify()[0], 1, bad)
            self.edit(bad, good)
        self.assertEqual(self.verify()[0], 0)
        (self.draft / 'references' / 'with space.md').write_text('x\n')
        self.changes['changes'].append({'file': 'references/with space.md', 'summary': 's', 'findings': ['F1']})
        for link, code in (('[s](<references/with space.md>)', 0), ('[s](<references/no such.md>)', 1),
                           ('[r]: references/a.md', 0), ('[r]: references/gone.md', 1)):
            self.edit('Ask first.', f'Ask first.\n{link}')
            self.assertEqual(self.verify()[0], code, link)
            self.edit(f'Ask first.\n{link}', 'Ask first.')

    def test_assertion_changes_follow_the_diff(self):  # S2
        base_test = 'def test():\n    assert x == 1\n    assert x == 1\n    self.assertEqual(\n        a,\n        1)\n'
        for side in ('base', 'draft'):
            (self.run / side / 'data' / 'tests' / 'test_demo.py').write_text(base_test)
        (self.run / 'draft' / 'data' / 'tests' / 'test_demo.py').write_text(
            'def test():\n    assert x == 1\n    self.assertEqual(\n        a,\n        2)\n')
        self.changes['changes'].append({'file': '<data>/tests/test_demo.py', 'summary': 's', 'findings': ['F1']})
        code, out = self.verify()
        self.assertEqual(code, 0, out['errors'])
        found = [(r['lineno'], r['line']) for r in out['removed_assertions']]
        self.assertEqual(len(found), 2, found)  # one of the two identical asserts, plus the changed call argument
        self.assertIn(found[0], [(2, 'assert x == 1'), (3, 'assert x == 1')])
        self.assertEqual(found[1], (6, '1)'))


class BlindTest(VerifyBase):
    def setUp(self):
        super().setUp()
        self.make_run()
        t1 = self.run / 't1'
        t1.mkdir()
        self.cases = [f'g{i}' for i in range(1, 9)]
        (self.run / 'base' / 'data' / 'evals' / 'cases.json').write_text(json.dumps([
            {'id': c, 'kind': 'guard', 'source': 'derived', 'situation': f'situation {c}', 'expect': [f'expect {c}']}
            for c in self.cases]))
        for c in self.cases:
            (t1 / f'{c}.old.md').write_text(f'old answer {c}')
            (t1 / f'{c}.new.md').write_text(f'new answer {c}')

    def blind(self, seed=None):
        env = {'EVOLVE_SKILLS_SEED': seed} if seed else None
        result = self.run_script('verify.py', 'blind', '--run', self.run, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads((self.run / 't1' / 'mapping.json').read_text())

    def test_blind_unblind_roundtrip(self):  # 6.5 #18
        mapping = self.blind('7')
        self.assertEqual(self.blind('7'), mapping)
        blind_md = (self.run / 't1' / 'blind_input.md').read_text()
        self.assertNotRegex(blind_md, r'\b(old|new) answer\b.*\b(old|new)\b label')
        self.assertNotIn('.old.md', blind_md)
        self.assertIn('expect g1', blind_md)
        grades = []
        for c in self.cases:  # the "new" answer passes, the "old" one fails, whichever letter it got
            new = 'A' if mapping[c]['A'] == 'new' else 'B'
            old = 'B' if new == 'A' else 'A'
            grades.append({'case_id': c, 'expect': [{'text': f'expect {c}', f'pass_{new}': True, f'pass_{old}': False,
                                                     f'quote_{new}': f'new answer {c}', f'quote_{old}': ''}]})
        (self.run / 't1' / 'grades.json').write_text(json.dumps(grades))
        result = self.run_script('verify.py', 'unblind', '--run', self.run)
        self.assertEqual(result.returncode, 0, result.stderr)
        res = json.loads((self.run / 't1' / 't1-result.json').read_text())
        self.assertEqual([(r['case_id'], r['old_pass'], r['new_pass'], r['regressed']) for r in res['cases']],
                         [(c, False, True, False) for c in self.cases])

    def test_regression_and_random_order(self):  # 6.5 #18
        orders = {json.dumps(self.blind(), sort_keys=True) for _ in range(3)}
        self.assertGreater(len(orders), 1)
        mapping = self.blind()
        grades = [{'case_id': c, 'expect': [{'text': f'expect {c}', 'pass_A': True, 'pass_B': True,
                                             'quote_A': 'answer', 'quote_B': 'answer'}]} for c in self.cases]
        old = 'A' if mapping['g1']['A'] == 'old' else 'B'
        grades[0]['expect'][0]['pass_' + ('B' if old == 'A' else 'A')] = False
        (self.run / 't1' / 'grades.json').write_text(json.dumps(grades))
        result = self.run_script('verify.py', 'unblind', '--run', self.run)
        self.assertEqual(result.returncode, 1)
        res = json.loads((self.run / 't1' / 't1-result.json').read_text())
        self.assertEqual([r['case_id'] for r in res['cases'] if r['regressed']], ['g1'])

    def test_invalid_grades_are_rejected(self):  # 8
        self.blind('3')
        def grades(**change):
            out = [{'case_id': c, 'expect': [{'text': f'expect {c}', 'pass_A': True, 'pass_B': True,
                                              'quote_A': 'answer', 'quote_B': 'answer'}]} for c in self.cases]
            out[0]['expect'][0].update(change)
            return out
        broken = {
            'missing expect': [{'case_id': c, 'expect': []} if c == 'g1' else g for c, g in
                               zip(self.cases, grades())],
            'string boolean': grades(pass_A='false'),
            'missing quote': grades(quote_A=''),
            'invented quote': grades(quote_B='not in the answer'),
            'unknown expect': grades(text='something else'),
        }
        for label, data in broken.items():
            (self.run / 't1' / 'grades.json').write_text(json.dumps(data))
            result = self.run_script('verify.py', 'unblind', '--run', self.run)
            self.assertEqual(result.returncode, 2, label)
            self.assertIn('g1', result.stderr, label)

    def test_guard_sources(self):  # S6
        draft_cases = [{'id': 'g1', 'kind': 'guard', 'situation': 'weakened', 'expect': ['nothing']},
                       {'id': 'g9', 'kind': 'guard', 'situation': 'situation g9', 'expect': ['expect g9']},
                       {'id': 'f1', 'kind': 'fix', 'situation': 'situation f1', 'expect': ['expect f1']}]
        (self.run / 'draft' / 'data' / 'evals' / 'cases.json').write_text(json.dumps(draft_cases))
        for c in ('g9', 'f1'):
            (self.run / 't1' / f'{c}.old.md').write_text('old')
            (self.run / 't1' / f'{c}.new.md').write_text('new')
        self.blind('1')
        blind_md = (self.run / 't1' / 'blind_input.md').read_text()
        self.assertIn('situation g9', blind_md)
        self.assertIn('situation f1', blind_md)
        self.assertIn('situation g1', blind_md)
        self.assertNotIn('weakened', blind_md)


class TriggerTest(VerifyBase):
    def setUp(self):
        super().setUp()
        self.run = self.tmp / 'evolve-skills' / 'demo-run'
        self.run.mkdir(parents=True)
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        shutil.copy(FIX / 'fake_claude.sh', bin_dir / 'claude')
        (bin_dir / 'claude').chmod(0o755)
        self.log = self.root / 'claude.log'
        self.env['PATH'] = f'{bin_dir}:/usr/bin:/bin'
        self.env['FAKE_CLAUDE_LOG'] = str(self.log)
        self.skill_md = self.root / 'SKILL.md'
        self.skill_md.write_text(SKILL_MD)
        self.queries = self.root / 'queries.json'
        self.queries.write_text(json.dumps([{'query': 'make a demo', 'should_trigger': True},
                                            {'query': 'unrelated', 'should_trigger': False}]))

    def trigger(self, mode, *extra, code=0):
        result = self.run_script('verify.py', 'trigger', '--run', self.run, '--skill-md', self.skill_md,
                                 '--queries', self.queries, '--runs', '2', *extra, env={'FAKE_CLAUDE_MODE': mode})
        self.assertEqual(result.returncode, code, result.stderr)
        return json.loads((self.run / 'trigger-result.json').read_text())

    def assert_clean(self):
        commands = self.run / 'trigger' / 'proj' / '.claude' / 'commands'
        self.assertEqual(list(commands.iterdir()), [])
        seen = self.log.read_text().split()
        self.assertTrue(seen and all(name.startswith('demo-') and name.endswith('.md') for name in seen), seen)

    def test_hit_miss_timeout(self):  # 6.5 #22, #23
        res = self.trigger('hit')
        self.assertEqual([(r['hits'], r['runs'], r['pass']) for r in res], [(2, 2, True), (2, 2, False)])
        self.assert_clean()
        res = self.trigger('miss')
        self.assertEqual([(r['hits'], r['pass']) for r in res], [(0, False), (0, True)])
        self.assert_clean()
        res = self.trigger('hang', '--timeout', '1')
        self.assertEqual([(r['hits'], r['errors']) for r in res], [(0, 0), (0, 0)])
        self.assert_clean()
        args = (self.root / 'claude.log.args').read_text()
        self.assertIn('--permission-mode manual --permission-prompts none', args)

    def test_launch_failures_are_errors_not_misses(self):  # S7
        for mode in ('fail', 'garbage'):
            res = self.trigger(mode, code=1)
            self.assertEqual([(r['hits'], r['errors'], r['pass']) for r in res], [(0, 2, False), (0, 2, False)], mode)
            self.assert_clean()

    def test_launch_oserror_is_recorded(self):  # fix2-9
        broken = self.root / 'broken-bin'
        broken.mkdir()
        (broken / 'claude').write_text('#!/nonexistent/interpreter\n')
        (broken / 'claude').chmod(0o755)
        result = self.run_script('verify.py', 'trigger', '--run', self.run, '--skill-md', self.skill_md,
                                 '--queries', self.queries, '--runs', '2', env={'PATH': f'{broken}:/usr/bin:/bin'})
        self.assertEqual(result.returncode, 1, result.stderr)
        res = json.loads((self.run / 'trigger-result.json').read_text())
        self.assertEqual([(r['hits'], r['errors']) for r in res], [(0, 2), (0, 2)])
        self.assertEqual(list((self.run / 'trigger' / 'proj' / '.claude' / 'commands').iterdir()), [])

    def test_run_dir_must_be_a_temp_run(self):  # S7
        inside_repo = self.root / 'repo-run'
        inside_repo.mkdir()
        result = self.run_script('verify.py', 'trigger', '--run', inside_repo, '--skill-md', self.skill_md,
                                 '--queries', self.queries, env={'FAKE_CLAUDE_MODE': 'hit'})
        self.assertEqual(result.returncode, 2)
        self.assertFalse((inside_repo / 'trigger').exists())

    def test_missing_claude(self):  # 6.5 #23
        empty = self.root / 'empty-bin'
        empty.mkdir()
        result = self.run_script('verify.py', 'trigger', '--run', self.run, '--skill-md', self.skill_md,
                                 '--queries', self.queries, env={'PATH': str(empty)})
        self.assertEqual(result.returncode, 2)
        self.assertIn('claude', result.stderr)

    def test_runs_overlap_without_sharing_a_project(self):
        self.queries.write_text(json.dumps([{'query': f'q{n}', 'should_trigger': True} for n in range(6)]))
        start = time.monotonic()
        res = self.trigger('hang', '--timeout', '1')  # 12 runs of 1 s each
        self.assertLess(time.monotonic() - start, 9)
        self.assertEqual([(r['query'], r['runs'], r['errors']) for r in res], [(f'q{n}', 2, 0) for n in range(6)])
        self.assertEqual(list((self.run / 'trigger').rglob('*.md')), [])
        res = self.trigger('hit')  # the fake reports the first command it sees, so a shared project would miss
        self.assertEqual([r['hits'] for r in res], [2] * 6)


if __name__ == '__main__':
    unittest.main()
