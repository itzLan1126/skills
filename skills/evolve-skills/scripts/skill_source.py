#!/usr/bin/env python3
# Usage: skill_source.py locate    NAME [--new] [--lock ~/.agents/.skill-lock.json] [--dirs DIR ...]
#        skill_source.py workspace NAME --run DIR [--path SKILL_DIR | --create PARENT_DIR]
#        skill_source.py apply     --run DIR
#        skill_source.py restore   NAME [--backup RUN_ID]
#        skill_source.py cleanup   --run DIR
# Exit codes: 0 done; 1 not supported (remote skill), name taken/invalid, changed since drafting or verification,
#             or interrupted part-way (run restore); 2 invalid input, symlinks, or not found.
"""Find a skill and decide if the user owns it; snapshot it for drafting; write the verified draft back with a
recoverable backup; undo."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

NAME = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*')
MAX_NAME = 64
IGNORED = {'__pycache__', '.DS_Store', '.git'}  # never snapshotted, hashed, synced or deleted
DATA_PARTS = ('evals', 'tests')
FAIL_AT = 'EVOLVE_SKILLS_FAIL_AT'  # test hook: simulate a crash at a named step


def search_dirs():
    """Skill directories, project-local first. `--dirs` replaces this list."""
    cwd, home = Path.cwd(), Path.home()
    return [cwd / 'skills', cwd / '.claude' / 'skills', cwd / '.agents' / 'skills',
            home / '.agents' / 'skills', home / '.claude' / 'skills', home / '.codex' / 'skills',
            home / '.gemini' / 'skills', home / '.gemini' / 'antigravity-cli' / 'skills']


def default_lock():
    return Path.home() / '.agents' / '.skill-lock.json'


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
    base = Path(base) if os.path.isabs(base) else Path.home() / '.local' / 'share'
    return base / 'evolve-skills' / name


def runs_root():
    return Path(tempfile.gettempdir()).resolve() / 'evolve-skills'


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


# --- trees and hashes (verify.py imports these, so both sides use one definition) ---

def walk(root):
    """(files {rel: Path}, dirs {rel}, links [rel]) under root. Links are reported, never followed."""
    root = Path(root)
    files, dirs, links = {}, set(), []
    if root.is_symlink():
        return files, dirs, ['.']
    if not root.is_dir():
        return files, dirs, links
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        keep = []
        for d in sorted(dirnames):
            if d in IGNORED:
                continue
            rel = (here / d).relative_to(root).as_posix()
            if (here / d).is_symlink():
                links.append(rel)
            else:
                keep.append(d)
                dirs.add(rel)
        dirnames[:] = keep
        for f in sorted(filenames):
            if f in IGNORED:
                continue
            path = here / f
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                links.append(rel)
            else:
                files[rel] = path
    return files, dirs, sorted(links)


def entries(root, prefix=''):
    files, _, links = walk(root)
    out = [(prefix + rel, b'F' + path.read_bytes()) for rel, path in files.items()]
    for rel in links:
        out.append((prefix + rel, b'L' + os.readlink(Path(root) / rel if rel != '.' else root).encode()))
    return out


def digest(items):
    h = hashlib.sha256()
    for key, blob in sorted(items):
        h.update(key.encode() + b'\0' + blob + b'\0')
    return h.hexdigest()


def skill_hash(path):
    return digest(entries(path))


def data_hash(data, meta=None):
    """evals/, tests/ and meta.json of a data dir. `meta` overrides meta.json with a path or bytes."""
    items = [e for part in DATA_PARTS for e in entries(Path(data) / part, f'{part}/')]
    meta = Path(data) / 'meta.json' if meta is None else meta
    if isinstance(meta, bytes):
        items.append(('meta.json', b'F' + meta))
    elif Path(meta).is_file():
        items.append(('meta.json', b'F' + Path(meta).read_bytes()))
    return digest(items)


def draft_hash(draft):
    """What `verify.py changes` approves and `apply` writes: draft/skill plus draft/data."""
    return digest(entries(Path(draft) / 'skill', 'skill/') + entries(Path(draft) / 'data', 'data/'))


def mtime_iso(path):
    files, _, _ = walk(path)
    stamps = [os.stat(p).st_mtime for p in files.values()]
    if not stamps:
        return None
    return datetime.fromtimestamp(max(stamps), timezone.utc).isoformat().replace('+00:00', 'Z')


# --- locating ---

def load_lock(path):
    path = Path(path).expanduser()
    if not path.exists():
        return {}
    try:
        lock = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as error:
        fail(f'cannot read lock file {path}: {error}')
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
        candidate = Path(d).expanduser() / name
        if (candidate / 'SKILL.md').is_file():
            real = candidate.resolve()
            if real not in seen:
                seen.append(real)
    return seen


def valid_name(name):
    return len(name) <= MAX_NAME and NAME.fullmatch(name) is not None


def make_run_dir(name, lock, dirs):
    root = runs_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    run, n = root / f'{name}-{stamp}', 1
    while True:
        try:
            run.mkdir(mode=0o700)
            break
        except FileExistsError:  # also when another locate took the name just now
            n += 1
            run = root / f'{name}-{stamp}-{n}'
    run.chmod(0o700)
    # workspace re-checks ownership against the same lock and directories.
    (run / 'locate.json').write_text(json.dumps({'name': name, 'lock': str(lock), 'dirs': [str(d) for d in dirs]},
                                                indent=2) + '\n')
    return run


def resolve(name, lock, dirs):
    """{entry, origin, path, copies}; origin is the lock's sourceType or 'unrecorded'."""
    entry = lock_entry(lock, name)
    copies = find_copies(name, dirs)
    origin = entry['sourceType'] if entry else 'unrecorded'
    out = {'entry': entry, 'origin': origin, 'path': None, 'copies': copies}
    if origin == 'local':
        path = Path(os.path.expanduser(entry.get('source', ''))).resolve()
        if not (path / 'SKILL.md').is_file():
            fail(f'lock says {name} was installed from {path}, but that directory has no SKILL.md')
        out.update(path=path, copies=[path] + [c for c in copies if c != path])
    elif origin == 'unrecorded':
        if not copies:
            fail(f'skill {name!r} not found in: ' + ', '.join(map(str, dirs)))
        out['path'] = copies[0] if len(copies) == 1 else None
    return out


