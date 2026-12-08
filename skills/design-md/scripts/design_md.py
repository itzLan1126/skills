#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6,<7"]
# ///
# Usage: design_md.py check DESIGN.md [--pair FG:BG]... [--large FG:BG]... [--non-text FG:BG]...
#        design_md.py inventory PATH... [--design DESIGN.md]
# Exit codes: 0 ok; 1 FAIL lines (check) or off-scale values (inventory);
#             2 bad arguments, unreadable file, YAML error, unknown token, or missing PyYAML.
"""Deterministic DESIGN.md checks (contrast, theme parity, references, leaks) and a style-value inventory."""
import argparse
import bisect
import colorsys
import math
import os
from pathlib import Path
import re
import sys

try:
    import yaml
except ImportError:
    print(f"requires PyYAML: run with 'uv run --script {Path(__file__).resolve()}'", file=sys.stderr)
    sys.exit(2)

MAX_REF_DEPTH = 10
BROKEN = object()  # value of a token whose {reference} is broken or cyclic
GROUP = object()  # value of a component property that references a composite token such as {typography.label}
REF = re.compile(r'\{([^{}\s]+)\}')
FENCE = re.compile(r' {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)')  # group 2: first word of the info string


def fail(message):
    print(f'error: {one_line(message)}', file=sys.stderr)
    sys.exit(2)


def one_line(value):
    """Fold line breaks and tabs (with the spaces around them) into one space; ordinary spaces stay, so
    file names such as `A  B.css` remain exact while every output line keeps its [TAG] prefix."""
    return re.sub(r' *[\r\n\t\f\v][\s]*', ' ', str(value)).strip()


# ---------- DESIGN.md parsing ----------

def split_document(text):
    """Return (yaml sources, prose lines).

    Sources are (text, line number of its first line); prose lines are (line number, text, inside a code block).
    """
    lines = text.splitlines()
    sources, prose, start = [], [], 0
    if lines and lines[0].rstrip() == '---':
        end = next((i for i in range(1, len(lines)) if lines[i].rstrip() in ('---', '...')), None)
        if end is None:
            fail('front matter is not closed with ---')
        sources.append(('\n'.join(lines[1:end]), 2))
        start = end + 1
    fence, block, first = None, [], 0
    for number, line in enumerate(lines[start:], start + 1):
        if fence:
            marker, is_yaml = fence
            if re.fullmatch(rf' {{0,3}}{re.escape(marker[0])}{{{len(marker)},}}\s*', line):
                if is_yaml:
                    sources.append(('\n'.join(block), first))
                fence = None
            elif is_yaml:
                block.append(line)
            else:
                prose.append((number, line, True))
        elif match := FENCE.match(line):
            fence, block, first = (match[1], match[2] in ('yaml', 'yml')), [], number + 1  # exact, like upstream
        else:
            prose.append((number, line, False))
    if fence and fence[1]:
        sources.append(('\n'.join(block), first))
    return sources, prose


class DuplicateKeyLoader(yaml.SafeLoader):
    """SafeLoader that drops repeated mapping keys (the first one wins) and records them as (path, line).

    `seen_top` is shared across the blocks of one DESIGN.md, so a top-level key repeated in another block is a
    duplicate too. Merge keys (<<: *base) are not duplicates.
    """

    def __init__(self, source, first_line, seen_top, duplicates):
        super().__init__(source)
        self.first_line, self.seen_top, self.duplicates = first_line, seen_top, duplicates

    def construct_document(self, node):
        self.drop_duplicates(node, '', set(), top=True)
        return super().construct_document(node)

    def drop_duplicates(self, node, prefix, visited, top=False):
        if id(node) in visited:  # aliases share nodes; an alias cycle is reported later by flatten()
            return
        visited.add(id(node))
        children = node.value if isinstance(node, yaml.SequenceNode) else []
        if isinstance(node, yaml.MappingNode):
            keys, kept = (self.seen_top if top else set()), []
            for key_node, value_node in node.value:
                path = prefix
                if isinstance(key_node, yaml.ScalarNode) and key_node.tag != 'tag:yaml.org,2002:merge':
                    path = f'{prefix}.{key_node.value}' if prefix else key_node.value
                    if key_node.value in keys:
                        self.duplicates.append((path, self.first_line + key_node.start_mark.line))
                        continue
                    keys.add(key_node.value)
                kept.append((key_node, value_node))
                # A merge source (<<) is not the document root even at the top, so its keys never enter seen_top
                self.drop_duplicates(value_node, path, visited)
            node.value = kept
        for child in children:
            self.drop_duplicates(child, prefix, visited)


