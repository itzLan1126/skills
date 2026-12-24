"""Start-up and process helpers for the scripts in this directory.

A bare `python3` takes about 15 ms to start. Importing argparse and building a parser adds 11 ms, subprocess 4 ms,
hashlib 2.5 ms and interpreter teardown 2 ms, so scripts that do a few milliseconds of work avoid all four.
Every skill that needs this file has its own identical copy, because skills are installed one directory at a time.
"""
import os
import sys
from types import SimpleNamespace


def arg(name, **options):
    """One argument in a spec: the parameters of argparse's add_argument, plus group=(name, required) for
    mutually exclusive options."""
    return name, options


def parse_args(doc, spec, argv=None):
    """Parse argv by spec: a list of arg(), or {command: (help, [arg(), ...])} for subcommands.

    Well-formed command lines take the quick path. Everything else (--help, --opt=value, abbreviations, mistakes)
    goes to argparse, which is built from the same spec and so words every message.
    """
    argv = sys.argv[1:] if argv is None else argv
    args = quick_parse(spec, argv)
    return build_parser(doc, spec).parse_args(argv, SimpleNamespace()) if args is None else args


def quick_parse(spec, argv):
    """The parsed arguments, or None when argparse has to decide."""
    args = SimpleNamespace()
    if isinstance(spec, dict):
        if not argv or argv[0] not in spec:
            return None
        args.command, spec, argv = argv[0], spec[argv[0]][1], argv[1:]
    options, positionals, missing, groups = {}, [], set(), {}
    for name, kw in spec:
        dest = name.lstrip('-').replace('-', '_')
        setattr(args, dest, False if kw.get('action') == 'store_true' else kw.get('default'))
        if name[0] != '-':
            positionals.append((dest, kw))
            continue
        options[name] = dest, kw
        if kw.get('required'):
            missing.add(dest)
        if 'group' in kw:
            groups[kw['group']] = None
    words, blocks, i = [], 0, 0
    while i < len(argv):
        word = argv[i]
        if word not in options:
            if word[:1] == '-' and word != '-':
                return None
            blocks += i == 0 or not words or words[-1][0] != i - 1
            words.append((i, word))
            i += 1
            continue
        dest, kw = options[word]
        if 'group' in kw:
            if groups[kw['group']] not in (None, word):
                return None
            groups[kw['group']] = word
        missing.discard(dest)
        i += 1
        if kw.get('action') == 'store_true':
            setattr(args, dest, True)
            continue
        nargs, start = kw.get('nargs'), i
        limit = len(argv) if nargs == '+' else start + (nargs or 1)
        while i < min(limit, len(argv)) and argv[i][:1] != '-':
            i += 1
        if i == start or (nargs != '+' and i != limit):
            return None
        try:
            value = convert(kw, argv[start:i])
        except Exception:  # whatever a converter raises, argparse calls it again and reports it
            return None
        setattr(args, dest, [*getattr(args, dest), value] if kw.get('action') == 'append' else value)
    if missing or any(required and not groups[name, required] for name, required in groups):
        return None
    words = [word for _, word in words]
    for dest, kw in positionals:
        nargs = kw.get('nargs')
        if nargs == '+':
            if not words or blocks > 1:
                return None
            setattr(args, dest, words)
            words = []
        elif words:
            setattr(args, dest, words.pop(0))
        elif nargs != '?':
            return None
    return None if words else args


def convert(kw, values):
    values = [kw['type'](value) for value in values] if 'type' in kw else values
    if 'choices' in kw and any(value not in kw['choices'] for value in values):
        raise ValueError(values)
    return values if 'nargs' in kw else values[0]


def build_parser(doc, spec):
    import argparse

    class Parser(argparse.ArgumentParser):  # subcommand parsers get the same class
        def error(self, message):
            self.color = False  # Python 3.14 colors the usage text
            report('ERROR', message, sys.stderr)
            report('USAGE', self.format_usage().partition('usage: ')[2], sys.stderr)
            sys.exit(2)

    layout = argparse.RawDescriptionHelpFormatter if '\n' in doc else argparse.HelpFormatter
    parser = Parser(description=doc, formatter_class=layout)

    def add(target, rows):
        groups = {}
        for name, kw in rows:
            kw = dict(kw)
            group = kw.pop('group', None)
            if group and group not in groups:
                groups[group] = target.add_mutually_exclusive_group(required=group[1])
            (groups[group] if group else target).add_argument(name, **kw)

    if isinstance(spec, dict):
        commands = parser.add_subparsers(dest='command', required=True)
        for name, (help_text, rows) in spec.items():
            add(commands.add_parser(name, **({'help': help_text} if help_text else {})), rows)
    else:
        add(parser, spec)
    return parser