def cmd_locate(args):
    name, dirs, lock = args.name, args.dirs or search_dirs(), Path(args.lock or default_lock()).expanduser()
    if args.new:
        entry = lock_entry(lock, name)
        copies = find_copies(name, dirs)
        reasons = []
        if not valid_name(name):
            reasons.append(f'name must match {NAME.pattern} and be at most {MAX_NAME} characters')
        if copies:
            reasons.append('a skill with this name already exists: ' + ', '.join(map(str, copies)))
        if entry:
            reasons.append(f"the install lock already records {name!r} (source: {entry.get('source')})")
        if reasons:
            for reason in reasons:
                print(f'error: {reason}', file=sys.stderr)
            emit({'name': name, 'available': False, 'reasons': reasons, 'copies': [str(c) for c in copies]}, 1)
        candidates = [{'path': str(Path(d).expanduser()), 'exists': Path(d).expanduser().is_dir()} for d in dirs]
        emit({'name': name, 'available': True, 'candidates': candidates,
              'run_dir': str(make_run_dir(name, lock, dirs))})
    if not valid_name(name):
        fail(f'invalid skill name {name!r}')
    found = resolve(name, lock, dirs)
    origin, path, copies, entry = found['origin'], found['path'], found['copies'], found['entry']
    if origin not in ('local', 'unrecorded'):
        print(f"error: {name} was installed from {entry.get('source')} ({origin}); refining remote skills is not "
              'supported', file=sys.stderr)
        emit({'name': name, 'owned': False, 'origin': origin, 'source': entry.get('source')}, 1)
    ref_hash = skill_hash(path or copies[0])
    out = {'name': name, 'owned': True, 'origin': origin,
           'source': str(path) if origin == 'local' else None,
           'path': str(path) if path else None,
           'copies': [{'path': str(c), 'same_as_path': skill_hash(c) == ref_hash, 'window_start': mtime_iso(c)}
                      for c in copies],
           'installed_drift': origin == 'local' and any(skill_hash(c) != ref_hash for c in copies[1:]),
           'window_start': entry.get('updatedAt') if origin == 'local' else (mtime_iso(path) if path else None),
           'run_dir': str(make_run_dir(name, lock, dirs))}
    if origin == 'unrecorded':
        print(f'note: {name} has no install record; treating it as the user\'s own skill', file=sys.stderr)
    emit(out)


# --- copying and syncing ---