def load_design(path):
    """Merge front matter and every yaml block; report repeated keys as (path, line), keeping the first."""
    try:
        text = Path(path).read_text(encoding='utf-8-sig')  # tolerate a UTF-8 BOM
    except (OSError, UnicodeDecodeError) as error:
        fail(f'cannot read {path}: {error}')
    sources, prose = split_document(text)
    merged, duplicates, seen_top = {}, [], set()
    for source, first_line in sources:
        loader = DuplicateKeyLoader(source, first_line, seen_top, duplicates)
        try:
            data = loader.get_single_data()
        except Exception as error:  # PyYAML constructors raise anything: `!!int ""` IndexError,
            # `!!timestamp tomorrow` AttributeError, `!!int x` ValueError, deep nesting RecursionError
            fail(f'invalid YAML in {path}: {error}')
        finally:
            loader.dispose()
        if data is None:
            continue
        if not isinstance(data, dict):
            fail(f'YAML in {path} must be a mapping')
        merged.update(data)  # repeated top-level keys were already dropped by the loader
    return merged, duplicates, prose


def flatten(node, prefix='', ancestors=()):
    if isinstance(node, dict):
        if id(node) in ancestors:
            fail(f'YAML alias makes {prefix} contain itself')
        for key, value in node.items():
            yield from flatten(value, f'{prefix}.{key}' if prefix else str(key), (*ancestors, id(node)))
    elif prefix:
        yield prefix, node


def resolve(flat):
    """Follow whole-value {a.b.c} references; broken or cyclic ones resolve to BROKEN.

    A component property may reference a composite token: a typography or motion entry whose values are all
    scalars, e.g. typography: "{typography.label}". That resolves to GROUP. Any other group (rounded.controls,
    components.button) is broken, and component color properties must still reach a single value.
    """
    groups = {path[:i] for path in flat for i, char in enumerate(path) if char == '.'}
    nested = {group.rpartition('.')[0] for group in groups}  # groups that contain another group
    composites = {group for group in groups - nested if group.startswith(('typography.', 'motion.'))}
    resolved = {}
    for path, value in flat.items():
        depth = 0
        while isinstance(value, str) and (match := REF.fullmatch(value.strip())):
            if depth < MAX_REF_DEPTH and match[1] in flat:
                value, depth = flat[match[1]], depth + 1
                continue
            composite = match[1] in composites and path.startswith('components.') and not path.endswith('Color')
            value = GROUP if depth < MAX_REF_DEPTH and composite else BROKEN
            break
        resolved[path] = value
    return resolved


# ---------- colors ----------

# CSS Color 4 named colors (https://www.w3.org/TR/css-color-4/#named-colors), name:hex
NAMED_COLORS = dict(item.split(':') for item in '''
aliceblue:f0f8ff antiquewhite:faebd7 aqua:00ffff aquamarine:7fffd4 azure:f0ffff beige:f5f5dc
bisque:ffe4c4 black:000000 blanchedalmond:ffebcd blue:0000ff blueviolet:8a2be2 brown:a52a2a
burlywood:deb887 cadetblue:5f9ea0 chartreuse:7fff00 chocolate:d2691e coral:ff7f50 cornflowerblue:6495ed
cornsilk:fff8dc crimson:dc143c cyan:00ffff darkblue:00008b darkcyan:008b8b darkgoldenrod:b8860b
darkgray:a9a9a9 darkgreen:006400 darkgrey:a9a9a9 darkkhaki:bdb76b darkmagenta:8b008b
darkolivegreen:556b2f darkorange:ff8c00 darkorchid:9932cc darkred:8b0000 darksalmon:e9967a
darkseagreen:8fbc8f darkslateblue:483d8b darkslategray:2f4f4f darkslategrey:2f4f4f darkturquoise:00ced1
darkviolet:9400d3 deeppink:ff1493 deepskyblue:00bfff dimgray:696969 dimgrey:696969 dodgerblue:1e90ff
firebrick:b22222 floralwhite:fffaf0 forestgreen:228b22 fuchsia:ff00ff gainsboro:dcdcdc ghostwhite:f8f8ff
gold:ffd700 goldenrod:daa520 gray:808080 green:008000 greenyellow:adff2f grey:808080 honeydew:f0fff0
hotpink:ff69b4 indianred:cd5c5c indigo:4b0082 ivory:fffff0 khaki:f0e68c lavender:e6e6fa
lavenderblush:fff0f5 lawngreen:7cfc00 lemonchiffon:fffacd lightblue:add8e6 lightcoral:f08080
lightcyan:e0ffff lightgoldenrodyellow:fafad2 lightgray:d3d3d3 lightgreen:90ee90 lightgrey:d3d3d3
lightpink:ffb6c1 lightsalmon:ffa07a lightseagreen:20b2aa lightskyblue:87cefa lightslategray:778899
lightslategrey:778899 lightsteelblue:b0c4de lightyellow:ffffe0 lime:00ff00 limegreen:32cd32 linen:faf0e6
magenta:ff00ff maroon:800000 mediumaquamarine:66cdaa mediumblue:0000cd mediumorchid:ba55d3
mediumpurple:9370db mediumseagreen:3cb371 mediumslateblue:7b68ee mediumspringgreen:00fa9a
mediumturquoise:48d1cc mediumvioletred:c71585 midnightblue:191970 mintcream:f5fffa mistyrose:ffe4e1
moccasin:ffe4b5 navajowhite:ffdead navy:000080 oldlace:fdf5e6 olive:808000 olivedrab:6b8e23
orange:ffa500 orangered:ff4500 orchid:da70d6 palegoldenrod:eee8aa palegreen:98fb98 paleturquoise:afeeee
palevioletred:db7093 papayawhip:ffefd5 peachpuff:ffdab9 peru:cd853f pink:ffc0cb plum:dda0dd
powderblue:b0e0e6 purple:800080 rebeccapurple:663399 red:ff0000 rosybrown:bc8f8f royalblue:4169e1
saddlebrown:8b4513 salmon:fa8072 sandybrown:f4a460 seagreen:2e8b57 seashell:fff5ee sienna:a0522d
silver:c0c0c0 skyblue:87ceeb slateblue:6a5acd slategray:708090 slategrey:708090 snow:fffafa
springgreen:00ff7f steelblue:4682b4 tan:d2b48c teal:008080 thistle:d8bfd8 tomato:ff6347 turquoise:40e0d0
violet:ee82ee wheat:f5deb3 white:ffffff whitesmoke:f5f5f5 yellow:ffff00 yellowgreen:9acd32
'''.split())


