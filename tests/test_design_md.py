"""design_md.py check / inventory against temp fixtures."""
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'skills' / 'design-md' / 'scripts' / 'design_md.py'
TAG = re.compile(r'^\[[A-Z-]+\] ')
LIGHT_DARK = '''colors:
  light:
    text: "#181818"
    background: "#FFFFFF"
  dark:
    text: "#EDEDED"
    background: "#0B0B0B"
'''


def doc(front, body=''):
    return f'---\n{front}---\n{body}'


class DesignMdTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def run_script(self, *args, flags=()):
        return subprocess.run([sys.executable, *flags, str(SCRIPT), *args], cwd=self.dir,
                              capture_output=True, text=True)

    def check(self, text, *args):
        return self.run_script('check', str(self.write('DESIGN.md', text)), *args)

    def inventory(self, *args):
        return self.run_script('inventory', *args)

    def rows(self, result, category=None):
        """inventory rows as {value: (count, [locations])}, optionally from one category only."""
        rows, current = {}, None
        for line in result.stdout.splitlines():
            if header := re.fullmatch(r'(\S+):', line):
                current = header[1]
            elif (match := re.fullmatch(r'  (.+)  (\d+)  (.*)', line)) and category in (None, current):
                rows[self.value_of(match[1])] = (int(match[2]), match[3].split(', '))
        return rows

    @staticmethod
    def value_of(label):
        """Drop the " (other spellings)" suffix: the first " (" outside parentheses."""
        depth = 0
        for index, char in enumerate(label):
            if char == '(' and depth == 0 and label[index - 1:index] == ' ':
                return label[:index - 1]
            depth += {'(': 1, ')': -1}.get(char, 0)
        return label

    def off_scale(self, result):
        return [line for line in result.stdout.splitlines() if line.startswith('[OFF-SCALE]')]

    # ---------- check ----------

    def test_contrast_threshold(self):
        result = self.check(doc('colors:\n  fg: "#767676"\n  bg: "#FFFFFF"\n'), '--pair', 'fg:bg')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[PASS] - fg on bg 4.54:1 (min 4.5)', result.stdout)
        result = self.check(doc('colors:\n  fg: "#777777"\n  bg: "#FFFFFF"\n'), '--pair', 'fg:bg')
        self.assertEqual(result.returncode, 1)
        self.assertIn('[FAIL] - fg on bg 4.48:1 (min 4.5)', result.stdout)

    def test_large_text_threshold(self):
        result = self.check(doc('colors:\n  fg: "#777777"\n  bg: "#FFFFFF"\n'), '--large', 'fg:bg')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('[PASS] - fg on bg 4.48:1 (min 3.0)', result.stdout)

    def test_each_theme_checked(self):
        result = self.check(doc(LIGHT_DARK), '--pair', 'text:background')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertRegex(result.stdout, r'\[PASS\] light text on background [\d.]+:1')
        self.assertRegex(result.stdout, r'\[PASS\] dark text on background [\d.]+:1')

    def test_theme_parity_names_missing_leaf(self):
        result = self.check(doc(LIGHT_DARK.replace('    background: "#FFFFFF"\n',
                                                   '    background: "#FFFFFF"\n    muted: "#606060"\n')),
                            '--pair', 'text:background')
        self.assertEqual(result.returncode, 1)
        self.assertIn('[FAIL] theme-parity dark.muted missing', result.stdout)

    def test_single_theme_group_fails_parity(self):
        result = self.check(doc('colors:\n  light:\n    text: "#000000"\n    background: "#FFFFFF"\n'),
                            '--pair', 'text:background')
        self.assertEqual(result.returncode, 1)
        self.assertIn('[FAIL] theme-parity colors.dark missing', result.stdout)
        self.assertIn('[PASS] light text on background 21.00:1', result.stdout)

    def test_top_level_color_shared_by_themes(self):
        result = self.check(doc(LIGHT_DARK + '  accent: "#0169CC"\n'), '--pair', 'accent:background')
        self.assertIn('[PASS] light accent on background 5.39:1', result.stdout)
        self.assertIn('[FAIL] dark accent on background', result.stdout)

    def test_unknown_pair_token(self):
        result = self.check(doc(LIGHT_DARK), '--pair', 'nope:background')
        self.assertEqual(result.returncode, 2)
        self.assertIn('nope', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_alpha_foreground_composited_background_skipped(self):
        front = 'colors:\n  fg: "rgba(0,0,0,0.5)"\n  bg: "#ffffff"\n  overlay: "rgba(255, 255, 255, 0.5)"\n'
        result = self.check(doc(front), '--pair', 'fg:bg', '--pair', 'fg:overlay')
        self.assertIn('[FAIL] - fg on bg 3.98:1 (min 4.5)', result.stdout)
        self.assertIn('[SKIP] - fg on overlay: background has alpha', result.stdout)

    def test_oklch_and_unsupported_colors(self):
        front = 'colors:\n  ink: "oklch(0% 0 0)"\n  paper: "oklch(100% 0 0)"\n  mix: "color-mix(in srgb, red, blue)"\n'
        result = self.check(doc(front), '--pair', 'ink:paper', '--pair', 'mix:paper')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('[PASS] - ink on paper 21.00:1 (min 4.5)', result.stdout)
        self.assertIn('[SKIP] - mix on paper: mix has unsupported color color-mix(in srgb, red, blue)', result.stdout)

    def test_other_color_syntaxes(self):
        front = ('colors:\n  bg: "#fff"\n  a: "#000f"\n  b: "rgb(0 0 0 / 100%)"\n  c: "hsl(0, 0%, 0%)"\n'
                 '  d: "hsla(120deg 100% 0% / 1)"\n  e: "#00000080"\n')
        result = self.check(doc(front), *[arg for name in 'abcd' for arg in ('--pair', f'{name}:bg')],
                            '--pair', 'e:bg')
        self.assertEqual(result.stdout.count('21.00:1'), 4, result.stdout)
        self.assertIn('[FAIL] - e on bg 4.00:1', result.stdout)

    def test_broken_and_cyclic_references(self):
        front = ('colors:\n  text: "#000000"\n  background: "{colors.paper}"\n  paper: "#FFFFFF"\n'
                 '  primary: "{colors.missing}"\n  a: "{colors.b}"\n  b: "{colors.a}"\n')
        result = self.check(doc(front), '--pair', 'text:background')
        self.assertEqual(result.returncode, 1)
        for path in ('colors.primary', 'colors.a', 'colors.b'):
            self.assertIn(f'[FAIL] broken-ref {path}', result.stdout)
        self.assertIn('[PASS] - text on background 21.00:1', result.stdout)

    def test_duplicate_top_level_key_across_blocks(self):
        text = doc('colors:\n  text: "#000000"\n  background: "#FFFFFF"\n',
                   '\n```yaml\ncolors:\n  text: "#FFFFFF"\n```\n')
        result = self.check(text, '--pair', 'text:background')
        self.assertEqual(result.returncode, 1)
        self.assertIn('[FAIL] duplicate-key colors', result.stdout)

    def test_interleaved_yaml_blocks_without_front_matter(self):
        text = ('# Design\n\nIntro.\n\n```yaml\ncolors:\n  text: "#000000"\n  background: "#FFFFFF"\n```\n\n## More\n\n'
                '```yml\nspacing:\n  gutter: 24px\n```\n\n```css\n.a { color: red; }\n```\n')
        result = self.check(text, '--pair', 'text:background')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[PASS] - text on background 21.00:1', result.stdout)

    def test_requires_a_contrast_target(self):
        result = self.check(doc(LIGHT_DARK))
        self.assertEqual(result.returncode, 2)
        self.assertIn('pass at least one --pair', result.stderr)
        result = self.check(doc(LIGHT_DARK + '  accent: "#0169CC"\ncomponents:\n  button:\n'
                                '    backgroundColor: "{colors.accent}"\n    textColor: "#FFFFFF"\n'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[PASS] component button.textColor on button.backgroundColor 5.39:1 (min 4.5)', result.stdout)
        self.assertEqual(result.stdout.count('[PASS]'), 1)

    def test_leak_scan(self):
        body = ('\nRun `npm run build` first.\nThe button lives in src/Button.tsx.\n'
                'Tokens come from tailwind.config.js.\n'
                'Toggles expose `aria-pressed`; the icon is /favicon.svg; titles use `<h1>`.\n'
                'Built with Node.js, see https://example.com/app.ts for more.\n'
                '\n```bash\n$ pnpm dev\n```\n\n```yaml\nsource: src/Button.tsx\n```\n')
        result = self.check(doc('colors:\n  text: "#000000"\n  bg: "#FFFFFF"\n', body), '--pair', 'text:bg')
        self.assertEqual(result.returncode, 0, result.stdout)
        warnings = [line for line in result.stdout.splitlines() if line.startswith('[WARN]')]
        self.assertEqual(warnings, [
            '[WARN] leak line 7: `npm run build` (command)',
            '[WARN] leak line 8: `src/Button.tsx` (path)',
            '[WARN] leak line 9: `tailwind.config.js` (config)',
            '[WARN] leak line 14: `pnpm dev` (command)',
        ])

    def test_yaml_syntax_error(self):
        result = self.check(doc('colors: [unclosed\n'), '--pair', 'a:b')
        self.assertEqual(result.returncode, 2)
        self.assertIn('invalid YAML', result.stderr)
        self.assertEqual(self.run_script('check', 'missing.md', '--pair', 'a:b').returncode, 2)

    def test_flow_mapping_sample_style(self):
        front = ('colors:\n  light:\n    {\n      background: "#FFFFFF",\n      text: "#181818",\n    }\n'
                 '  dark:\n    {\n      background: "#0B0B0B",\n      text: "#EDEDED",\n    }\n')
        result = self.check(doc(front), '--pair', 'text:background')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[PASS] light text on background 17.76:1', result.stdout)
        self.assertIn('[PASS] dark text on background 16.81:1', result.stdout)

    def test_missing_pyyaml(self):
        path = self.write('DESIGN.md', doc(LIGHT_DARK))
        result = self.run_script('check', str(path), '--pair', 'text:background', flags=('-S',))
        self.assertEqual(result.returncode, 2)
        self.assertIn('requires PyYAML', result.stderr)
        self.assertIn(str(SCRIPT), result.stderr)

    def test_output_format_and_summary(self):
        front = LIGHT_DARK + '  muted: "#999999"\n  overlay: "#FFFFFF80"\n  ref: "{colors.nope}"\n'
        result = self.check(doc(front, '\nRun `npm test`.\n'), '--pair', 'text:background',
                            '--pair', 'muted:background', '--pair', 'text:overlay')
        lines = result.stdout.splitlines()
        self.assertTrue(all(TAG.match(line) for line in lines), lines)
        self.assertTrue(lines[-1].startswith('[SUMMARY] '))
        counts = {tag: sum(line.startswith(f'[{tag}]') for line in lines) for tag in ('PASS', 'FAIL', 'SKIP', 'WARN')}
        self.assertEqual(lines[-1], f'[SUMMARY] {counts["PASS"]} pass, {counts["FAIL"]} fail, '
                                    f'{counts["SKIP"]} skip, {counts["WARN"]} warn')
        self.assertTrue(all(counts.values()), counts)
        self.assertEqual(result.returncode, 1)

    # ---------- inventory ----------

    def test_counts_and_lists_at_most_three_locations(self):
        self.write('a.css', ''.join(f'.c{n} {{ color: #0169CC; }}\n' for n in range(4)))
        result = self.inventory('.')
        self.assertEqual(result.returncode, 0, result.stderr)
        count, locations = self.rows(result)['#0169cc']
        self.assertEqual(count, 4)
        self.assertEqual(locations, ['a.css:1', 'a.css:2', 'a.css:3'])

    def test_ignored_values_and_rem_merge(self):
        self.write('a.css', '/* margin: 99px; color: #123456; */\n.a {\n  margin: 1rem;\n  padding: 16px;\n'
                            '  gap: var(--x);\n  margin-top: 0;\n  padding-left: 50%;\n  width: calc(100% - 2rem);\n}\n')
        rows = self.rows(self.inventory('.'))
        self.assertEqual(rows['16px'], (2, ['a.css:3', 'a.css:4']))
        self.assertNotIn('99px', rows)
        self.assertNotIn('#123456', rows)
        self.assertEqual(set(rows), {'16px'})

    def test_offset_never_off_scale(self):
        self.write('a.css', '.a { top: -1px; }\n')
        self.assertEqual(self.rows(self.inventory('.'))['-1px'][0], 1)
        design = self.write('DESIGN.md', doc('spacing:\n  sm: 8px\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('[OFF-SCALE]', result.stdout)

    def test_categories_compared_separately(self):
        self.write('a.css', '.a { padding: 6px; border-radius: 6px; }\n')
        design = self.write('DESIGN.md', doc('spacing:\n  sm: 8px\n  md: 16px\nrounded:\n  sm: 6px\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(result.returncode, 1)
        self.assertEqual([line for line in result.stdout.splitlines() if line.startswith('[OFF-SCALE]')],
                         ['[OFF-SCALE] spacing 6px (1) a.css:1'])

    def test_tailwind_classes(self):
        self.write('index.html', '<div class="p-4 p-4 text-sm hero">x</div>\n')
        self.write('App.tsx', 'export const A = () => <div className="p-[13px] md:bg-[#1a1a1a]" />;\n')
        rows = self.rows(self.inventory('.'))
        self.assertEqual(rows['p-4'][0], 2)
        self.assertEqual(rows['text-sm'][0], 1)
        self.assertEqual(rows['p-[13px]'], (1, ['App.tsx:1']))
        self.assertEqual(rows['13px'][0], 1)
        self.assertEqual(rows['#1a1a1a'][0], 1)
        self.assertNotIn('hero', rows)

    def test_paths_and_exit_codes(self):
        self.write('src/a.css', '.a { padding: 13px; }\n')
        self.write('src/node_modules/lib/b.css', '.b { padding: 99px; }\n')
        result = self.inventory('src')
        self.assertEqual(result.returncode, 0)
        rows = self.rows(result)
        self.assertIn('13px', rows)
        self.assertNotIn('99px', rows)
        self.assertEqual(self.inventory('nope').returncode, 2)
        self.write('bad.md', doc('colors: [unclosed\n'))
        self.assertEqual(self.inventory('src', '--design', 'bad.md').returncode, 2)

    def test_shorthand_values(self):
        self.write('a.scss', '// padding: 77px;\n.a {\n  margin: 16px 24px;\n'
                             '  transition: color 0.15s cubic-bezier(0.4, 0, 0.2, 1), opacity 200ms;\n}\n')
        self.write('b.sass', '.b\n  padding: 4px 8px\n  margin: 12px\n')
        rows = self.rows(self.inventory('.'))
        self.assertEqual(rows['16px'][0], 1)
        self.assertEqual(rows['24px'][0], 1)
        self.assertEqual([rows[value][0] for value in ('4px', '8px', '12px')], [1, 1, 1])
        self.assertEqual(rows['150ms'][0], 1)
        self.assertEqual(rows['200ms'][0], 1)
        self.assertNotIn('77px', rows)

    def test_arbitrary_values_and_em_against_design(self):
        self.write('App.jsx', 'const A = () => <div className="p-[13px]" style="padding: 1.5em" />;\n')
        design = self.write('DESIGN.md', doc('spacing:\n  sm: 8px\n  md: 1rem\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(result.returncode, 1)
        self.assertIn('[OFF-SCALE] spacing 13px (1) App.jsx:1', result.stdout)
        self.assertNotIn('1.5em', result.stdout)

    # ---------- round 2 regressions ----------

    def test_component_group_reference_is_valid(self):
        front = ('colors:\n  text: "#000000"\n  bg: "#FFFFFF"\n  palette:\n    a: "#123456"\n'
                 '  wrong: "{typography.label}"\n'
                 'typography:\n  label:\n    fontSize: 16px\n'
                 'components:\n  button:\n    backgroundColor: "{colors.text}"\n    textColor: "{colors.bg}"\n'
                 '    typography: "{typography.label}"\n    rounded: "{rounded.none}"\n'
                 '  chip:\n    backgroundColor: "{colors.palette}"\n    textColor: "#000000"\n')
        result = self.check(doc(front))
        fails = [line for line in result.stdout.splitlines() if line.startswith('[FAIL]')]
        self.assertEqual(fails, ['[FAIL] broken-ref colors.wrong', '[FAIL] broken-ref components.button.rounded',
                                 '[FAIL] broken-ref components.chip.backgroundColor'])
        self.assertIn('[PASS] component button.textColor on button.backgroundColor 21.00:1', result.stdout)
        self.assertIn('[SKIP] component chip.textColor on chip.backgroundColor: chip.backgroundColor has a broken '
                      'reference', result.stdout)

    def test_unloadable_yaml_exits_2(self):
        self.write('a.css', '.a { padding: 8px; }\n')
        for front in ('colors:\n  text: "#000000"\nextra: &again {loop: *again}\n', 'extra: !!int x\n',
                      'extra: !!float nope\n', 'extra: !!int ""\n', 'extra: !!float ""\n',
                      'extra: !!timestamp tomorrow\n'):
            design = self.write('DESIGN.md', doc(front))
            for result in (self.run_script('check', str(design), '--pair', 'text:text'),
                           self.inventory('.', '--design', str(design))):
                with self.subTest(front=front, command=result.args[2]):
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertTrue(result.stderr.startswith('[ERROR] '), result.stderr)
                    self.assertNotIn('Traceback', result.stderr)

    def test_hue_units_and_non_finite_numbers(self):
        hues = ('180deg', '180', '0.5turn', '200grad', '3.141592653589793rad')
        front = 'colors:\n  bg: "#FFFFFF"\n' + ''.join(f'  h{i}: "hsl({hue} 100% 50%)"\n' for i, hue in enumerate(hues))
        front += '  big: "oklch(0.5 1e200 15)"\n  nan: "rgb(nan 0 0)"\n  inf: "rgb(1e999 0 0)"\n'
        names = [f'h{i}' for i in range(len(hues))] + ['big', 'nan', 'inf']
        result = self.check(doc(front), *[arg for name in names for arg in ('--pair', f'{name}:bg')])
        self.assertEqual(result.stdout.count('1.25:1 (min 4.5)'), len(hues), result.stdout)
        for name in ('big', 'nan', 'inf'):
            self.assertIn(f'[SKIP] - {name} on bg: {name} has unsupported color', result.stdout)
        self.write('a.css', '.a { color: rgb(nan 0 0); background: oklch(0.5 1e200 15); border-color: hsl(.5turn 100% 50%); }\n')
        design = self.write('DESIGN.md', doc('colors:\n  cyan: "#00ffff"\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.rows(self.inventory('.'), 'color')['#00ffff'][0], 1)

    def test_yaml_fence_info_string_and_bom(self):
        body = '\n```yaml.example\nuv run example.py\n```\n\n```yaml title="x"\nspacing:\n  sm: 8px\n```\n'
        result = self.check('\ufeff' + doc('colors:\n  text: "#000000"\n  bg: "#FFFFFF"\n', body), '--pair', 'text:bg')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[WARN] leak line 8: `uv run example.py` (command)', result.stdout)
        self.assertIn('[PASS] - text on bg 21.00:1', result.stdout)

    def test_multiline_values_stay_tagged(self):
        front = 'colors:\n  bg: "#FFFFFF"\n  mix: |\n    color-mix(in srgb,\n      red, blue)\n'
        result = self.check(doc(front), '--pair', 'mix:bg')
        lines = result.stdout.splitlines()
        self.assertTrue(all(TAG.match(line) for line in lines), lines)
        self.assertIn('[SKIP] - mix on bg: mix has unsupported color color-mix(in srgb, red, blue)', lines)
        self.write('a.css', '.a {\n  padding: calc(\n    1px +\n    2px);\n  margin: 13px;\n}\n')
        result = self.inventory('.')
        self.assertEqual(self.rows(result, 'spacing')['calc( 1px + 2px)'], (1, ['a.css:2']))
        self.assertTrue(all(re.fullmatch(r'\S+:|  \S.*', line) for line in result.stdout.splitlines()), result.stdout)

    def test_comments_in_style_attributes_and_strings_ignored(self):
        self.write('index.html', '<p style="/* padding: 99px; */ padding: 8px">x</p>\n')
        self.write('a.css', '.a::before { content: "#abcdef"; font-family: \'x #123456\'; color: #00ff00; }\n')
        rows = self.rows(self.inventory('.'))
        self.assertEqual(rows['8px'][0], 1)
        self.assertNotIn('99px', rows)
        self.assertEqual(set(self.rows(self.inventory('.'), 'color')), {'#00ff00'})

    def test_function_calls_are_single_tokens(self):
        self.write('a.css', ':root { --page: light-dark(#FFFFFF, #0b0b0b); }\n'
                            '.a {\n  margin: calc(var(--x, min(2rem, 12px)) + 8px);\n  color: var(--ink, #123456);\n'
                            '  background: color-mix(in srgb, color-mix(in srgb, red 50%, blue), rgb(1 2 3));\n'
                            '  padding: min(4px, max(1px, 2px)) 6px;\n}\n')
        result = self.inventory('.')
        self.assertEqual(set(self.rows(result, 'spacing')),
                         {'calc(var(--x, min(2rem, 12px)) + 8px)', 'min(4px, max(1px, 2px))', '6px'})
        self.assertEqual(set(self.rows(result, 'color')),
                         {'#ffffff', '#0b0b0b', 'color-mix(in srgb, color-mix(in srgb, red 50%, blue), rgb(1 2 3))'})
        design = self.write('DESIGN.md', doc('spacing:\n  sm: 6px\ncolors:\n  a: "#ffffff"\n  b: "#0b0b0b"\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_color_function_names_case_insensitive(self):
        self.write('a.css', '.a { color: RGB(255 0 0); background: Hsl(0DEG 100% 50%); }\n')
        self.assertEqual(self.rows(self.inventory('.'), 'color')['#ff0000'][0], 2)

    def test_tailwind_modifiers_and_categories(self):
        classes = ('text-lg/7 bg-red-500! !p-4 hover:bg-[#ff0000]/50 text-[color-mix(in_srgb,red,blue)] '
                   'grid-cols-[2fr_1fr] ring-red-500 text-[15px] text-[var(--x)] border-[2px] md:-mt-2')
        self.write('index.html', f'<div class="{classes}"></div>\n')
        result = self.inventory('.')
        self.assertEqual(set(self.rows(result, 'tailwind')),
                         {'text-lg/7', 'bg-red-500!', '!p-4', 'hover:bg-[#ff0000]/50',
                          'text-[color-mix(in_srgb,red,blue)]', 'text-[15px]', 'md:-mt-2'})
        self.assertEqual(set(self.rows(result, 'color')), {'#ff0000/50', 'color-mix(in srgb,red,blue)'})
        self.assertEqual(set(self.rows(result, 'font-size')), {'15px'})

    def test_negative_durations_and_motion_scale(self):
        self.write('a.css', '.a { animation-delay: -200ms; transition-duration: 200ms; transition: color .16s; }\n')
        self.assertEqual(set(self.rows(self.inventory('.'), 'duration')), {'-200ms', '200ms', '160ms'})
        design = self.write('DESIGN.md', doc('motion:\n  enter:\n    duration: 150ms\n    delay: 200ms\n'
                                             '  feedback: 160ms\n  easing: ease\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.off_scale(result), ['[OFF-SCALE] duration -200ms (1) a.css:1',
                                                  '[OFF-SCALE] duration 200ms (1) a.css:1'])

    def test_empty_scale_reports_every_value(self):
        self.write('a.css', '.a { margin: 16px; border-radius: 13px; padding: 1.5em; font-size: 1rem; '
                            'transition: color 1s; }\n')
        design = self.write('DESIGN.md', doc('colors:\n  text: "#000000"\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.off_scale(result), ['[OFF-SCALE] spacing 16px (1) a.css:1',
                                                  '[OFF-SCALE] font-size 16px (1) a.css:1',
                                                  '[OFF-SCALE] radius 13px (1) a.css:1',
                                                  '[OFF-SCALE] duration 1000ms (1) a.css:1'])
        design = self.write('DESIGN.md', doc('spacing:\n  md: 16px\n  em: 1em\n'))
        self.assertIn('[OFF-SCALE] spacing 1.5em (1) a.css:1', self.inventory('.', '--design', str(design)).stdout)

    def test_bare_js_path_only_in_inline_code(self):
        body = '\nRun `build.js` first. Built with Node.js and Next.js.\n'
        result = self.check(doc('colors:\n  text: "#000000"\n', body), '--pair', 'text:text')
        warnings = [line for line in result.stdout.splitlines() if line.startswith('[WARN]')]
        self.assertEqual(warnings, ['[WARN] leak line 6: `build.js` (path)'])

    def test_inventory_design_structural_errors(self):
        self.write('a.css', '.a { padding: 8px; }\n')
        cases = [(doc('spacing:\n  sm: 8px\n', '\n```yaml\nspacing:\n  md: 16px\n```\n'),
                  ['[FAIL] duplicate-key spacing (line 7)']),
                 (doc('spacing:\n  sm: 8px\n  sm: 9px\n'), ['[FAIL] duplicate-key spacing.sm (line 4)']),
                 (doc('spacing:\n  sm: 8px\n  md: "{spacing.nope}"\n'), ['[FAIL] broken-ref spacing.md'])]
        for text, expected in cases:
            with self.subTest(expected=expected):
                result = self.inventory('.', '--design', str(self.write('DESIGN.md', text)))
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout.splitlines(), expected)
        design = self.write('DESIGN.md', doc('spacing:\n  sm: 8px\ncomponents:\n  b:\n    rounded: "{rounded.x}"\n'))
        self.assertEqual(self.inventory('.', '--design', str(design)).returncode, 0)

    # ---------- round 3 regressions ----------

    def test_component_group_reference_targets(self):
        front = ('colors:\n  text: "#000000"\n  bg: "#FFFFFF"\n'
                 'typography:\n  label:\n    fontSize: 16px\n  nested:\n    inner:\n      fontSize: 12px\n'
                 'rounded:\n  controls:\n    pill: 16px\n'
                 'motion:\n  enter:\n    duration: 150ms\n    easing: ease\n'
                 'components:\n  button:\n    backgroundColor: "{colors.text}"\n    textColor: "{colors.bg}"\n'
                 '    typography: "{typography.label}"\n    motion: "{motion.enter}"\n'
                 '    rounded: "{rounded.controls}"\n    defaults: "{components.button}"\n'
                 '    heading: "{typography.nested}"\n')
        result = self.check(doc(front))
        fails = [line for line in result.stdout.splitlines() if line.startswith('[FAIL]')]
        self.assertEqual(fails, ['[FAIL] broken-ref components.button.rounded',
                                 '[FAIL] broken-ref components.button.defaults',
                                 '[FAIL] broken-ref components.button.heading'])

    def test_strings_do_not_create_declarations(self):
        self.write('a.css', '.x::before { content: "a; padding: 99px;"; }\n'
                            '.y::after { content: "Warning: color: #abcdef;"; padding: 8px; }\n'
                            ".z { font-family: 'it; margin: 77px'; }\n")
        result = self.inventory('.')
        self.assertEqual(set(self.rows(result, 'spacing')), {'8px'})
        self.assertEqual(self.rows(result, 'color'), {})

    def test_block_comment_closed_by_line_comment_text(self):
        self.write('a.scss', '/*\npadding: 99px;\n// End of example */\n.a { padding: 8px; }\n')
        self.assertEqual(set(self.rows(self.inventory('.'), 'spacing')), {'8px'})

    def test_motion_scale_by_field_position(self):
        self.write('a.css', '.a { transition-duration: 150ms; }\n')
        design = self.write('DESIGN.md', doc('motion:\n  delay:\n    duration: 150ms\n'
                                             '  duration:\n    timingFunction: "{motion.nope}"\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), ['[SUMMARY] 0 off-scale'])

    def test_leak_scan_code_span_padding_and_fenced_js(self):
        body = '\nRun `` npm test `` now.\n\n```\nbuild.js\n```\n'
        result = self.check(doc('colors:\n  text: "#000000"\n', body), '--pair', 'text:text')
        warnings = [line for line in result.stdout.splitlines() if line.startswith('[WARN]')]
        self.assertEqual(warnings, ['[WARN] leak line 6: `npm test` (command)',
                                    '[WARN] leak line 9: `build.js` (path)'])

    def test_paths_keep_consecutive_spaces(self):
        self.write('A  B.css', '.a { padding: 8px; }\n')
        self.assertEqual(self.rows(self.inventory('.'), 'spacing')['8px'], (1, ['A  B.css:1']))
        design = self.write('DESIGN.md', doc('spacing:\n  sm: 4px\n'))
        self.assertEqual(self.off_scale(self.inventory('.', '--design', str(design))),
                         ['[OFF-SCALE] spacing 8px (1) A  B.css:1'])

    # ---------- round 4 regressions (PR #2 review) ----------

    def test_named_colors(self):
        result = self.check(doc('colors:\n  text: Red\n  background: white\n'), '--pair', 'text:background')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('[FAIL] - text on background 4.00:1 (min 4.5)', result.stdout)
        self.write('a.css', '.a { color: white; background: black; border-color: RebeccaPurple; font-family: Red Hat;'
                            ' --brand: navy; outline: 1px solid tan; grid-area: red; caret-color: transparent;'
                            ' fill: currentColor; background-color: inherit; border-top: 1px solid linen; }\n')
        rows = self.rows(self.inventory('.'), 'color')
        self.assertEqual(set(rows), {'#ffffff', '#000000', '#663399', '#000080', '#d2b48c', '#faf0e6'})
        design = self.write('DESIGN.md', doc('colors:\n  a: "#ffffff"\n  b: black\n  c: rebeccapurple\n'
                                             '  d: "#000080"\n  e: tan\n'))
        self.assertEqual(self.off_scale(self.inventory('.', '--design', str(design))),
                         ['[OFF-SCALE] color #faf0e6 (1) a.css:1'])

    def test_duplicate_keys_inside_one_yaml_document(self):
        front = ('colors:\n  text: "#FFFFFF"\n  background: "#FFFFFF"\n'
                 'colors:\n  text: "#000000"\n  background: "#FFFFFF"\n')
        result = self.check(doc(front), '--pair', 'text:background')
        self.assertEqual(result.returncode, 1)
        self.assertIn('[FAIL] duplicate-key colors (line 5)', result.stdout)
        self.assertIn('[FAIL] - text on background 1.00:1', result.stdout)  # first occurrence kept
        front = ('colors:\n  text: "#000000"\n  text: "#FFFFFF"\n  background: "#FFFFFF"\n'
                 'base: &base {a: 1}\nother:\n  <<: *base\n  a: 2\n')
        result = self.check(doc(front, '\n```yaml\ncolors:\n  x: "#000000"\n```\n'), '--pair', 'text:background')
        fails = [line for line in result.stdout.splitlines() if line.startswith('[FAIL]')]
        self.assertEqual(fails, ['[FAIL] duplicate-key colors.text (line 4)', '[FAIL] duplicate-key colors (line 13)'])
        self.assertIn('[PASS] - text on background 21.00:1', result.stdout)

    def test_root_merge_source_is_not_a_duplicate(self):
        front = ('<<: {colors: {text: black, background: white}}\n'
                 'colors: {text: white, background: white}\n')
        result = self.check(doc(front), '--pair', 'text:background')
        self.assertNotIn('duplicate-key', result.stdout)
        self.assertIn('[FAIL] - text on background 1.00:1', result.stdout)  # the explicit override wins
        self.assertEqual(result.returncode, 1)

    def test_embedded_style_language(self):
        self.write('App.vue', '<template><div /></template>\n<style lang="scss">\n// padding: 99px;\n'
                              '.a { padding: 8px; }\n</style>\n<style lang=\'sass\'>\n.b\n  color: red\n'
                              '  padding: 12px\n</style>\n<style>\n.c { margin: 4px; }\n</style>\n')
        rows = self.rows(self.inventory('.'), 'spacing')
        self.assertEqual(set(rows), {'8px', '12px', '4px'})
        self.assertEqual(rows['12px'], (1, ['App.vue:9']))

    def test_font_shorthand(self):
        self.write('a.css', '.body { font: 400 17px/1.5 system-ui; }\n.m { font: menu; }\n.s { font: small serif; }\n'
                            '.i { font: italic bold 1rem/24px "Geist", sans-serif; }\n.v { font: var(--font); }\n')
        rows = self.rows(self.inventory('.'), 'font-size')
        self.assertEqual(rows, {'17px': (1, ['a.css:1']), '16px': (1, ['a.css:4'])})
        design = self.write('DESIGN.md', doc('typography:\n  body:\n    fontSize: 16px\n'))
        result = self.inventory('.', '--design', str(design))
        self.assertEqual(self.off_scale(result), ['[OFF-SCALE] font-size 17px (1) a.css:1'])
        self.assertEqual(result.returncode, 1)

    # ---------- round 5 regressions (PR #2 review of c851085) ----------

    def test_tailwind_arbitrary_color_with_opacity_is_not_judged(self):
        self.write('index.html', '<div class="bg-[#ff0000]/50 text-[rgb(0_0_0)]/[.3] bg-[#00ff00]"></div>\n')
        result = self.inventory('.')
        self.assertEqual(set(self.rows(result, 'tailwind')),
                         {'bg-[#ff0000]/50', 'text-[rgb(0_0_0)]/[.3]', 'bg-[#00ff00]'})
        self.assertEqual(set(self.rows(result, 'color')), {'#ff0000/50', 'rgb(0 0 0)/[.3]', '#00ff00'})
        for token in ('"rgb(255 0 0 / 0.5)"', '"#ff0000"'):
            with self.subTest(token=token):
                design = self.write('DESIGN.md', doc(f'colors:\n  red: {token}\n  green: "#00ff00"\n'))
                result = self.inventory('.', '--design', str(design))
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.off_scale(result), [])

    def test_strings_comments_and_urls_scanned_together(self):
        self.write('a.scss', '.a::before { content: "hello // world"; padding: 13px; }\n'
                             '.b { background: url("https://x/a.png"); padding: 14px; }'
                             ' .c { background: url(//cdn/a.png); padding: 15px; }\n'
                             ".d::after { content: 'it\\'s // not'; margin: 16px; } // margin: 99px;\n")
        self.write('b.css', '.e::before { content: "/*"; padding: 17px; /* real */ margin: 8px; }\n'
                            '.f::before { content: "a\\"; padding: 98px"; margin: 5px; }\n'
                            '.g { background: url(data:image/png;base64,AAA); padding: 6px; }\n')
        self.assertEqual(set(self.rows(self.inventory('.'), 'spacing')),
                         {'13px', '14px', '15px', '16px', '17px', '8px', '5px', '6px'})



class QuickYamlTest(unittest.TestCase):
    """quick_yaml() skips PyYAML for simple blocks; whatever it accepts must mean the same to PyYAML."""
    KEYS = ('a', 'b-c', 'on', 'No', '1x', '"q"', '- a', 'é', 'a b', '')
    VALUES = ('', ' x', ' 12px', ' 1', ' 1.5', ' 0x1F', ' 010', ' 1:30', ' 1e3', ' .5', ' -1', ' ~', ' null', ' yes',
              ' 2026-01-01', ' "#fff"', " '#fff'", ' "a\\n"', " 'it''s'", ' "x" # c', ' x # c', ' x#c', ' #fff', ' [1]',
              ' {a: 1}', ' &a x', ' *a', ' !!int 3', ' |', ' >', ' a: b', ' "a" b', ' x\ty', ' @x', ' %x', 'x', ' "{a.b}"',
              ' 1_000', ' +1', ' .inf', ' .NaN', ' =', ' <<', ' - x', ' -', ' ?', ' "unclosed')

    def test_agrees_with_pyyaml_or_defers(self):
        sys.path.insert(0, str(SCRIPT.parent))
        self.addCleanup(sys.path.remove, str(SCRIPT.parent))
        import design_md_impl
        rng, accepted = random.Random(7), 0
        for _ in range(20_000):
            lines = []
            for _ in range(rng.randint(1, 4)):
                odd = rng.random()  # mostly well-formed lines, so that enough documents take the quick path
                key = rng.choice(self.KEYS if odd < .15 else ('a', 'b', 'c-d', 'e_f'))
                value = rng.choice(self.VALUES if odd < .6 else ('', ' 12px', ' "#fff"', ' word'))
                indent = rng.choice((0, 0, 1, 2, 4) if odd < .2 or lines and lines[-1].endswith(':') else (0, 0, 0, 2))
                lines.append(' ' * indent + key + ('' if odd > .98 else ':') + value)
            source = '\n'.join(lines)
            quick_top = {'seen'}
            quick = design_md_impl.quick_yaml(source, quick_top)
            if quick is None:
                continue
            accepted += 1
            slow_top, duplicates = {'seen'}, []
            slow = design_md_impl.slow_yaml(source, 1, slow_top, duplicates)
            self.assertEqual((repr(quick), quick_top, []), (repr(slow or {}), slow_top, duplicates), source)
        self.assertGreater(accepted, 1000)


if __name__ == '__main__':
    unittest.main()