def copy_tree(src, dst):
    if Path(src).is_dir():
        shutil.copytree(src, dst, symlinks=True, ignore=shutil.ignore_patterns(*IGNORED))
    else:
        Path(dst).mkdir(parents=True)


def set_writable(root, writable):
    """Add owner write (or drop all write bits) without touching execute bits or anything behind a link."""
    def chmod(path):
        mode = os.stat(path, follow_symlinks=False).st_mode
        os.chmod(path, mode | 0o200 if writable else mode & ~0o222)
    for dirpath, _, filenames in os.walk(root, topdown=writable):
        for f in filenames:
            if not (Path(dirpath) / f).is_symlink():
                chmod(Path(dirpath) / f)
        chmod(dirpath)


def plan(src, dst, label=''):
    """Changes that make dst mirror src. src must be a real directory; links on either side are refused."""
    src, dst = Path(src), Path(dst)
    if src.is_symlink() or not src.is_dir():
        fail(f'{src} is missing or not a directory; nothing was written')
    sf, sd, sl = walk(src)
    df, dd, dl = walk(dst)
    if sl or dl:
        fail('symbolic links are not synced; remove them first: ' +
             ', '.join([str(src / r) for r in sl] + [str(dst / r) for r in dl]))
    # A directory that must become a file would have to lose excluded content (caches, .git) the backup never holds.
    blocked = [str(dst / r) for r in sf if r in dd and holds_excluded(dst / r)]
    if blocked:
        fail('these directories would become files but still hold __pycache__, .DS_Store or .git, which are never '
             'backed up; remove those first. Nothing was written: ' + ', '.join(blocked))
    return {'src': src, 'dst': dst, 'label': label,
            'deletes': sorted(r for r in df if r not in sf),
            'rmdirs': sorted((d for d in dd if d not in sd), key=lambda d: -d.count('/')),
            'mkdirs': sorted((d for d in sd if d not in dd), key=lambda d: d.count('/')),
            'writes': [(r, 'modified' if r in df else 'added') for r in sorted(sf)
                       if r not in df or df[r].read_bytes() != sf[r].read_bytes()]}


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
        if os.path.lexists(dst / rel):
            os.unlink(dst / rel)
    for rel in p['rmdirs']:
        try:
            (dst / rel).rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            if (src / rel).is_file():  # plan() refuses this case up front; anything else is a real failure
                raise
            # Only excluded content (caches, .git) is left: keep the directory and leave those files alone.
    dst.mkdir(parents=True, exist_ok=True)
    for rel in p['mkdirs']:
        (dst / rel).mkdir(parents=True, exist_ok=True)
    for rel, _ in p['writes']:
        path = dst / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        shutil.copy2(src / rel, path)


# --- workspace / apply / restore / cleanup ---

def load_json(path, what):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as error:
        fail(f'cannot read {what} {path}: {error}')


def write_atomic(path, data):
    """Write via a temp file and os.replace; never write through a symlink."""
    path = Path(path)
    if path.is_symlink():
        fail(f'{path} is a symbolic link; refusing to write through it')
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode())
    os.replace(tmp, path)


def save_state(path, state):
    write_atomic(path, json.dumps(state, indent=2) + '\n')


