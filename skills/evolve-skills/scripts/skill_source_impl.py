"""Find a skill and decide if the user owns it; snapshot it for drafting; write the verified draft back with a
recoverable backup; undo."""
from datetime import datetime, timezone
import json
import os
import re
import stat
import sys

from fastcli import arg, new_hash, parse_args, run_all

NAME = r'[a-z0-9]+(-[a-z0-9]+)*'
MAX_NAME = 64
IGNORED = {'__pycache__', '.DS_Store', '.git'}  # never snapshotted, hashed, synced or deleted
DATA_PARTS = ('evals', 'tests')
FAIL_AT = 'EVOLVE_SKILLS_FAIL_AT'  # test hook: simulate a crash at a named step


def search_dirs():
    """Skill directories, project-local first. `--dirs` replaces this list."""
    cwd, home = os.getcwd(), os.path.expanduser('~')
    return [f'{cwd}/skills', f'{cwd}/.claude/skills', f'{cwd}/.agents/skills', f'{home}/.agents/skills',
            f'{home}/.claude/skills', f'{home}/.codex/skills', f'{home}/.gemini/skills',
            f'{home}/.gemini/antigravity-cli/skills']


def default_lock():
    return os.path.expanduser('~/.agents/.skill-lock.json')


def fail(message, code=2):
    print(f'error: {message}', file=sys.stderr)
    sys.exit(code)