def parse_color(value):
    """Return (r, g, b, a) floats in 0..1 (sRGB), or None for unsupported values."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    text = '#' + NAMED_COLORS[text] if text in NAMED_COLORS else text
    if match := re.fullmatch(r'#([0-9a-f]{3,8})', text):
        digits = match[1]
        if len(digits) in (3, 4):
            digits = ''.join(c * 2 for c in digits)
        if len(digits) not in (6, 8):
            return None
        channels = [int(digits[i:i + 2], 16) / 255 for i in range(0, len(digits), 2)]
        return tuple(channels) if len(channels) == 4 else (*channels, 1.0)
    match = re.fullmatch(r'(rgba?|hsla?|oklch)\(([^()]*)\)', text)
    if not match:
        return None
    args = [arg for arg in re.split(r'[\s,/]+', match[2].strip()) if arg]
    if len(args) not in (3, 4):
        return None
    try:
        alpha = css_number(args[3], 1, 1) if len(args) == 4 else 1.0
        if match[1].startswith('rgb'):
            r, g, b = (css_number(arg, 1, 1 / 255) for arg in args[:3])
        elif match[1].startswith('hsl'):
            sat, light = css_number(args[1], 1, 0.01), css_number(args[2], 1, 0.01)
            r, g, b = colorsys.hls_to_rgb(css_hue(args[0]) / 360 % 1, min(max(light, 0), 1), min(max(sat, 0), 1))
        else:
            r, g, b = oklch_to_srgb(css_number(args[0], 1, 1), css_number(args[1], 0.4, 1), css_hue(args[2]))
    except (ValueError, OverflowError):
        return None
    if not all(math.isfinite(c) for c in (r, g, b)):
        return None
    return tuple(min(max(c, 0.0), 1.0) for c in (r, g, b, alpha))


NUMBER = re.compile(r'([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(%|deg|rad|grad|turn)?')
DEGREES = {None: 1, 'deg': 1, 'rad': 180 / math.pi, 'grad': 0.9, 'turn': 360}  # CSS Color 4 <hue>


def css_number(arg, percent, bare):
    """`none` -> 0; N% -> N / 100 * percent; bare N -> N * bare. Malformed or non-finite -> ValueError."""
    match = NUMBER.fullmatch(arg)
    if arg == 'none':
        return 0.0
    if not match or match[2] not in (None, '%') or not math.isfinite(value := float(match[1])):
        raise ValueError(arg)
    return value / 100 * percent if match[2] else value * bare


def css_hue(arg):
    """Hue in degrees from a bare number or deg/rad/grad/turn."""
    match = NUMBER.fullmatch(arg)
    if arg == 'none':
        return 0.0
    if not match or match[2] == '%' or not math.isfinite(value := float(match[1]) * DEGREES[match[2]]):
        raise ValueError(arg)
    return value


def oklch_to_srgb(lightness, chroma, hue):
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    l_ = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    linear = (4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
              -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
              -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_)
    # ponytail: clip to gamut per channel; CSS gamut mapping (chroma reduction) only if out-of-gamut colors matter
    return [12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in (min(max(c, 0), 1) for c in linear)]


def to_hex(color):
    r, g, b, a = (round(c * 255) for c in color)
    return f'#{r:02x}{g:02x}{b:02x}' + (f'{a:02x}' if a < 255 else '')


def luminance(rgb):
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_line(theme, fg, bg, fg_value, bg_value, minimum):
    label = f'{theme} {fg} on {bg}'
    colors = []
    for name, value in ((fg, fg_value), (bg, bg_value)):
        if value is None:
            return f'[SKIP] {label}: {name} is not defined in {theme}'
        if value is BROKEN:
            return f'[SKIP] {label}: {name} has a broken reference'
        color = parse_color(value)
        if color is None:
            return f'[SKIP] {label}: {name} has unsupported color {value}'
        colors.append(color)
    (*fg_rgb, alpha), bg_color = colors
    if bg_color[3] < 1:
        return f'[SKIP] {label}: background has alpha'
    fg_rgb = [alpha * f + (1 - alpha) * b for f, b in zip(fg_rgb, bg_color)]  # source-over, no 8-bit rounding
    lighter, darker = sorted((luminance(fg_rgb), luminance(bg_color[:3])), reverse=True)
    ratio = (lighter + 0.05) / (darker + 0.05)
    return f'[{"PASS" if ratio >= minimum else "FAIL"}] {label} {ratio:.2f}:1 (min {minimum})'


# ---------- check ----------

COMMAND = re.compile(r'(?:npm|pnpm|yarn|bun|npx|uv|pip|python3?|pytest|playwright|vitest|jest|git|make) ')
CODE_PATH = re.compile(r'(?<![\w./-])/?(?:[\w.@~-]+/)*[\w@-][\w.@-]*'
                       r'\.(ts|tsx|js|jsx|mjs|cjs|py|rb|go|rs|swift|vue|svelte|astro|css|scss)(?![\w-])')
CONFIG = re.compile(r'(?<![\w.-])(?:(?:tailwind|vite|next|postcss)\.config|package\.json|tsconfig)(?:\.\w+)*(?![\w-])')


def leak_lines(prose):
    for number, line, in_code in prose:
        found = []  # (start, end, text, kind)
        spans = [] if in_code else list(re.finditer(r'(`+)(?!`)(.+?)(?<!`)\1(?!`)', line))  # inline code
        if in_code:
            command = line.strip().removeprefix('$ ')
            if COMMAND.match(command):
                found.append((0, len(line), command, 'command'))
        else:
            found += [(m.start(), m.end(), m[2].strip(), 'command') for m in spans if COMMAND.match(m[2].strip())]
        text = re.sub(r'https?://\S+', lambda m: ' ' * len(m[0]), line)
        for kind, pattern in (('config', CONFIG), ('path', CODE_PATH)):
            for m in pattern.finditer(text):
                # ponytail: a bare "X.js" in prose is usually a library name (Node.js); count it only in code
                in_code_span = in_code or any(span.start() < m.start() and m.end() < span.end() for span in spans)
                if kind == 'path' and m[1] == 'js' and '/' not in m[0] and not in_code_span:
                    continue
                if not any(m.start() < end and start < m.end() for start, end, *_ in found):
                    found.append((m.start(), m.end(), m[0], kind))
        for _, _, match, kind in sorted(found):
            yield f'[WARN] leak line {number}: `{match}` ({kind})'


def check(args):
    data, duplicates, prose = load_design(args.design)
    resolved = resolve(dict(flatten(data)))
    colors = data.get('colors') if isinstance(data.get('colors'), dict) else {}
    present = [theme for theme in ('light', 'dark') if isinstance(colors.get(theme), dict)]
    themes = present or ['-']

    def lookup(theme, name):
        paths = ([f'colors.{theme}.{name}'] if theme != '-' else []) + [f'colors.{name}']
        return next((path for path in paths if path in resolved), None)

    pairs = [(*pair, minimum) for option, minimum in (('pair', 4.5), ('large', 3.0), ('non_text', 3.0))
             for pair in getattr(args, option)]
    components = data.get('components') if isinstance(data.get('components'), dict) else {}
    component_pairs = [name for name, props in components.items()
                       if isinstance(props, dict) and 'backgroundColor' in props and 'textColor' in props]
    if not pairs and not component_pairs:
        fail('pass at least one --pair (no component has both backgroundColor and textColor)')
    unknown = sorted({name for fg, bg, _ in pairs for name in (fg, bg)
                      if not any(lookup(theme, name) for theme in themes)})
    if unknown:
        fail(f'unknown color token: {", ".join(unknown)} (use the path under colors without the theme)')

    lines = [f'[FAIL] duplicate-key {key} (line {line})' for key, line in duplicates]
    lines += [f'[FAIL] broken-ref {path}' for path, value in resolved.items() if value is BROKEN]
    if len(present) == 1:
        lines.append(f'[FAIL] theme-parity colors.{"dark" if present == ["light"] else "light"} missing')
    elif present:
        light, dark = ([path for path, _ in flatten(colors[theme])] for theme in present)
        lines += [f'[FAIL] theme-parity dark.{path} missing' for path in light if path not in dark]
        lines += [f'[FAIL] theme-parity light.{path} missing' for path in dark if path not in light]
    for fg, bg, minimum in pairs:
        for theme in themes:
            fg_path, bg_path = lookup(theme, fg), lookup(theme, bg)
            lines.append(contrast_line(theme, fg, bg, resolved.get(fg_path), resolved.get(bg_path), minimum))
    for name in component_pairs:
        props = components[name]
        fg_value, bg_value = (resolved.get(f'components.{name}.{key}', props[key])
                              for key in ('textColor', 'backgroundColor'))
        lines.append(contrast_line('component', f'{name}.textColor', f'{name}.backgroundColor',
                                   fg_value, bg_value, 4.5))
    lines += leak_lines(prose)

    counts = {tag: sum(line.startswith(f'[{tag}]') for line in lines) for tag in ('PASS', 'FAIL', 'SKIP', 'WARN')}
    lines.append(f'[SUMMARY] {counts["PASS"]} pass, {counts["FAIL"]} fail, {counts["SKIP"]} skip, '
                 f'{counts["WARN"]} warn')
    print('\n'.join(one_line(line) for line in lines))
    return 1 if counts['FAIL'] else 0


# ---------- inventory ----------

STYLE_EXT = {'.css', '.scss', '.sass', '.less'}
MARKUP_EXT = {'.html', '.htm', '.vue', '.svelte', '.astro', '.jsx', '.tsx'}
SKIP_DIRS = {'node_modules', '.git', 'dist', 'build', '.next', 'out', 'coverage', 'vendor'}
CATEGORIES = ('color', 'spacing', 'offset', 'font-size', 'radius', 'duration', 'tailwind')
COMPARED = ('color', 'spacing', 'font-size', 'radius', 'duration')
COLOR_FUNCTIONS = {'rgb', 'rgba', 'hsl', 'hsla', 'oklch', 'oklab', 'lab', 'lch', 'hwb', 'color', 'color-mix'}
HEX = re.compile(r'#[0-9a-fA-F]{3,8}')
# masking: strings run to the closing quote (a backslash escapes anything, newlines included); an unescaped
# newline ends a CSS string early, so a stray quote cannot swallow the rest of the file
STRINGS = {quote: re.compile(rf'{quote}(?:[^{quote}\\\n]|\\[\s\S])*{quote}?') for quote in '"\''}
MASK_START = re.compile(r'/\*|//|["\']|(?<![\w-])url\(\s*(?=[^"\'\s)])', re.I)
DECLARATION = re.compile(r'(?<![\w-])(--[\w-]+|[a-zA-Z][\w-]*)\s*:\s*([^;{}]*)(?=[;}]|\Z)')
SASS_DECLARATION = re.compile(r'(?<![\w-])(--[\w-]+|[a-zA-Z][\w-]*)[ \t]*:[ \t]*([^;{}\n]*)(?=[;}\n]|\Z)')  # indented syntax
# properties whose bare keywords are colors; elsewhere a word like `Red` (font-family: Red Hat) is not a color
COLOR_PROPERTY = re.compile(r'--.+|color|background(?:-color)?|border(?:-(?:top|right|bottom|left|block|inline)'
                            r'(?:-(?:start|end))?)?(?:-color)?|outline(?:-color)?|fill|stroke|text-decoration(?:-color)?'
                            r'|caret-color|accent-color|column-rule(?:-color)?|box-shadow|text-shadow')
CLASS_ATTR = re.compile(r'(?<![\w-])(?:class|className)\s*=\s*\{?\s*(["\'`])(.*?)\1', re.S)
TW_SPACING = r'-?(?:p[xytrblse]?|m[xytrblse]?|gap(?:-[xy])?|space-[xy])'
TW_RADIUS = r'rounded(?:-[trblse]{1,2})?'
TW_COLOR = r'(?:bg|text|border(?:-[trblxyse])?)'
TW_HUES = ('slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|'
           'indigo|violet|purple|fuchsia|pink|rose')
TW_STANDARD = re.compile(
    rf'{TW_SPACING}-[\w.]+|text-(?:xs|sm|base|lg|[2-9]?xl)|{TW_RADIUS}(?:-(?:none|xs|sm|md|lg|[2-4]?xl|full))?'
    rf'|{TW_COLOR}-(?:(?:{TW_HUES})-\d{{2,3}}|black|white|transparent|current)')
TW_ARBITRARY = re.compile(r'(-?[a-z]+(?:-[a-z]+)*)-\[(.+)\]', re.S)


def mask_css(css, line_comments):
    """Blank comments, strings, and unquoted url() contents in one left-to-right pass (offsets and newlines kept).

    Whatever starts first wins, so `"// not a comment"`, `content: "/*"`, and `url(//cdn/a.png)` stay intact and a
    `*/` inside a string closes nothing. `//` comments exist only in SCSS, Sass, and Less (`line_comments`).
    """
    parts, kept, search = [], 0, 0
    while match := MASK_START.search(css, search):
        token, start = match[0], match.start()
        if token == '//' and not line_comments:
            search = start + 1  # plain CSS: `//` is not a comment, but a `/*` may start at the second slash
            continue
        if token == '/*':
            end = css.find('*/', start + 2)
            end = len(css) if end < 0 else end + 2
        elif token == '//':
            end = css.find('\n', start)
            end = len(css) if end < 0 else end
        elif token in STRINGS:
            end = STRINGS[token].match(css, start).end()
        else:  # unquoted url(: keep "url(" and ")", blank the address (it may hold // or ;)
            start = match.end()
            end = css.find(')', start)
            end = len(css) if end < 0 else end
        parts += [css[kept:start], re.sub(r'[^\n]', ' ', css[start:end])]
        kept = search = end
    return ''.join(parts) + css[kept:]


def blank(pattern, text):
    """Replace matches with spaces so offsets and line numbers stay valid."""
    return re.sub(pattern, lambda m: re.sub(r'[^\n]', ' ', m[0]), text, flags=re.S)


def split_values(value):
    """Top-level tokens split on whitespace, commas, and slashes; a function call (any nesting) is one token."""
    tokens, depth, current = [], 0, ''
    for char in value:
        depth = depth + 1 if char == '(' else max(depth - 1, 0) if char == ')' else depth
        if depth == 0 and (char.isspace() or char in ',/'):
            if current:
                tokens.append(current)
            current = ''
        else:
            current += char
    return tokens + [current] if current else tokens


def function_call(token):
    """(lowercase name, arguments) for a token like `calc(...)`, else None."""
    match = re.fullmatch(r'([\w-]+)\((.*)\)', token, re.S)
    return (match[1].lower(), match[2]) if match else None


def color_literals(value, keywords):
    """Hex, color functions, and (if `keywords`) named colors as whole tokens. Other functions (light-dark,
    gradients) are searched inside; var() and url() are skipped."""
    for token in split_values(value):
        call = function_call(token)
        if call is None:
            if HEX.fullmatch(token) or (keywords and token.lower() in NAMED_COLORS):
                yield token
        elif call[0] in COLOR_FUNCTIONS:
            yield token
        elif call[0] not in ('var', 'url'):
            yield from color_literals(call[1], keywords)


def is_color(raw):
    call = function_call(raw)
    return bool(HEX.fullmatch(raw) or raw.lower() in NAMED_COLORS or (call and call[0] in COLOR_FUNCTIONS))


def length_key(token):
    """(display, unit) for a measurable length, (raw, None) for calc()-like values, None to ignore."""
    call = function_call(token)
    if call:
        return None if call[0] == 'var' else (one_line(token), None)  # calc(), min(), clamp(): counted, not judged
    match = re.fullmatch(r'(-?)(\d+\.?\d*|\.\d+)([a-z]+)', token.lower())
    if not match or float(match[2]) == 0:
        return None  # 0, auto, inherit, percentages, unitless numbers
    value, unit = float(match[2]), match[3]
    if unit == 'rem':
        value, unit = value * 16, 'px'
    return f'{match[1]}{round(value, 4):g}{unit}', unit


def duration_key(token):
    match = re.fullmatch(r'(-?)(\d+\.?\d*|\.\d+)(ms|s)', token.lower())
    if not match or float(match[2]) == 0:
        return None
    value = float(match[2]) * (1000 if match[3] == 's' else 1)
    return f'{match[1]}{round(value, 3):g}ms', 'ms'


def color_key(raw):
    color = parse_color(raw)
    return (to_hex(color), 'color') if color else (one_line(raw).lower(), None)


class Inventory:
    def __init__(self):
        self.values = {category: {} for category in CATEGORIES}

    def add(self, category, key, raw, location):
        if key is None:
            return
        display, unit = key
        entry = self.values[category].setdefault(display, {'unit': unit, 'raw': set(), 'locations': [], 'count': 0})
        entry['count'] += 1
        entry['raw'].add(one_line(raw))
        if location not in entry['locations'] and len(entry['locations']) < 3:
            entry['locations'].append(location)

    def declaration(self, prop, value, location):
        value = re.sub(r'!important', '', value, flags=re.I)
        prop = prop.lower()
        for literal in color_literals(value, COLOR_PROPERTY.fullmatch(prop)):
            self.add('color', color_key(literal), literal, location)
        if prop == 'font':
            # the size is the first token with a unit or % (weights are unitless; split_values drops /line-height);
            # system fonts (menu, caption) and size keywords (small, larger) have none
            for token in split_values(value):
                call = function_call(token)
                if re.fullmatch(r'-?(?:\d+\.?\d*|\.\d+)(?:%|[a-z]+)', token.lower()) or (
                        call and call[0] in ('calc', 'min', 'max', 'clamp')):
                    self.add('font-size', length_key(token), token, location)
                    break
            return
        if prop in ('gap', 'row-gap', 'column-gap') or re.fullmatch(r'(?:margin|padding)(?:-[\w-]+)?', prop):
            category, key = 'spacing', length_key
        elif re.fullmatch(r'top|right|bottom|left|inset(?:-[\w-]+)?', prop):
            category, key = 'offset', length_key
        elif prop == 'font-size':
            category, key = 'font-size', length_key
        elif re.fullmatch(r'border(?:-[\w-]+)?-radius', prop):
            category, key = 'radius', length_key
        elif re.match(r'(?:transition|animation)', prop):
            category, key = 'duration', duration_key  # every layer and part; cubic-bezier(...) is one token
        else:
            return
        for token in split_values(value):
            self.add(category, key(token), token, location)

    def css(self, css, offset, locate, pattern=DECLARATION, line_comments=False):
        # mask before locating declarations, so `content: "a; padding: 99px"` adds nothing
        for match in pattern.finditer(mask_css(css, line_comments)):
            self.declaration(match[1], match[2], locate(offset + match.start()))

    def utility(self, cls, location):
        # classify without variants (md:hover:), the important modifier (!x or x!), or /opacity and /line-height
        base = re.split(r':(?![^\[]*\])', cls)[-1].strip('!')
        base, modifier = re.fullmatch(r'(.*?)(/(?:[\w.]+|\[[^\]]*\]))?', base, re.S).groups()
        if arbitrary := TW_ARBITRARY.fullmatch(base):
            prefix = arbitrary[1].lstrip('-')
            raw = re.sub(r'^(?:color|length):', '', arbitrary[2].replace('_', ' '))
            if re.fullmatch(TW_SPACING, prefix):
                category, key = 'spacing', length_key(raw)
            elif re.fullmatch(TW_RADIUS, prefix):
                category, key = 'radius', length_key(raw)
            elif re.fullmatch(TW_COLOR, prefix) and is_color(raw):
                # bg-[#f00]/50 is translucent: list it as an unsupported value rather than judge its opaque base
                category, key = 'color', (f'{one_line(raw).lower()}{modifier}', None) if modifier else color_key(raw)
            elif prefix == 'text' and length_key(raw):
                category, key = 'font-size', length_key(raw)
            else:
                return  # grid-cols-[...], border-[2px], text-[var(--x)]: outside the inventoried categories
            self.add('tailwind', (cls, None), cls, location)
            self.add(category, key, raw, location)
        elif TW_STANDARD.fullmatch(base):
            self.add('tailwind', (cls, None), cls, location)

    def scan(self, path, display):
        text = Path(path).read_text(encoding='utf-8', errors='replace')
        newlines = [i for i, char in enumerate(text) if char == '\n']

        def locate(offset):
            return f'{display}:{bisect.bisect_left(newlines, offset) + 1}'

        suffix = Path(path).suffix.lower()
        if suffix in STYLE_EXT:
            self.css(text, 0, locate, SASS_DECLARATION if suffix == '.sass' else DECLARATION, suffix != '.css')
            return
        text = blank(r'<!--.*?-->', text)
        for match in re.finditer(r'<style\b([^>]*)>(.*?)</style\s*>', text, re.S | re.I):
            lang = re.search(r'\blang\s*=\s*["\']?(\w+)', match[1])
            lang = lang[1].lower() if lang else 'css'
            self.css(match[2], match.start(2), locate, SASS_DECLARATION if lang == 'sass' else DECLARATION,
                     lang in ('scss', 'sass', 'less'))
        for match in re.finditer(r'(?<![\w-])style\s*=\s*(["\'])(.*?)\1', text, re.S):
            self.css(match[2], match.start(2), locate)
        for match in CLASS_ATTR.finditer(text):
            for cls in re.finditer(r'\S+', match[2]):
                self.utility(cls[0], locate(match.start(2) + cls.start()))


def iter_files(paths):
    for path in paths:
        if not os.path.exists(path):
            fail(f'path not found: {path}')
    for path in paths:
        if os.path.isfile(path):
            candidates = [path]
        else:
            candidates = []
            for root, dirs, files in os.walk(path):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                candidates += [os.path.join(root, name) for name in sorted(files)]
        for file in candidates:
            if Path(file).suffix.lower() in STYLE_EXT | MARKUP_EXT:
                relative = os.path.relpath(file)
                yield file, file if relative.startswith('..') else relative


def scale_category(token):
    """The inventory category a DESIGN.md token sets the scale for, or None."""
    parts = token.split('.')
    if parts[0] == 'motion':
        # by field position only: motion.<name>.duration, or a bare scalar such as motion.feedback: 160ms
        return 'duration' if len(parts) == 2 or (len(parts) == 3 and parts[2] == 'duration') else None
    if parts[0] == 'typography':
        return 'font-size' if parts[-1] == 'fontSize' else None
    return {'colors': 'color', 'spacing': 'spacing', 'rounded': 'radius'}.get(parts[0])


def design_scales(path):
    """Scale keys per category. Duplicate keys or broken references in scale tokens print FAIL lines and exit 2."""
    data, duplicates, _ = load_design(path)
    failures = [f'[FAIL] duplicate-key {key} (line {line})' for key, line in duplicates]
    scales = {category: set() for category in COMPARED}
    for token, value in resolve(dict(flatten(data))).items():
        category = scale_category(token)
        if category is None:
            continue
        if value is BROKEN:
            failures.append(f'[FAIL] broken-ref {token}')
            continue
        if not isinstance(value, (str, int, float)):
            continue
        value = str(value)
        if category == 'color':
            key = color_key(value) if parse_color(value) else None
        else:
            key = (duration_key if category == 'duration' else length_key)(value)
        if key and key[1]:
            scales[category].add(key)
    if failures:
        print('\n'.join(one_line(line) for line in failures))
        fail(f'{path} has structural errors; fix them (see the check subcommand) before comparing')
    return scales


def inventory(args):
    scales = design_scales(args.design) if args.design else None
    found = Inventory()
    for path, display in iter_files(args.paths):
        found.scan(path, display)

    def ranked(category):
        return sorted(found.values[category].items(), key=lambda item: (-item[1]['count'], item[0]))

    if scales is None:
        for category in CATEGORIES:
            if found.values[category]:
                print(f'{category}:')
            for display, entry in ranked(category):
                aliases = sorted(entry['raw'] - {display})
                label = f'{display} ({", ".join(aliases)})' if aliases else display
                print(f'  {one_line(label)}  {entry["count"]}  {one_line(", ".join(entry["locations"]))}')
        return 0

    off_scale = 0
    for category in COMPARED:
        keys = {display.lstrip('-') for display, _ in scales[category]}
        units = {unit for _, unit in scales[category]}
        for display, entry in ranked(category):
            # never judged: calc()-like or unsupported values, and em values when the scale has no em token
            if entry['unit'] is None or (entry['unit'] == 'em' and 'em' not in units):
                continue
            if display.lstrip('-') not in keys:  # an empty scale reports every value: the spec has a gap
                off_scale += 1
                print(one_line(f'[OFF-SCALE] {category} {display} ({entry["count"]}) '
                               f'{", ".join(entry["locations"])}'))
    print(f'[SUMMARY] {off_scale} off-scale')
    return 1 if off_scale else 0


def pair(value):
    fg, sep, bg = value.partition(':')
    if not (fg and sep and bg) or ':' in bg:
        raise argparse.ArgumentTypeError(f'expected FG:BG, got {value!r}')
    return fg, bg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    check_parser = commands.add_parser('check', help='contrast, theme parity, references, and leak scan')
    check_parser.add_argument('design', metavar='DESIGN.md')
    for option, minimum in (('--pair', '4.5'), ('--large', '3.0'), ('--non-text', '3.0')):
        check_parser.add_argument(option, type=pair, action='append', default=[], metavar='FG:BG',
                                  help=f'color tokens under colors, without theme; min ratio {minimum}')
    inventory_parser = commands.add_parser('inventory', help='count style values in CSS and markup')
    inventory_parser.add_argument('paths', nargs='+', metavar='PATH')
    inventory_parser.add_argument('--design', metavar='DESIGN.md', help='report values off the DESIGN.md scales')
    args = parser.parse_args()
    return check(args) if args.command == 'check' else inventory(args)


if __name__ == '__main__':
    sys.exit(main())