def refuse_data_links(data):
    for path in (data, data / 'backups', data / 'meta.json'):
        if path.is_symlink():
            fail(f'{path} is a symbolic link; refusing to read or write through it')


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def cmd_workspace(args):
    name = args.name
    if not valid_name(name):
        fail(f'invalid skill name {name!r}')
    run = Path(args.run).resolve()
    if (run / 'workspace.json').exists():
        fail(f'{run} already has a workspace; start a new run with locate', 1)
    lock, dirs = default_lock(), search_dirs()
    if (run / 'locate.json').exists():
        ctx = load_json(run / 'locate.json', 'locate record')
        if ctx.get('name') != name:
            fail(f"{run} was created by locate for {ctx.get('name')!r}, not {name!r}")
        lock, dirs = Path(ctx['lock']), [Path(d) for d in ctx['dirs']]
    entry = lock_entry(lock, name)
    if entry and entry['sourceType'] != 'local':
        fail(f"{name} was installed from {entry.get('source')} ({entry.get('sourceType')}); refining remote skills "
             'is not supported', 1)
    if args.create:
        taken = find_copies(name, dirs)
        if taken or entry:
            fail(f'{name} already exists: ' + ', '.join(map(str, taken or [entry.get('source')])), 1)
        target = Path(args.create).expanduser().resolve() / name
        if os.path.lexists(target):
            fail(f'{target} already exists', 1)
    else:
        found = resolve(name, lock, dirs)
        if args.path:
            target = Path(args.path).expanduser().resolve()
            if target not in found['copies']:
                fail(f'{target} is not a copy of {name} that locate found: ' + ', '.join(map(str, found['copies'])))
        elif found['path'] is None:
            fail(f"{name} has {len(found['copies'])} copies; pass --path with the one to edit: "
                 + ', '.join(map(str, found['copies'])))
        else:
            target = found['path']
    data = data_dir(name)
    links = [str(target / r) for r in walk(target)[2]] if not args.create else []
    links += [str(data / part / r) for part in DATA_PARTS for r in walk(data / part)[2]]
    if (data / 'meta.json').is_symlink():
        links.append(str(data / 'meta.json'))
    if links:
        fail('symbolic links inside the skill or its data are not supported (they could redirect writes outside '
             'it): ' + ', '.join(links))
    warnings = []
    if (data / 'meta.json').is_file():
        try:
            old = json.loads((data / 'meta.json').read_text(encoding='utf-8')).get('path')
        except (OSError, json.JSONDecodeError, AttributeError):
            old = None
        if old and old != str(target):
            warnings.append(f'the saved evals and tests in {data} belonged to {old}, not {target}; '
                            'ask the user before reusing them')
    run.mkdir(parents=True, exist_ok=True, mode=0o700)
    base, draft = run / 'base', run / 'draft'
    # Snapshot once into base, hash base, and derive the draft from base, so draft and baseline always agree.
    if args.create:
        (base / 'skill').mkdir(parents=True)
    else:
        copy_tree(target, base / 'skill')
    for part in DATA_PARTS:
        copy_tree(data / part, base / 'data' / part)
    if (data / 'meta.json').is_file():
        shutil.copy2(data / 'meta.json', base / 'meta.json')
    copy_tree(base / 'skill', draft / 'skill')
    copy_tree(base / 'data', draft / 'data')
    ws = {'skill': name, 'mode': 'create' if args.create else 'refine', 'target': str(target),
          'base': str(base), 'draft': str(draft), 'data': str(data),
          'target_hash': skill_hash(base / 'skill'), 'data_hash': data_hash(base / 'data', base / 'meta.json')}
    set_writable(base, False)
    (run / 'workspace.json').write_text(json.dumps(ws, indent=2) + '\n', encoding='utf-8')
    for warning in warnings:
        print(f'warning: {warning}', file=sys.stderr)
    emit({**ws, 'warnings': warnings})


def in_git(path):
    try:
        result = subprocess.run(['git', '-C', str(path), 'rev-parse', '--is-inside-work-tree'], capture_output=True,
                                text=True)
    except FileNotFoundError:
        return False
    return result.returncode == 0 and result.stdout.strip() == 'true'


def restore_command(name, run_id):
    return shlex.join(['python3', str(Path(__file__).resolve()), 'restore', name, '--backup', run_id])