def emit(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    sys.exit(code)


def fault(point):
    if os.environ.get(FAIL_AT) == point:
        raise OSError(f'simulated failure at {point}')


def data_dir(name):
    base = os.environ.get('XDG_DATA_HOME') or ''
    base = base if os.path.isabs(base) else os.path.expanduser('~/.local/share')
    return os.path.join(base, 'evolve-skills', name)


def runs_root():
    base = os.environ.get('TMPDIR')
    if not (base and os.path.isdir(base) and os.access(base, os.W_OK | os.X_OK)):
        import tempfile  # 5 ms to import, so only when TMPDIR does not settle it
        base = tempfile.gettempdir()
    return os.path.join(os.path.realpath(base), 'evolve-skills')


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


# --- trees and hashes (verify.py imports these, so both sides use one definition) ---

def walk(root):
    """(files {rel: path}, dirs {rel}, links [rel]) under root. Links are reported, never followed."""
    files, dirs, links = {}, set(), []

    def visit(directory, prefix):
        with os.scandir(directory) as found:
            items = list(found)
        for item in items:
            rel = prefix + item.name
            if item.name in IGNORED:
                continue
            if item.is_symlink():
                links.append(rel)
            elif item.is_dir():
                dirs.add(rel)
                visit(item.path, rel + '/')
            else:
                files[rel] = item.path

    if os.path.islink(root):
        links.append('.')
    elif os.path.isdir(root):
        visit(os.fspath(root), '')
    return files, dirs, sorted(links)


def read_bytes(path):
    with open(path, 'rb', buffering=0) as file:
        return file.readall()


def write_text(path, text):
    with open(path, 'w', encoding='utf-8') as file:
        file.write(text)


def entries(root, prefix=''):
    files, _, links = walk(root)
    out = [(prefix + rel, b'F' + read_bytes(path)) for rel, path in files.items()]
    for rel in links:
        out.append((prefix + rel, b'L' + os.fsencode(os.readlink(os.path.join(root, rel) if rel != '.' else root))))
    return out


def digest(items):
    h = new_hash('sha256')
    for key, blob in sorted(items):
        h.update(os.fsencode(key) + b'\0' + blob + b'\0')
    return h.hexdigest()


def skill_hash(path):
    return digest(entries(path))


def data_hash(data, meta=None):
    """evals/, tests/ and meta.json of a data dir. `meta` overrides meta.json with a path or bytes."""
    items = [e for part in DATA_PARTS for e in entries(os.path.join(data, part), f'{part}/')]
    meta = os.path.join(data, 'meta.json') if meta is None else meta
    if isinstance(meta, bytes):
        items.append(('meta.json', b'F' + meta))
    elif os.path.isfile(meta):
        items.append(('meta.json', b'F' + read_bytes(meta)))
    return digest(items)


def draft_hash(draft):
    """What `verify.py changes` approves and `apply` writes: draft/skill plus draft/data."""
    return digest(entries(os.path.join(draft, 'skill'), 'skill/') + entries(os.path.join(draft, 'data'), 'data/'))


def mtime_iso(path):
    files, _, _ = walk(path)
    stamps = [os.stat(p).st_mtime for p in files.values()]
    if not stamps:
        return None
    return datetime.fromtimestamp(max(stamps), timezone.utc).isoformat().replace('+00:00', 'Z')


# --- locating ---

def load_lock(path):
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        return {}
    lock = load_json(path, 'lock file')
    skills = lock.get('skills') if isinstance(lock, dict) else None
    if not isinstance(skills, dict):
        fail(f'lock file {path} has an unexpected format (want {{"skills": {{name: {{...}}}}}}); '
             'cannot tell who owns this skill')
    return skills


def lock_entry(lock, name):
    """The lock entry for name, or None if unrecorded. A recorded name with a malformed entry is an error."""
    skills = load_lock(lock)
    if name not in skills:
        return None
    entry = skills[name]
    if not isinstance(entry, dict) or not isinstance(entry.get('sourceType'), str) or not entry['sourceType']:
        fail(f'lock file {lock} records {name!r} without a sourceType; cannot tell who owns this skill')
    return entry


def find_copies(name, dirs):
    seen = []
    for d in dirs:
        candidate = os.path.join(os.path.expanduser(d), name)
        if os.path.isfile(os.path.join(candidate, 'SKILL.md')):
            real = os.path.realpath(candidate)
            if real not in seen:
                seen.append(real)
    return seen


def valid_name(name):
    return len(name) <= MAX_NAME and re.fullmatch(NAME, name) is not None


def make_run_dir(name, lock, dirs):
    root = runs_root()
    os.makedirs(root, exist_ok=True, mode=0o700)
    first = run = f'{root}/{name}-{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}'
    n = 1
    while True:
        try:
            os.mkdir(run, 0o700)
            break
        except FileExistsError:  # also when another locate took the name just now
            n += 1
            run = f'{first}-{n}'
    os.chmod(run, 0o700)
    # workspace re-checks ownership against the same lock and directories.
    write_text(f'{run}/locate.json', json.dumps({'name': name, 'lock': lock, 'dirs': dirs}, indent=2) + '\n')
    return run


def resolve(name, lock, dirs):
    """{entry, origin, path, copies}; origin is the lock's sourceType or 'unrecorded'."""
    entry = lock_entry(lock, name)
    copies = find_copies(name, dirs)
    origin = entry['sourceType'] if entry else 'unrecorded'
    out = {'entry': entry, 'origin': origin, 'path': None, 'copies': copies}
    if origin == 'local':
        path = os.path.realpath(os.path.expanduser(entry.get('source', '')))
        if not os.path.isfile(os.path.join(path, 'SKILL.md')):
            fail(f'lock says {name} was installed from {path}, but that directory has no SKILL.md')
        out.update(path=path, copies=[path] + [c for c in copies if c != path])
    elif origin == 'unrecorded':
        if not copies:
            fail(f'skill {name!r} not found in: ' + ', '.join(dirs))
        out['path'] = copies[0] if len(copies) == 1 else None
    return out


def cmd_locate(args):
    name, dirs, lock = args.name, args.dirs or search_dirs(), os.path.expanduser(args.lock or default_lock())
    if args.new:
        entry = lock_entry(lock, name)
        copies = find_copies(name, dirs)
        reasons = []
        if not valid_name(name):
            reasons.append(f'name must match {NAME} and be at most {MAX_NAME} characters')
        if copies:
            reasons.append('a skill with this name already exists: ' + ', '.join(copies))
        if entry:
            reasons.append(f"the install lock already records {name!r} (source: {entry.get('source')})")
        if reasons:
            for reason in reasons:
                print(f'error: {reason}', file=sys.stderr)
            emit({'name': name, 'available': False, 'reasons': reasons, 'copies': copies}, 1)
        candidates = [{'path': d, 'exists': os.path.isdir(d)} for d in map(os.path.expanduser, dirs)]
        emit({'name': name, 'available': True, 'candidates': candidates,
              'run_dir': make_run_dir(name, lock, dirs)})
    if not valid_name(name):
        fail(f'invalid skill name {name!r}')
    found = resolve(name, lock, dirs)
    origin, path, copies, entry = found['origin'], found['path'], found['copies'], found['entry']
    if origin not in ('local', 'unrecorded'):
        print(f"error: {name} was installed from {entry.get('source')} ({origin}); refining remote skills is not "
              'supported', file=sys.stderr)
        emit({'name': name, 'owned': False, 'origin': origin, 'source': entry.get('source')}, 1)
    hashes = [skill_hash(c) for c in copies]
    ref_hash = hashes[0]  # `path` is the first copy whenever there is one
    out = {'name': name, 'owned': True, 'origin': origin,
           'source': path if origin == 'local' else None,
           'path': path,
           'copies': [{'path': c, 'same_as_path': h == ref_hash, 'window_start': mtime_iso(c)}
                      for c, h in zip(copies, hashes)],
           'installed_drift': origin == 'local' and any(h != ref_hash for h in hashes),
           'window_start': entry.get('updatedAt') if origin == 'local' else (mtime_iso(path) if path else None),
           'run_dir': make_run_dir(name, lock, dirs)}
    if origin == 'unrecorded':
        print(f'note: {name} has no install record; treating it as the user\'s own skill', file=sys.stderr)
    emit(out)


# --- copying and syncing ---

def copy_file(src, dst):
    """shutil.copy2: content, times and mode. Rare cases (file flags, extended attributes, devices) go to shutil."""
    info = os.stat(src)
    try:
        plain = (stat.S_ISREG(info.st_mode) and not getattr(info, 'st_flags', 0)
                 and not (hasattr(os, 'listxattr') and os.listxattr(src)))
    except OSError:  # a file system without extended attributes, or a file whose list we may not read
        plain = False
    if not plain:
        import shutil
        shutil.copy2(src, dst)
        return
    with open(dst, 'wb') as file:
        file.write(read_bytes(src))
    copy_times_and_mode(info, dst)


def copy_times_and_mode(info, dst):
    os.utime(dst, ns=(info.st_atime_ns, info.st_mtime_ns))
    os.chmod(dst, stat.S_IMODE(info.st_mode))


def copy_tree(src, dst):
    """Copy src without IGNORED, keeping links as links; a missing src gives an empty directory."""
    os.makedirs(dst)
    if not os.path.isdir(src):
        return
    with os.scandir(src) as found:
        for item in found:
            target = os.path.join(dst, item.name)
            if item.name in IGNORED:
                continue
            if item.is_symlink():
                os.symlink(os.readlink(item.path), target)
            elif item.is_dir():
                copy_tree(item.path, target)
            else:
                copy_file(item.path, target)
    copy_times_and_mode(os.stat(src), dst)


def remove_tree(path):
    """shutil.rmtree without its 3 ms import: links are removed, never followed."""
    if os.path.islink(path):
        raise OSError(f'refusing to remove {path}: it is a symbolic link')
    with os.scandir(path) as found:
        items = list(found)
    for item in items:
        if item.is_dir(follow_symlinks=False):
            remove_tree(item.path)
        else:
            os.unlink(item.path)
    os.rmdir(path)


def set_writable(root, writable):
    """Add owner write (or drop all write bits) without touching execute bits or anything behind a link."""
    def chmod(path):
        mode = os.stat(path, follow_symlinks=False).st_mode
        os.chmod(path, mode | 0o200 if writable else mode & ~0o222)
    with os.scandir(root) as found:
        for item in found:
            if item.is_dir(follow_symlinks=False):
                set_writable(item.path, writable)
            elif not item.is_symlink():
                chmod(item.path)
    chmod(root)


def plan(src, dst, label=''):
    """Changes that make dst mirror src. src must be a real directory; links on either side are refused."""
    if os.path.islink(src) or not os.path.isdir(src):
        fail(f'{src} is missing or not a directory; nothing was written')
    sf, sd, sl = walk(src)
    df, dd, dl = walk(dst)
    if sl or dl:
        fail('symbolic links are not synced; remove them first: ' +
             ', '.join([f'{src}/{r}' for r in sl] + [f'{dst}/{r}' for r in dl]))
    # A directory that must become a file would have to lose excluded content (caches, .git) the backup never holds.
    blocked = [f'{dst}/{r}' for r in sf if r in dd and holds_excluded(f'{dst}/{r}')]
    if blocked:
        fail('these directories would become files but still hold __pycache__, .DS_Store or .git, which are never '
             'backed up; remove those first. Nothing was written: ' + ', '.join(blocked))
    return {'src': src, 'dst': dst, 'label': label,
            'deletes': sorted(r for r in df if r not in sf),
            'rmdirs': sorted((d for d in dd if d not in sd), key=lambda d: -d.count('/')),
            'mkdirs': sorted((d for d in sd if d not in dd), key=lambda d: d.count('/')),
            'writes': [(r, 'modified' if r in df else 'added') for r in sorted(sf)
                       if r not in df or read_bytes(df[r]) != read_bytes(sf[r])]}


def holds_excluded(path):
    return any(name in IGNORED for _, dirs, files in os.walk(path) for name in dirs + files)


def changes(p):
    return ([{'path': p['label'] + r, 'status': 'deleted'} for r in p['deletes']] +
            [{'path': p['label'] + r, 'status': s} for r, s in p['writes']])


def execute(p):
    """Deletes, then emptied directories, then new directories, then writes: case-only renames and file<->dir
    swaps land, and empty directories in the source exist in the target."""
    src, dst = p['src'], p['dst']
    for rel in p['deletes']:
        if os.path.lexists(f'{dst}/{rel}'):
            os.unlink(f'{dst}/{rel}')
    for rel in p['rmdirs']:
        try:
            os.rmdir(f'{dst}/{rel}')
        except FileNotFoundError:
            pass
        except OSError:
            if os.path.isfile(f'{src}/{rel}'):  # plan() refuses this case up front; anything else is a real failure
                raise
            # Only excluded content (caches, .git) is left: keep the directory and leave those files alone.
    os.makedirs(dst, exist_ok=True)
    for rel in p['mkdirs']:
        os.makedirs(f'{dst}/{rel}', exist_ok=True)
    for rel, _ in p['writes']:
        path = f'{dst}/{rel}'
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.islink(path):
            os.unlink(path)
        copy_file(f'{src}/{rel}', path)


# --- workspace / apply / restore / cleanup ---

def load_json(path, what):
    try:
        with open(path, encoding='utf-8') as file:
            return json.load(file)
    except (OSError, ValueError) as error:
        fail(f'cannot read {what} {path}: {error}')


def write_atomic(path, data):
    """Write via a temp file and os.replace; never write through a symlink."""
    if os.path.islink(path):
        fail(f'{path} is a symbolic link; refusing to write through it')
    directory, name = os.path.split(path)
    tmp = os.path.join(directory, f'.{name}.{os.getpid()}.tmp')
    with open(tmp, 'wb') as file:
        file.write(data if isinstance(data, bytes) else data.encode())
    os.replace(tmp, path)


def save_state(path, state):
    write_atomic(path, json.dumps(state, indent=2) + '\n')


def refuse_data_links(data):
    for path in (data, f'{data}/backups', f'{data}/meta.json'):
        if os.path.islink(path):
            fail(f'{path} is a symbolic link; refusing to read or write through it')


def file_sha(path):
    return new_hash('sha256', read_bytes(path)).hexdigest()


def cmd_workspace(args):
    name = args.name
    if not valid_name(name):
        fail(f'invalid skill name {name!r}')
    run = os.path.realpath(args.run)
    if os.path.exists(f'{run}/workspace.json'):
        fail(f'{run} already has a workspace; start a new run with locate', 1)
    lock, dirs = default_lock(), search_dirs()
    if os.path.exists(f'{run}/locate.json'):
        ctx = load_json(f'{run}/locate.json', 'locate record')
        if ctx.get('name') != name:
            fail(f"{run} was created by locate for {ctx.get('name')!r}, not {name!r}")
        lock, dirs = ctx['lock'], ctx['dirs']
    entry = lock_entry(lock, name)
    if entry and entry['sourceType'] != 'local':
        fail(f"{name} was installed from {entry.get('source')} ({entry.get('sourceType')}); refining remote skills "
             'is not supported', 1)
    if args.create:
        taken = find_copies(name, dirs)
        if taken or entry:
            fail(f'{name} already exists: ' + ', '.join(taken or [str(entry.get('source'))]), 1)
        target = os.path.join(os.path.realpath(os.path.expanduser(args.create)), name)
        if os.path.lexists(target):
            fail(f'{target} already exists', 1)
    else:
        found = resolve(name, lock, dirs)
        if args.path:
            target = os.path.realpath(os.path.expanduser(args.path))
            if target not in found['copies']:
                fail(f'{target} is not a copy of {name} that locate found: ' + ', '.join(found['copies']))
        elif found['path'] is None:
            fail(f"{name} has {len(found['copies'])} copies; pass --path with the one to edit: "
                 + ', '.join(found['copies']))
        else:
            target = found['path']
    data = data_dir(name)
    links = [f'{target}/{r}' for r in walk(target)[2]] if not args.create else []
    links += [f'{data}/{part}/{r}' for part in DATA_PARTS for r in walk(f'{data}/{part}')[2]]
    if os.path.islink(f'{data}/meta.json'):
        links.append(f'{data}/meta.json')
    if links:
        fail('symbolic links inside the skill or its data are not supported (they could redirect writes outside '
             'it): ' + ', '.join(links))
    warnings = []
    if os.path.isfile(f'{data}/meta.json'):
        try:
            old = json.loads(read_bytes(f'{data}/meta.json')).get('path')
        except (OSError, ValueError, AttributeError):
            old = None
        if old and old != target:
            warnings.append(f'the saved evals and tests in {data} belonged to {old}, not {target}; '
                            'ask the user before reusing them')
    os.makedirs(run, exist_ok=True, mode=0o700)
    base, draft = f'{run}/base', f'{run}/draft'
    # Snapshot once into base, hash base, and derive the draft from base, so draft and baseline always agree.
    if args.create:
        os.makedirs(f'{base}/skill')
    else:
        copy_tree(target, f'{base}/skill')
    for part in DATA_PARTS:
        copy_tree(f'{data}/{part}', f'{base}/data/{part}')
    if os.path.isfile(f'{data}/meta.json'):
        copy_file(f'{data}/meta.json', f'{base}/meta.json')
    copy_tree(f'{base}/skill', f'{draft}/skill')
    copy_tree(f'{base}/data', f'{draft}/data')
    ws = {'skill': name, 'mode': 'create' if args.create else 'refine', 'target': target,
          'base': base, 'draft': draft, 'data': data,
          'target_hash': skill_hash(f'{base}/skill'), 'data_hash': data_hash(f'{base}/data', f'{base}/meta.json')}
    set_writable(base, False)
    write_text(f'{run}/workspace.json', json.dumps(ws, indent=2) + '\n')
    for warning in warnings:
        print(f'warning: {warning}', file=sys.stderr)
    emit({**ws, 'warnings': warnings})


def in_git(path):
    parent = os.path.realpath(path)
    while 'GIT_DIR' not in os.environ and not os.path.lexists(os.path.join(parent, '.git')):
        if parent == os.path.dirname(parent):
            return False
        parent = os.path.dirname(parent)
    try:
        code, out, _ = run_all(['git', '-C', path, 'rev-parse', '--is-inside-work-tree'])[0]
    except FileNotFoundError:
        return False
    return code == 0 and out.strip() == b'true'


def restore_command(name, run_id):
    import shlex
    entry = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'skill_source.py')
    return shlex.join(['python3', entry, 'restore', name, '--backup', run_id])