def one_line(value):
    """Fold line breaks and tabs (with the spaces around them) into one space; ordinary spaces stay, so
    file names such as `A  B.css` remain exact while every output line keeps its [TAG] prefix."""
    import re
    value = str(value)
    if value.isprintable():  # no line breaks or tabs to fold
        return value.strip()
    return re.sub(r' *[\r\n\t\f\v][\s]*', ' ', value).strip()


def report(tag, message, file=None):
    """Print one status line, `[TAG] message`, on stdout or `file`. AGENTS.md lists the tags."""
    print(f'[{tag}] {one_line(message)}', file=file)


def fail(message, code=2):
    report('ERROR', message, sys.stderr)
    sys.exit(code)


def run_all(*commands, input=None, capture=True):
    """Run commands in parallel and return [(exit code, stdout bytes, stderr bytes), ...] in the same order.

    `input` goes to the first command's stdin; the others inherit ours. capture=False leaves output on the terminal.
    """
    if not hasattr(os, 'posix_spawnp'):  # Windows
        import subprocess
        done = [subprocess.run(argv, input=None if i else input, capture_output=capture)
                for i, argv in enumerate(commands)]
        return [(result.returncode, result.stdout or b'', result.stderr or b'') for result in done]
    import select
    poller, pids, outputs, sinks, feed = select.poll(), [], [], {}, None
    for argv in commands:
        actions, theirs, output = [], [], (bytearray(), bytearray())
        for target in (1, 2) if capture else ():
            ours, end = os.pipe()
            poller.register(ours, select.POLLIN)
            sinks[ours] = output[target - 1]
            actions.append((os.POSIX_SPAWN_DUP2, end, target))
            theirs.append(end)
        if input is not None and not pids:
            end, feed = os.pipe()
            actions.append((os.POSIX_SPAWN_DUP2, end, 0))
            theirs.append(end)
        # Python ignores SIGPIPE and SIGXFSZ (13 and 25 on Linux and macOS); children need the defaults back.
        pids.append(os.posix_spawnp(argv[0], argv, os.environ, file_actions=actions, setsigdef=(13, 25)))
        outputs.append(output)
        for fd in theirs:
            os.close(fd)
    if feed is not None:
        try:
            view = memoryview(input)
            while view:
                view = view[os.write(feed, view):]
        except BrokenPipeError:  # the command stopped reading; its exit code tells why
            pass
        os.close(feed)
    while sinks:
        for fd, _ in poller.poll():
            chunk = os.read(fd, 1 << 16)
            if chunk:
                sinks[fd].extend(chunk)
            else:
                poller.unregister(fd)
                os.close(fd)
                del sinks[fd]
    states = [os.waitpid(pid, 0)[1] for pid in pids]
    codes = [-os.WTERMSIG(state) if os.WIFSIGNALED(state) else os.WEXITSTATUS(state) for state in states]
    return [(code, bytes(out), bytes(err)) for code, (out, err) in zip(codes, outputs)]


def new_hash(name, data=b''):
    """hashlib.new for 'sha1' or 'sha256', without loading OpenSSL where Python ships its own implementation."""
    try:
        return getattr(__import__({'sha1': '_sha1', 'sha256': '_sha2'}[name]), name)(data)
    except (ImportError, AttributeError):
        import hashlib
        return hashlib.new(name, data)


def run(main):
    """Exit with main()'s result, skipping interpreter teardown; an uncaught exception still prints its traceback."""
    try:
        code = main()
    except SystemExit as stop:
        code = stop.code
    if not isinstance(code, (int, type(None))):
        report('ERROR', code, sys.stderr)
        code = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code or 0)
