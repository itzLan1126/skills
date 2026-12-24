"""review_map.py against temp git repos."""
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'skills' / 'review' / 'scripts' / 'review_map.py'
PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x01\x02'


def lines(n, prefix='line'):
    return ''.join(f'{prefix} {i}\n' for i in range(n))


class ReviewMapTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / 'repo'
        self.env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
                    'GIT_COMMITTER_EMAIL': 't@t', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
                    'GIT_CEILING_DIRECTORIES': str(self.root)}
        self.git('init', '-q', '-b', 'main', str(self.repo), cwd=self.root)

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.repo, capture_output=True, encoding='utf-8',
                              env=self.env, check=True).stdout

    def write(self, path, content):
        path = self.repo / path
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding='utf-8')

    def commit(self, files, message='c'):
        for path, content in files.items():
            self.write(path, content)
        self.git('add', '-A')
        self.git('commit', '-q', '--allow-empty', '-m', message)

    def run_map(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or self.repo, capture_output=True,
                              encoding='utf-8', env=self.env)

    def raw_map(self, *args):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, capture_output=True,
                                env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def raw_diff(self, *args):
        result = subprocess.run(['git', 'diff', '--no-color', '--no-ext-diff', '-M', '-U3', *args],
                                cwd=self.repo, capture_output=True, env=self.env)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return result.stdout

    def map_ok(self, *args):
        result = self.run_map(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    @staticmethod
    def entries(out):
        """[(file line, [unit lines])] from a map."""
        found = []
        for line in out.splitlines():
            if line.startswith('    '):
                found[-1][1].append(line.strip())
            elif re.search(r' #[0-9a-f]{8}', line):
                found.append((line, []))
        return found

    def entry(self, out, path):
        matches = [e for e in self.entries(out) if re.search(rf'(^|\s){re.escape(path)}\s', e[0])]
        self.assertEqual(len(matches), 1, out)
        return matches[0]

    def ids(self, out):
        return [unit.split()[0] for _, units in self.entries(out) for unit in units]

    def paths(self, out):
        pattern = r'\S+\s+(.+?)\s+(?:[+−]\d+\s+)*(?:code|test|docs|config|generated)\s+#'
        return {re.match(pattern, line)[1] for line, _ in self.entries(out)}

    # 1
    def test_statuses_and_counts(self):
        self.commit({'mod.txt': 'a\nb\nc\n', 'del.txt': 'x\ny\nz\n', 'old.txt': lines(5), 'bin.dat': b'\x00\x01'})
        self.write('mod.txt', 'a\nB\nc\n')
        self.write('new.txt', 'n1\nn2\n')
        self.git('add', 'new.txt')
        self.git('rm', '-q', 'del.txt')
        self.git('mv', 'old.txt', 'renamed.txt')
        self.write('bin.dat', b'\x00\x02')
        out = self.map_ok()
        line, units = self.entry(out, 'mod.txt')
        self.assertTrue(line.startswith('M   mod.txt'), line)
        self.assertIn('+1 −1', line)
        self.assertRegex(units[0], r'^H\d @@ -1,3 \+1,3 @@$')
        line, _ = self.entry(out, 'new.txt')
        self.assertTrue(line.startswith('A   new.txt'), line)
        self.assertRegex(line, r'\+2\s')
        line, _ = self.entry(out, 'del.txt')
        self.assertTrue(line.startswith('D   del.txt'), line)
        self.assertRegex(line, r'\s−3\s')
        line, units = self.entry(out, 'renamed.txt')
        self.assertTrue(line.startswith('R   old.txt → renamed.txt'), line)
        self.assertTrue(units[0].startswith('E'), units)
        line, units = self.entry(out, 'bin.dat')
        self.assertTrue(line.startswith('M   bin.dat'), line)
        self.assertIn('risk: binary', line)
        self.assertEqual(units, ['B1'])
        self.assertIn('[SUMMARY] reviewable: 7 lines (+3 −4) in 5 files', out)

    # 2
    def test_untracked_listed_without_touching_index(self):
        self.commit({'a.py': 'a\n', 'same.py': 's\n'})
        self.write('a.py', 'b\n')
        self.write('notes.py', 'one\ntwo\n')
        os.utime(self.repo / 'same.py', (1_000_000_000, 1_000_000_000))  # stale stat, same content
        index = self.repo / '.git' / 'index'
        before = index.read_bytes()
        out = self.map_ok()
        line, units = self.entry(out, 'notes.py')
        self.assertTrue(line.startswith('??  notes.py'), line)
        self.assertEqual(units, ['U1 new file'])
        self.assertEqual(index.read_bytes(), before)

    # 3
    def test_staged_and_default_targets(self):
        self.commit({'a.py': 'a\n', 'b.py': 'b\n'})
        self.write('a.py', 'A\n')
        self.git('add', 'a.py')
        self.write('b.py', 'B\n')
        self.write('c.py', 'c\n')
        self.assertEqual(self.paths(self.map_ok('--staged')), {'a.py'})
        self.assertEqual(self.paths(self.map_ok()), {'a.py', 'b.py', 'c.py'})
        self.assertIn('[SUMMARY] target: index vs HEAD', self.map_ok('--staged'))

    # 4
    def test_range_targets(self):
        self.commit({'base.py': 'base\n'})
        self.git('switch', '-q', '-c', 'side')
        self.commit({'side.py': 'side\n'})
        self.git('switch', '-q', 'main')
        self.commit({'main.py': 'main\n'})
        self.git('switch', '-q', 'side')
        three = self.paths(self.map_ok('main...side'))
        two = self.paths(self.map_ok('main..side'))
        self.assertEqual(three, {'side.py'})
        self.assertEqual(two, {'side.py', 'main.py'})
        self.write('base.py', 'changed\n')
        self.assertEqual(self.paths(self.map_ok('HEAD~1')), {'side.py', 'base.py'})

    # 5
    def test_generated_files(self):
        lock = lines(40, 'dep')
        self.commit({'package-lock.json': lock, 'app.py': 'a\n'})
        self.write('package-lock.json', 'x\n' + lock.replace('dep 39\n', 'y\n'))
        self.write('app.py', 'b\n')
        self.write('web/package-lock.json', '{}\n')
        self.write('logo.png', PNG)
        out = self.map_ok()
        line, units = self.entry(out, 'package-lock.json')
        self.assertIn(' generated ', line)
        self.assertIn('(skim)', line)
        self.assertEqual(len(units), 1)
        self.assertTrue(units[0].startswith('G'), units)
        _, units = self.entry(out, 'web/package-lock.json')
        self.assertTrue(units[0].startswith('G'), units)
        _, units = self.entry(out, 'logo.png')
        self.assertEqual(units, ['B1'])
        self.assertIn('[SUMMARY] reviewable: 2 lines (+1 −1) in 2 files', out)
        self.assertIn('skim: 2 files', out)

    # 6
    def test_risk_tags(self):
        self.commit({'.github/workflows/x.yml': 'on: push\n', 'tests/test_a.py': 'pass\n', 'docs/a.md': '# a\n'})
        self.write('.github/workflows/x.yml', 'on: pull_request\n')
        self.write('db/migrations/001.sql', 'create table t();\n')
        self.git('rm', '-q', 'tests/test_a.py', 'docs/a.md')
        out = self.map_ok()
        self.assertIn('risk: ci', self.entry(out, '.github/workflows/x.yml')[0])
        self.assertIn('risk: migration', self.entry(out, 'db/migrations/001.sql')[0])
        self.assertIn('risk: deleted-test', self.entry(out, 'tests/test_a.py')[0])
        self.assertNotIn('risk', self.entry(out, 'docs/a.md')[0])

    # 7
    def test_budget_boundary(self):
        self.commit({})
        self.write('big.py', lines(400))
        self.assertNotIn('over budget', self.map_ok())
        self.write('big.py', lines(401))
        self.assertIn('[WARN] over budget: 401 reviewable lines > 400 — split into rounds', self.map_ok())

    # 8
    def test_empty_and_errors(self):
        self.commit({'a.py': 'a\n'})
        self.assertEqual(self.run_map().returncode, 1)
        result = self.run_map('nope-ref')
        self.assertEqual(result.returncode, 2)
        self.assertIn('nope-ref', result.stderr)
        result = self.run_map('main..nope-ref')
        self.assertEqual(result.returncode, 2)
        self.assertIn('nope-ref', result.stderr)
        plain = self.root / 'plain'
        plain.mkdir()
        self.assertEqual(self.run_map(cwd=plain).returncode, 2)
        self.assertEqual(self.run_map('--staged', 'HEAD').returncode, 2)

    # 9
    def test_stable_ids_and_hashes(self):
        self.commit({'a.py': lines(5), 'b.py': lines(5)})
        self.write('a.py', lines(6))
        self.write('b.py', lines(4))
        self.write('u.py', 'u\n')
        first = self.map_ok()
        self.assertEqual(self.map_ok(), first)

        def hashes(out):
            files = {path: re.search(r'#([0-9a-f]{8})', self.entry(out, path)[0])[1] for path in ('a.py', 'b.py', 'u.py')}
            return files, re.search(r'patch ([0-9a-f]{12})', out)[1]

        files, total = hashes(first)
        self.write('a.py', lines(7))
        files2, total2 = hashes(self.map_ok())
        self.assertNotEqual(files2['a.py'], files['a.py'])
        self.assertEqual(files2['b.py'], files['b.py'])
        self.assertEqual(files2['u.py'], files['u.py'])
        self.assertNotEqual(total2, total)
        self.write('u.py', 'v\n')
        files3, total3 = hashes(self.map_ok())
        self.assertNotEqual(files3['u.py'], files2['u.py'])
        self.assertNotEqual(total3, total2)

    # 10
    def test_extract_all_loses_nothing(self):
        self.commit({'a.py': lines(30), 'gone.py': 'g\n', 'old.py': lines(10), 'img.bin': b'\x00a',
                     'package-lock.json': '{}\n'})
        self.write('a.py', 'top\n' + lines(30)[:-8] + 'tail\n')
        self.git('rm', '-q', 'gone.py')
        self.git('mv', 'old.py', 'new.py')
        self.write('new.py', lines(10) + 'more\n')
        self.write('img.bin', b'\x00b')
        self.write('package-lock.json', '{"a": 1}\n')
        self.write('u1.py', 'u1\n')
        self.write('dir/u2.md', 'u2\n')
        out = self.map_ok()
        ids = self.ids(out)
        self.assertIn('H2', ids)
        expected = self.raw_diff('HEAD')
        for path in ('dir/u2.md', 'u1.py'):
            expected += self.raw_diff('--no-index', '--', '/dev/null', path)
        self.assertIn(b'Binary files', expected)
        self.assertIn(b'rename from old.py', expected)
        self.assertEqual(self.raw_map('--extract', ','.join(ids)), expected)

    # 11
    def test_extract_single_hunk(self):
        self.commit({'a.py': lines(30)})
        self.write('a.py', lines(30).replace('line 1\n', 'first\n').replace('line 28\n', 'last\n'))
        out = self.map_ok()
        self.assertEqual(self.ids(out), ['H1', 'H2'])
        header, h1, h2 = re.split(rb'^(?=@@ )', self.raw_diff('HEAD'), flags=re.MULTILINE)
        self.assertIn(b'+last\n', h2)
        self.assertEqual(self.raw_map('--extract', 'H2'), header + h2)

    # 12
    def test_mode_change_and_empty_file(self):
        self.commit({'run.sh': 'echo\n'})
        (self.repo / 'run.sh').chmod(0o755)
        self.write('empty.txt', '')
        self.git('add', 'empty.txt')
        out = self.map_ok()
        self.assertTrue(self.entry(out, 'run.sh')[1][0].startswith('E'))
        self.assertTrue(self.entry(out, 'empty.txt')[1][0].startswith('E'))
        extract = self.map_ok('--extract', ','.join(self.ids(out)))
        self.assertIn('old mode 100644\nnew mode 100755\n', extract)
        self.assertIn('new file mode 100644\n', extract)

    # 13
    def test_check_coverage(self):
        self.commit({'a.py': lines(30)})
        self.write('a.py', lines(30).replace('line 1\n', 'first\n').replace('line 28\n', 'last\n'))
        self.write('u.py', 'u\n')
        self.assertEqual(self.ids(self.map_ok()), ['H1', 'H2', 'U1'])
        cases = [('H1,U1', 1, '[FAIL] missing: H2\n'), ('H1,H2,H2,U1', 1, '[FAIL] duplicate: H2\n'),
                 ('H1,H2,U1,X9', 1, '[FAIL] unknown: X9\n'), ('U1,H2,H1', 0, '[PASS] coverage: complete\n'),
                 ('H1,H1,Z1', 1, '[FAIL] missing: H2,U1\n[FAIL] duplicate: H1\n[FAIL] unknown: Z1\n')]
        for ids, code, expected in cases:
            with self.subTest(ids=ids):
                result = self.run_map('--check-coverage', ids)
                self.assertEqual((result.returncode, result.stdout), (code, expected), result.stderr)

    # 14
    def test_unicode_and_space_paths(self):
        self.commit({'空 格.txt': 'a\n'})
        self.write('空 格.txt', 'b\n')
        self.write('中文 目录/文件 名.py', 'x\n')
        out = self.map_ok()
        self.assertTrue(self.entry(out, '空 格.txt')[0].startswith('M   空 格.txt'))
        self.assertTrue(self.entry(out, '中文 目录/文件 名.py')[0].startswith('??  中文 目录/文件 名.py'))
        extract = self.map_ok('--extract', ','.join(self.ids(out)))
        for text in (out, extract):
            self.assertNotIn('\\3', text)
            self.assertNotIn('"', text)
        self.assertIn('+++ b/中文 目录/文件 名.py', extract)

    def test_type_change_is_two_entries(self):
        self.commit({'link': 'plain\n', 'target.txt': 't\n'})
        (self.repo / 'link').unlink()
        (self.repo / 'link').symlink_to('target.txt')
        out = self.map_ok()
        typed = [line for line, _ in self.entries(out) if line.startswith('T   link ')]
        self.assertEqual(len(typed), 2, out)
        self.assertEqual(self.raw_map('--extract', ','.join(self.ids(out))), self.raw_diff('HEAD'))

    def test_untracked_empty_file_is_u(self):
        self.commit({})
        self.write('empty.txt', '')
        out = self.map_ok()
        self.assertEqual(self.entry(out, 'empty.txt')[1], ['U1 new file'])
        self.assertIn('new file mode 100644\n', self.map_ok('--extract', 'U1'))

    def test_expect_rejects_stale_map(self):
        self.commit({'a.py': 'a\n'})
        self.write('a.py', 'b\n')
        old = re.search(r'patch ([0-9a-f]{12})', self.map_ok())[1]
        self.assertIn('+b', self.map_ok('--extract', 'H1', '--expect', old))
        self.assertEqual(self.map_ok('--check-coverage', 'H1', '--expect', old), '[PASS] coverage: complete\n')
        self.write('a.py', 'c\n')
        new = re.search(r'patch ([0-9a-f]{12})', self.map_ok())[1]
        for args in (['--extract', 'H1'], ['--check-coverage', 'H1'], []):
            with self.subTest(args=args):
                result = self.run_map(*args, '--expect', old)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, f'[ERROR] map changed: expected {old}, now {new}; rerun the map\n')

    def test_quoted_paths_pair_with_patches(self):
        weird = 'we"ird\\na\tme.txt'
        self.commit({'a.txt': 'a\n', 'm.txt': 'm\n', weird: 'w\n'})
        self.write('a.txt', 'A\n')
        self.write(weird, 'W\n')
        os.utime(self.repo / 'm.txt', (1_000_000_000, 1_000_000_000))  # stat-only: raw entry, no patch
        out = self.map_ok()
        self.assertEqual(self.ids(out), ['H1', 'H2'])
        self.assertEqual(self.raw_map('--extract', 'H1,H2'), self.raw_diff('HEAD'))

    def test_extract_rejects_unknown_id(self):
        self.commit({'a.py': 'a\n'})
        self.write('a.py', 'b\n')
        result = self.run_map('--extract', 'H1,H9')
        self.assertEqual(result.returncode, 2)
        self.assertIn('H9', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_runs_from_subdirectory(self):
        self.commit({'pkg/a.py': 'a\n'})
        self.write('pkg/a.py', 'b\n')
        self.write('top.py', 't\n')
        result = self.run_map(cwd=self.repo / 'pkg')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.paths(result.stdout), {'pkg/a.py', 'top.py'})

    def test_expect_detects_renumbered_ids(self):
        self.commit({'base.py': 'x\n'})
        self.write('a.py', 'a\n')
        self.write('b.py', 'b\n')
        old = re.search(r'patch ([0-9a-f]{12})', self.map_ok())[1]
        self.git('add', 'a.py')  # same patch bytes, but a.py moves from U1 to H1 and b.py becomes U1
        result = self.run_map('--extract', 'U1', '--expect', old)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('map changed', result.stderr)

    def test_unmerged_paths_stop_the_map(self):
        self.commit({'a.py': 'base\n', 'b.py': 'b\n'})
        self.git('switch', '-q', '-c', 'side')
        self.commit({'a.py': 'side\n'})
        self.git('switch', '-q', 'main')
        self.commit({'a.py': 'main\n'})
        subprocess.run(['git', 'merge', '-q', 'side'], cwd=self.repo, capture_output=True, env=self.env)
        self.write('b.py', 'b2\n')
        self.git('add', 'b.py')
        for args in ([], ['--staged'], ['--check-coverage', 'H1']):
            with self.subTest(args=args):
                result = self.run_map(*args)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertEqual(result.stdout, '')
                self.assertIn('unmerged path: a.py', result.stderr)

    def test_submodule_change_ignores_diff_submodule_config(self):
        self.commit({'x.py': 'x\n'})
        sub = self.root / 'sub'
        self.git('init', '-q', '-b', 'main', str(sub), cwd=self.root)
        self.git('commit', '-q', '--allow-empty', '-m', 's1', cwd=sub)
        self.git('-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(sub), 'sub')
        self.git('commit', '-q', '-m', 'add sub')
        self.git('commit', '-q', '--allow-empty', '-m', 's2', cwd=self.repo / 'sub')
        for mode in ('log', 'diff'):
            with self.subTest(mode=mode):
                self.git('config', 'diff.submodule', mode)
                out = self.map_ok()
                self.assertEqual(self.entry(out, 'sub')[1], ['H1 @@ -1 +1 @@'])
                self.assertIn('+Subproject commit ', self.map_ok('--extract', 'H1'))


if __name__ == '__main__':
    unittest.main()