def cmd_apply(args):
    run = Path(args.run).resolve()
    ws = load_json(run / 'workspace.json', 'workspace')
    target, data, draft = Path(ws['target']), Path(ws['data']), Path(ws['draft'])
    create = ws['mode'] == 'create'
    refuse_data_links(data)
    for part in ('skill', 'data', *(f'data/{p}' for p in DATA_PARTS)):
        if (draft / part).is_symlink() or not (draft / part).is_dir():
            fail(f'{draft / part} is missing or not a directory; nothing was written')
    # Read the draft once: copy it to staged/, check staged against the approval, and write only from staged.
    staged = run / 'staged'
    if staged.exists():
        set_writable(staged, True)
        shutil.rmtree(staged)
    for part in ('skill', 'data'):
        copy_tree(draft / part, staged / part)
    verified = load_json(run / 'verified.json', 'verification record') if (run / 'verified.json').exists() else {}
    if verified.get('draft_hash') != draft_hash(staged):
        fail('the draft was not verified, or changed after it was verified; re-run verify.py changes and show the '
             'user the new result before applying', 1)
    backup = data / 'backups' / run.name
    state_path = backup / 'state.json'
    if state_path.exists():
        status = load_json(state_path, 'state').get('status')
        if status in ('pending', 'restoring'):
            fail(f'run {run.name} stopped part-way earlier; run `{restore_command(ws["skill"], run.name)}` first', 1)
        fail(f'run {run.name} was already applied ({status}); start a new run', 1)
    if backup.exists():
        shutil.rmtree(backup)  # an incomplete backup from a crash before any write: nothing to recover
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
    plans = [plan(staged / 'skill', target)] + [plan(staged / 'data' / p, data / p, f'<data>/{p}/')
                                                 for p in DATA_PARTS]
    meta = (json.dumps({'name': ws['skill'], 'path': str(target), 'updated_at': now()}, indent=2) + '\n').encode()
    # Full backup and a pending state go to disk before the first write, so restore always has what it needs.
    backup.mkdir(parents=True)
    if not create:
        copy_tree(target, backup / 'skill')
    for part in DATA_PARTS:
        if (data / part).is_dir():
            copy_tree(data / part, backup / 'data' / part)
    if (data / 'meta.json').is_file():
        shutil.copy2(data / 'meta.json', backup / 'meta.json')
    state = {'status': 'pending', 'run_id': run.name, 'skill': ws['skill'], 'mode': ws['mode'], 'created': create,
             'target': str(target), 'data': str(data), 'started_at': now(),
             'pre': {'target': ws['target_hash'], 'data': ws['data_hash']},
             'post_expected': {'target': skill_hash(staged / 'skill'), 'data': data_hash(staged / 'data', meta)},
             'written': [], 'post_files': {}}
    save_state(state_path, state)
    # ponytail: no lock between the hash check and the writes; an edit landing in that window (milliseconds) is
    # overwritten and is not in the backup. Add an flock on <data> if concurrent editors matter.
    try:
        if create:
            target.parent.mkdir(parents=True, exist_ok=True)
            fault('apply:mkdir')
            try:
                os.mkdir(target)  # atomic: fails if someone created it after the check above
            except FileExistsError:
                shutil.rmtree(backup)
                fail(f'{target} appeared while applying; nothing was written', 1)
        # Recorded only once the target is ours. post_files holds the content hash of every file apply writes,
        # so a create restore deletes a file only if it still holds exactly that content.
        state['written'] = [r for r, _ in plans[0]['writes']]
        state['post_files'] = {r: file_sha(staged / 'skill' / r) for r in state['written']}
        save_state(state_path, state)
        fault('apply:skill')
        execute(plans[0])
        fault('apply:data')
        for p in plans[1:]:
            execute(p)
        write_atomic(data / 'meta.json', meta)
    except OSError as error:
        fail(f'apply stopped part-way ({error}); the backup is complete. Run `{restore_command(ws["skill"], run.name)}`'
             ' to put everything back', 1)
    post = {'target': skill_hash(target), 'data': data_hash(data)}
    state.update(status='applied', applied_at=now(), post=post)
    save_state(state_path, state)
    out = {'changed': [c for p in plans for c in changes(p)], 'backup': str(backup),
           'restore': restore_command(ws['skill'], run.name)}
    if in_git(target):
        out['note'] = f'{target} is in a git repository; the changes are not committed.'
    if post != state['post_expected']:
        print('error: the written files differ from the verified draft; inspect them or run restore', file=sys.stderr)
        emit(out, 1)
    emit(out)