def cmd_apply(args):
    run = os.path.realpath(args.run)
    run_id = os.path.basename(run)
    ws = load_json(f'{run}/workspace.json', 'workspace')
    target, data, draft = ws['target'], ws['data'], ws['draft']
    create = ws['mode'] == 'create'
    refuse_data_links(data)
    for part in ('skill', 'data', *(f'data/{p}' for p in DATA_PARTS)):
        if os.path.islink(f'{draft}/{part}') or not os.path.isdir(f'{draft}/{part}'):
            fail(f'{draft}/{part} is missing or not a directory; nothing was written')
    # Read the draft once: copy it to staged/, check staged against the approval, and write only from staged.
    staged = f'{run}/staged'
    if os.path.exists(staged):
        set_writable(staged, True)
        remove_tree(staged)
    for part in ('skill', 'data'):
        copy_tree(f'{draft}/{part}', f'{staged}/{part}')
    record = f'{run}/verified.json'
    verified = load_json(record, 'verification record') if os.path.exists(record) else {}
    if verified.get('draft_hash') != draft_hash(staged):
        fail('the draft was not verified, or changed after it was verified; re-run verify.py changes and show the '
             'user the new result before applying', 1)
    backup = f'{data}/backups/{run_id}'
    state_path = f'{backup}/state.json'
    if os.path.exists(state_path):
        status = load_json(state_path, 'state').get('status')
        if status in ('pending', 'restoring'):
            fail(f'run {run_id} stopped part-way earlier; run `{restore_command(ws["skill"], run_id)}` first', 1)
        fail(f'run {run_id} was already applied ({status}); start a new run', 1)
    if os.path.exists(backup):
        remove_tree(backup)  # an incomplete backup from a crash before any write: nothing to recover
    stale = []
    if create and os.path.lexists(target):
        stale.append(f'{target} now exists')
    if not create and skill_hash(target) != ws['target_hash']:
        stale.append('the skill directory')
    if data_hash(data) != ws['data_hash']:
        stale.append('the data directory')
    if stale:
        fail(f"{' and '.join(stale)} changed since the workspace was created; nothing was written. "
             'Start a new run to draft against the current files.', 1)
    plans = [plan(f'{staged}/skill', target)] + [plan(f'{staged}/data/{p}', f'{data}/{p}', f'<data>/{p}/')
                                                   for p in DATA_PARTS]
    meta = (json.dumps({'name': ws['skill'], 'path': target, 'updated_at': now()}, indent=2) + '\n').encode()
    # Full backup and a pending state go to disk before the first write, so restore always has what it needs.
    os.makedirs(backup)
    if not create:
        copy_tree(target, f'{backup}/skill')
    for part in DATA_PARTS:
        if os.path.isdir(f'{data}/{part}'):
            copy_tree(f'{data}/{part}', f'{backup}/data/{part}')
    if os.path.isfile(f'{data}/meta.json'):
        copy_file(f'{data}/meta.json', f'{backup}/meta.json')
    state = {'status': 'pending', 'run_id': run_id, 'skill': ws['skill'], 'mode': ws['mode'], 'created': create,
             'target': target, 'data': data, 'started_at': now(),
             'pre': {'target': ws['target_hash'], 'data': ws['data_hash']},
             'post_expected': {'target': skill_hash(f'{staged}/skill'), 'data': data_hash(f'{staged}/data', meta)},
             'written': [], 'post_files': {}}
    save_state(state_path, state)
    # ponytail: no lock between the hash check and the writes; an edit landing in that window (milliseconds) is
    # overwritten and is not in the backup. Add an flock on <data> if concurrent editors matter.
    try:
        if create:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            fault('apply:mkdir')
            try:
                os.mkdir(target)  # atomic: fails if someone created it after the check above
            except FileExistsError:
                remove_tree(backup)
                fail(f'{target} appeared while applying; nothing was written', 1)
        # Recorded only once the target is ours. post_files holds the content hash of every file apply writes,
        # so a create restore deletes a file only if it still holds exactly that content.
        state['written'] = [r for r, _ in plans[0]['writes']]
        state['post_files'] = {r: file_sha(f'{staged}/skill/{r}') for r in state['written']}
        save_state(state_path, state)
        fault('apply:skill')
        execute(plans[0])
        fault('apply:data')
        for p in plans[1:]:
            execute(p)
        write_atomic(f'{data}/meta.json', meta)
    except OSError as error:
        fail(f'apply stopped part-way ({error}); the backup is complete. Run `{restore_command(ws["skill"], run_id)}`'
             ' to put everything back', 1)
    post = {'target': skill_hash(target), 'data': data_hash(data)}
    state.update(status='applied', applied_at=now(), post=post)
    save_state(state_path, state)
    out = {'changed': [c for p in plans for c in changes(p)], 'backup': backup,
           'restore': restore_command(ws['skill'], run_id)}
    if in_git(target):
        out['note'] = f'{target} is in a git repository; the changes are not committed.'
    if post != state['post_expected']:
        print('error: the written files differ from the verified draft; inspect them or run restore', file=sys.stderr)
        emit(out, 1)
    emit(out)


