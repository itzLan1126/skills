"""fastcli.py: the quick argument parser must agree with argparse, and every skill must carry the same copy."""
from pathlib import Path
import argparse
import contextlib
import hashlib
import io
import itertools
import os
import re
import subprocess
import sys
import tempfile
import unittest

SKILLS = Path(__file__).resolve().parents[1] / 'skills'
sys.path.insert(0, str(SKILLS / 'git-commit' / 'scripts'))
import fastcli  # noqa: E402
from fastcli import arg  # noqa: E402

ENTRIES = [path for path in sorted(SKILLS.glob('*/scripts/*.py'))
           if path.with_name(f'{path.stem}_impl.py').exists()]


def positive(value):
    if int(value) < 1:
        raise argparse.ArgumentTypeError('must be at least 1')
    return int(value)


class QuickParseTest(unittest.TestCase):
    FLAT = [arg('paths', nargs='+'), arg('--design'), arg('--pair', action='append', default=[]),
            arg('--all', action='store_true'), arg('--runs', type=positive, default=3)]
    SPECS = {
        'subcommands': ({'one': ('help', [arg('--run', required=True), arg('--name', nargs='+')]),
                         'two': (None, [arg('target'), arg('extra', nargs='?')])},
                        ['one', 'two', '--run', '--name', 'x', '-1', '--run=x', '--ru']),
        'flat': (FLAT, ['a', 'b', '--design', '--pair', '--all', '--runs', '2', '0', '--']),
        'group': ([arg('--base', group=('scope', True)), arg('--staged', action='store_true', group=('scope', True)),
                   arg('--kind', choices=['x', 'y'], default='x')],
                  ['--base', '--staged', '--kind', 'x', 'z', '-']),
    }

    def test_agrees_with_argparse_or_defers(self):
        for label, (spec, words) in self.SPECS.items():
            parser, quick = fastcli.build_parser('Doc.', spec), 0
            for argv in itertools.chain.from_iterable(itertools.product(words, repeat=n) for n in range(5)):
                got = fastcli.quick_parse(spec, list(argv))
                if got is None:
                    continue
                quick += 1
                try:
                    with contextlib.redirect_stderr(io.StringIO()):
                        want = vars(parser.parse_args(list(argv)))
                except SystemExit:
                    want = 'an argparse error'
                self.assertEqual(vars(got), want, (label, argv))
            self.assertGreater(quick, 10, label)

    def test_defaults_are_not_shared_between_calls(self):
        self.assertEqual(fastcli.quick_parse(self.FLAT, ['a', '--pair', 'x']).pair, ['x'])
        self.assertEqual(fastcli.quick_parse(self.FLAT, ['a']).pair, [])


class HelperTest(unittest.TestCase):
    def test_run_all_keeps_order_codes_and_large_streams(self):
        blob = os.urandom(300_000)
        results = fastcli.run_all(['sh', '-c', 'cat >/dev/null; exit 3'], [sys.executable, '-c', 'print("two")'],
                                   input=b'x')
        self.assertEqual([(code, out) for code, out, _ in results], [(3, b''), (0, b'two\n')])
        self.assertEqual(fastcli.run_all(['sh', '-c', 'exit 0'], input=blob)[0][0], 0)  # never reads its stdin
        code, out, err = fastcli.run_all(['sh', '-c', 'cat "$0"; printf %0200000d 0 >&2', __file__])[0]
        self.assertEqual((code, out, len(err)), (0, Path(__file__).read_bytes(), 200_000))

    def test_missing_program_raises(self):
        with self.assertRaises(FileNotFoundError):
            fastcli.run_all(['no-such-program-here'])

    def test_new_hash_matches_hashlib(self):
        for name in ('sha1', 'sha256'):
            self.assertEqual(fastcli.new_hash(name, b'abc').hexdigest(), hashlib.new(name, b'abc').hexdigest())


class EntryPointTest(unittest.TestCase):
    def test_copies_are_identical(self):
        copies = sorted(SKILLS.glob('*/scripts/fastcli.py'))
        self.assertGreater(len(copies), 1)
        self.assertEqual(len({path.read_bytes() for path in copies}), 1, f'copy one over the others: {copies}')

    def test_help_runs_from_anywhere_in_isolated_mode_and_through_links(self):
        self.assertEqual(len(ENTRIES), 7)
        with tempfile.TemporaryDirectory() as tmp:
            for path in ENTRIES:
                link = Path(tmp, path.parents[1].name)
                if not link.exists():
                    link.symlink_to(path.parents[1])
                for argv in ([str(path)], ['-I', str(path)], ['-B', str(link / 'scripts' / path.name)]):
                    with self.subTest(argv=argv):
                        result = subprocess.run([sys.executable, *argv, '--help'], cwd=tmp, capture_output=True,
                                                text=True)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn(f'usage: {path.name}', result.stdout)

    def test_bad_arguments_give_tagged_lines(self):
        for path in [*ENTRIES, SKILLS / 'clean-pr' / 'scripts' / 'clean-pr.sh']:
            with self.subTest(script=path.name):
                launcher = 'bash' if path.suffix == '.sh' else sys.executable
                result = subprocess.run([launcher, str(path), '--no-such-option'], capture_output=True, text=True)
                self.assertEqual((result.returncode, result.stdout), (2, ''), result.stderr)
                self.assertRegex(result.stderr, rf'\A\[ERROR\] \S.*\n\[USAGE\] {re.escape(path.name)} .*\n\Z')

    def test_report_keeps_a_status_on_one_line(self):
        for message in ('fatal: one\n\thint: two\r\n', 'fatal: one hint: two'):
            with self.subTest(message=message), contextlib.redirect_stdout(io.StringIO()) as out:
                fastcli.report('NOTE', message)
                self.assertEqual(out.getvalue(), '[NOTE] fatal: one hint: two\n')

    def test_closed_stdout_is_an_error_not_silence(self):
        script = SKILLS / 'evolve-skills' / 'scripts' / 'sessions.py'
        with tempfile.TemporaryDirectory() as tmp, open(os.devnull) as readonly:
            result = subprocess.run([sys.executable, str(script), 'scan'], cwd=tmp, stdout=readonly,
                                    stderr=subprocess.PIPE, text=True, env={**os.environ, 'HOME': tmp})
        self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