def pick_backup(backups, run_id):
    if run_id:
        backup = backups / run_id
        if not (backup / 'state.json').is_file():
            fail(f'no backup at {backup}')
        return backup
    pending = []
    for b in backups.iterdir() if backups.is_dir() else []:
        try:
            state = json.loads((b / 'state.json').read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if state.get('status') in ('pending', 'applied', 'restoring'):
            pending.append((state.get('started_at', ''), b))
    if not pending:
        fail(f'no backup to restore in {backups}')
    return max(pending)[1]


def cmd_restore(args):
    if not valid_name(args.name):
        fail(f'invalid skill name {args.name!r}')
    data = data_dir(args.name)
    backup = pick_backup(data / 'backups', args.backup)
    state_path = backup / 'state.json'
    state = load_json(state_path, 'state')
    status, target = state.get('status'), Path(state['target'])
    refuse_data_links(data)
    if target.is_symlink():
        fail(f'{target} is now a symlink; refusing to restore through it')
    if status == 'restored':
        fail(f'run {backup.name} was already restored', 1)
    if status == 'applied':
        # create skips the whole-tree check: it removes files one by one, only if they still match post_files.
        now_t, now_d = skill_hash(target), data_hash(data)
        post = state.get('post') or state['post_expected']
        if (not state['created'] and now_t not in (state['pre']['target'], post['target'])) or \
                now_d not in (state['pre']['data'], post['data']):
            fail(f'{target} or {data} changed after run {backup.name} was applied; restoring would overwrite those '
                 f'changes. Compare them with the backup in {backup}', 1)
    elif status not in ('pending', 'restoring'):
        fail(f'unknown state {status!r} in {state_path}')
    # ponytail: pending/restoring skip the content check so an interrupted run can always be finished; a refine
    # file the user edits between two restore attempts is overwritten by the backup. Known limit, see the spec.
    if not state['created'] and (not (backup / 'skill').is_dir() or (backup / 'skill').is_symlink()):
        fail(f'{backup / "skill"} is missing; cannot restore the skill directory')
    plans = [] if state['created'] else [plan(backup / 'skill', target)]
    for part in DATA_PARTS:
        if (backup / 'data' / part).is_dir():
            plans.append(plan(backup / 'data' / part, data / part))
    state['status'] = 'restoring'
    save_state(state_path, state)
    kept = []
    try:
        fault('restore:skill')
        if state['created']:
            # Remove a file only if it still holds exactly what apply wrote; edited or new files stay.
            # Never look through a symlink: one anywhere on the path could point outside the skill.
            for rel, sha in sorted(state.get('post_files', {}).items()):
                path = target / rel
                linked = any((target / p).is_symlink() for p in Path(rel).parents if str(p) != '.')
                if not linked and path.is_file() and not path.is_symlink() and file_sha(path) == sha:
                    path.unlink()
                elif os.path.lexists(path):
                    kept.append(rel)
            parents = {p for rel in state.get('post_files', {}) for p in Path(rel).parents if str(p) != '.'}
            for rel in sorted(parents, key=lambda p: -len(p.parts)) + [Path('.')]:
                try:
                    (target / rel).rmdir()
                except OSError:
                    pass
        else:
            execute(plans.pop(0))
        fault('restore:data')
        for p in plans:
            execute(p)
        for part in DATA_PARTS:
            if not (backup / 'data' / part).is_dir() and (data / part).exists():
                shutil.rmtree(data / part)
        if (backup / 'meta.json').is_file():
            write_atomic(data / 'meta.json', (backup / 'meta.json').read_bytes())
        elif os.path.lexists(data / 'meta.json'):
            (data / 'meta.json').unlink()
    except OSError as error:
        fail(f'restore stopped part-way ({error}); run the same restore command again', 1)
    state.update(status='restored', restored_at=now())
    save_state(state_path, state)
    out = {'restored': backup.name, 'target': str(target), 'kept': kept,
           'removed_target': state['created'] and not target.exists()}
    if state['created'] and target.exists():
        out['note'] = f'{target} kept: it holds files edited or added after apply'
    emit(out)


def cmd_cleanup(args):
    run = Path(args.run).resolve()
    if run.parent != runs_root() or not run.is_dir():
        fail(f'{run} is not a run directory under {runs_root()}; refusing to delete it')
    set_writable(run, True)
    shutil.rmtree(run)
    emit({'removed': str(run)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('locate')
    p.add_argument('name')
    p.add_argument('--new', action='store_true', help='check a name for a new skill')
    p.add_argument('--lock')
    p.add_argument('--dirs', nargs='+')
    p = sub.add_parser('workspace')
    p.add_argument('name')
    p.add_argument('--run', required=True)
    group = p.add_mutually_exclusive_group()
    group.add_argument('--path')
    group.add_argument('--create', metavar='PARENT_DIR')
    p = sub.add_parser('apply')
    p.add_argument('--run', required=True)
    p = sub.add_parser('restore')
    p.add_argument('name')
    p.add_argument('--backup', metavar='RUN_ID')
    p = sub.add_parser('cleanup')
    p.add_argument('--run', required=True)
    args = parser.parse_args()
    {'locate': cmd_locate, 'workspace': cmd_workspace, 'apply': cmd_apply, 'restore': cmd_restore,
     'cleanup': cmd_cleanup}[args.cmd](args)


if __name__ == '__main__':
    main()