def pick_backup(backups, run_id):
    if run_id:
        backup = os.path.join(backups, run_id)
        if not os.path.isfile(f'{backup}/state.json'):
            fail(f'no backup at {backup}')
        return backup
    pending = []
    for name in os.listdir(backups) if os.path.isdir(backups) else []:
        try:
            state = json.loads(read_bytes(f'{backups}/{name}/state.json'))
        except (OSError, ValueError):
            continue
        if state.get('status') in ('pending', 'applied', 'restoring'):
            pending.append((state.get('started_at', ''), f'{backups}/{name}'))
    if not pending:
        fail(f'no backup to restore in {backups}')
    return max(pending)[1]


def parents(rel):
    """a/b/c.md -> a/b, a"""
    while '/' in rel:
        rel = rel.rpartition('/')[0]
        yield rel


def cmd_restore(args):
    if not valid_name(args.name):
        fail(f'invalid skill name {args.name!r}')
    data = data_dir(args.name)
    backup = pick_backup(f'{data}/backups', args.backup)
    run_id = os.path.basename(backup)
    state_path = f'{backup}/state.json'
    state = load_json(state_path, 'state')
    status, target = state.get('status'), state['target']
    refuse_data_links(data)
    if os.path.islink(target):
        fail(f'{target} is now a symlink; refusing to restore through it')
    if status == 'restored':
        fail(f'run {run_id} was already restored', 1)
    if status == 'applied':
        # create skips the whole-tree check: it removes files one by one, only if they still match post_files.
        now_t, now_d = skill_hash(target), data_hash(data)
        post = state.get('post') or state['post_expected']
        if (not state['created'] and now_t not in (state['pre']['target'], post['target'])) or \
                now_d not in (state['pre']['data'], post['data']):
            fail(f'{target} or {data} changed after run {run_id} was applied; restoring would overwrite those '
                 f'changes. Compare them with the backup in {backup}', 1)
    elif status not in ('pending', 'restoring'):
        fail(f'unknown state {status!r} in {state_path}')
    # ponytail: pending/restoring skip the content check so an interrupted run can always be finished; a refine
    # file the user edits between two restore attempts is overwritten by the backup. Known limit, see the spec.
    if not state['created'] and (not os.path.isdir(f'{backup}/skill') or os.path.islink(f'{backup}/skill')):
        fail(f'{backup}/skill is missing; cannot restore the skill directory')
    plans = [] if state['created'] else [plan(f'{backup}/skill', target)]
    for part in DATA_PARTS:
        if os.path.isdir(f'{backup}/data/{part}'):
            plans.append(plan(f'{backup}/data/{part}', f'{data}/{part}'))
    state['status'] = 'restoring'
    save_state(state_path, state)
    kept = []
    try:
        fault('restore:skill')
        if state['created']:
            # Remove a file only if it still holds exactly what apply wrote; edited or new files stay.
            # Never look through a symlink: one anywhere on the path could point outside the skill.
            written = state.get('post_files', {})
            for rel, sha in sorted(written.items()):
                path = f'{target}/{rel}'
                linked = any(os.path.islink(f'{target}/{p}') for p in parents(rel))
                if not linked and os.path.isfile(path) and not os.path.islink(path) and file_sha(path) == sha:
                    os.unlink(path)
                elif os.path.lexists(path):
                    kept.append(rel)
            emptied = {p for rel in written for p in parents(rel)}
            for path in [f'{target}/{rel}' for rel in sorted(emptied, key=lambda p: -p.count('/'))] + [target]:
                try:
                    os.rmdir(path)
                except OSError:
                    pass
        else:
            execute(plans.pop(0))
        fault('restore:data')
        for p in plans:
            execute(p)
        for part in DATA_PARTS:
            if not os.path.isdir(f'{backup}/data/{part}') and os.path.exists(f'{data}/{part}'):
                remove_tree(f'{data}/{part}')
        if os.path.isfile(f'{backup}/meta.json'):
            write_atomic(f'{data}/meta.json', read_bytes(f'{backup}/meta.json'))
        elif os.path.lexists(f'{data}/meta.json'):
            os.unlink(f'{data}/meta.json')
    except OSError as error:
        fail(f'restore stopped part-way ({error}); run the same restore command again', 1)
    state.update(status='restored', restored_at=now())
    save_state(state_path, state)
    left = os.path.exists(target)
    out = {'restored': run_id, 'target': target, 'kept': kept, 'removed_target': state['created'] and not left}
    if state['created'] and left:
        out['note'] = f'{target} kept: it holds files edited or added after apply'
    emit(out)


def cmd_cleanup(args):
    run = os.path.realpath(args.run)
    if os.path.dirname(run) != runs_root() or not os.path.isdir(run):
        fail(f'{run} is not a run directory under {runs_root()}; refusing to delete it')
    set_writable(run, True)
    remove_tree(run)
    emit({'removed': run})


COMMANDS = {
    'locate': (None, [arg('name'), arg('--new', action='store_true', help='check a name for a new skill'),
                      arg('--lock'), arg('--dirs', nargs='+')]),
    'workspace': (None, [arg('name'), arg('--run', required=True), arg('--path', group=('source', False)),
                         arg('--create', metavar='PARENT_DIR', group=('source', False))]),
    'apply': (None, [arg('--run', required=True)]),
    'restore': (None, [arg('name'), arg('--backup', metavar='RUN_ID')]),
    'cleanup': (None, [arg('--run', required=True)]),
}


def main():
    args = parse_args(__doc__, COMMANDS)
    {'locate': cmd_locate, 'workspace': cmd_workspace, 'apply': cmd_apply, 'restore': cmd_restore,
     'cleanup': cmd_cleanup}[args.command](args)
