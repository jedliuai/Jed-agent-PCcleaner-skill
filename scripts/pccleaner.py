#!/usr/bin/env python3
"""Find big files, let a person judge them on a local web page, then act on the choices.

scan -> build -> (person chooses) -> check -> stage -> restore | purge, and archive.
Windows, Python 3.9+, standard library only. ffmpeg is optional (thumbnails).
"""
import argparse, base64, hashlib, json, os, re, shutil, stat, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LINK = 0x400                # reparse point: junction, symlink, mounted cloud folder
CLOUD = 0x1000 | 0x40000 | 0x400000   # offline, recall-on-open, recall-on-data-access
GB, MB = 1 << 30, 1 << 20
VIDEO = {'.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v', '.wmv', '.flv', '.ts'}
IMAGE = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif'}
HERE = Path(__file__).resolve().parent


def die(msg):
    sys.exit('ERROR: ' + msg)


def ext(p):
    """Extended-length form, so paths over 260 characters work."""
    p = os.path.abspath(p)
    if os.name != 'nt' or p.startswith('\\\\?\\'):
        return p
    return '\\\\?\\UNC\\' + p[2:] if p.startswith('\\\\') else '\\\\?\\' + p


def norm(p):
    return os.path.normcase(os.path.abspath(p)).rstrip('\\/')


def inside(child, parent):
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p + os.sep)


def attrs(st):
    return getattr(st, 'st_file_attributes', 0)


def save(path, data):
    tmp = str(path) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load(path):
    try:
        with open(path, encoding='utf-8-sig') as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        die(f'cannot read {path}: {e}')


def free(drive):
    return shutil.disk_usage(drive + '\\').free


def drive_of(p):
    return os.path.splitdrive(os.path.abspath(p))[0].upper()


# ---------------------------------------------------------------- safety

def blocked(path):
    """Reason this path must never be moved or deleted, or None."""
    env = os.environ.get
    home = os.path.expanduser('~')
    p = os.path.abspath(path)
    if not os.path.splitdrive(p)[0] or p.startswith('\\\\'):
        return 'network or unusual path'
    if norm(p) == norm(drive_of(p) + '\\'):
        return 'drive root'
    parts = [x.lower() for x in Path(p).parts]
    for bad in ('$recycle.bin', 'system volume information', '.ssh', '.gnupg'):
        if bad in parts:
            return 'system or credential folder'
    if parts[-1] in ('pagefile.sys', 'hiberfil.sys', 'swapfile.sys', 'bootmgr'):
        return 'Windows system file'
    if inside(p, env('SystemRoot', 'C:\\Windows')):
        return 'inside the Windows folder'
    keep = [env('SystemRoot'), env('ProgramFiles'), env('ProgramFiles(x86)'), env('ProgramData'),
            env('APPDATA'), env('LOCALAPPDATA'), home, os.path.join(home, '.ssh')]
    keep += [os.path.join(home, x) for x in
             ('AppData\\LocalLow', 'Desktop', 'Documents', 'Downloads', 'Pictures', 'Videos', 'Music')]
    keep.append(str(HERE))
    for k in filter(None, keep):
        if inside(k, p):
            return f'is or contains {k}'
    if norm(os.path.realpath(p)) != norm(p):
        return 'goes through a link; use the real path ' + os.path.realpath(p)
    return None


def measure(path):
    """Size, file count, newest mtime, links, cloud files, unreadable entries. Never follows links."""
    r = dict(size=0, n=0, mtime=0, links=0, cloud=0, errors=0)

    def one(st):
        if attrs(st) & CLOUD:
            r['cloud'] += 1
        elif attrs(st) & LINK:
            r['links'] += 1
        else:
            r['size'] += st.st_size
            r['n'] += 1
            r['mtime'] = max(r['mtime'], int(st.st_mtime))
    try:
        st = os.lstat(ext(path))
    except OSError:
        r['errors'] = 1
        return r
    if not stat.S_ISDIR(st.st_mode) or attrs(st) & LINK:
        one(st)
        return r
    todo = [ext(path)]
    while todo:
        try:
            with os.scandir(todo.pop()) as it:
                entries = list(it)
        except OSError:
            r['errors'] += 1
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                r['errors'] += 1
                continue
            if stat.S_ISDIR(st.st_mode) and not attrs(st) & (LINK | CLOUD):
                todo.append(e.path)
            else:
                one(st)
    return r


def total(paths):
    out = dict(size=0, n=0, mtime=0, links=0, cloud=0, errors=0)
    for p in paths:
        m = measure(p)
        for k in out:
            out[k] = max(out[k], m[k]) if k == 'mtime' else out[k] + m[k]
    return out


# ---------------------------------------------------------------- scan

def cmd_scan(a):
    dirs, files, denied, skipped = [], [], [], [0]
    min_f, min_d = a.min_file_mb * MB, a.min_dir_mb * MB

    def walk(p):
        size = n = mt = 0
        try:
            with os.scandir(p) as it:
                entries = list(it)
        except OSError:
            denied.append(p)
            return 0, 0, 0
        for e in entries:
            try:
                s = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if attrs(s) & (LINK | CLOUD):
                skipped[0] += 1
            elif stat.S_ISDIR(s.st_mode):
                x, y, z = walk(e.path)
                size += x; n += y; mt = max(mt, z)
            else:
                size += s.st_size; n += 1; mt = max(mt, int(s.st_mtime))
                if s.st_size >= min_f:
                    files.append(dict(path=e.path, size=s.st_size, mtime=int(s.st_mtime)))
        if size >= min_d:
            dirs.append(dict(path=p, size=size, n=n, mtime=mt))
        return size, n, mt

    roots = []
    for r in a.roots:
        r = os.path.abspath(r + '\\' if re.fullmatch(r'[A-Za-z]:', r) else r)
        if not os.path.isdir(r):
            die('not a folder: ' + r)
        roots.append(r)
    sys.setrecursionlimit(20000)
    threading.stack_size(128 * MB)
    t = time.time()
    with ThreadPoolExecutor(max(1, min(4, len(roots)))) as ex:
        sums = list(ex.map(walk, roots))
    dirs.sort(key=lambda x: -x['size'])
    files.sort(key=lambda x: -x['size'])
    save(a.out, dict(roots=roots, scanned=time.strftime('%Y-%m-%d %H:%M'), dirs=dirs, files=files,
                     denied=denied, skipped_links=skipped[0]))
    for r, s in zip(roots, sums):
        print(f'{r}  {s[0]/GB:.1f} GB in {s[1]:,} files')
    print(f'{len(dirs)} big folders, {len(files)} big files, {len(denied)} folders not readable, '
          f'{skipped[0]} links or cloud files skipped, {time.time()-t:.0f}s -> {a.out}')
    print('\nLargest folders (parents include their children, do not add them up):')
    for d in dirs[:a.top]:
        print(f"{d['size']/GB:8.1f} GB  {time.strftime('%Y-%m-%d', time.localtime(d['mtime']))}  {d['path']}")
    print('\nLargest files:')
    for d in files[:a.top]:
        print(f"{d['size']/GB:8.1f} GB  {time.strftime('%Y-%m-%d', time.localtime(d['mtime']))}  {d['path']}")


# ---------------------------------------------------------------- build

def pick_media(paths, limit=3):
    """Largest videos and images in an item, videos first."""
    found = []
    for p in paths:
        if os.path.isfile(p):
            found.append((os.path.getsize(p), p))
            continue
        for r, dd, ff in os.walk(p):
            dd[:] = [d for d in dd if not attrs(os.lstat(os.path.join(r, d))) & (LINK | CLOUD)]
            for f in ff:
                q = os.path.join(r, f)
                if os.path.splitext(f)[1].lower() in VIDEO | IMAGE:
                    try:
                        s = os.lstat(q)
                    except OSError:
                        continue
                    if not attrs(s) & (LINK | CLOUD):
                        found.append((s.st_size, q))
    found = [x for x in found if os.path.splitext(x[1])[1].lower() in VIDEO | IMAGE]
    found.sort(key=lambda x: (os.path.splitext(x[1])[1].lower() not in VIDEO, -x[0]))
    if len(found) == 1 and os.path.splitext(found[0][1])[1].lower() in VIDEO:
        return [(found[0][1], t) for t in (0.1, 0.45, 0.8)]
    return [(p, 0.3) for _, p in found[:limit]]


def thumb(job):
    path, at = job
    args = ['-i', path]
    try:
        if os.path.splitext(path)[1].lower() in VIDEO and shutil.which('ffprobe'):
            d = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of',
                                'csv=p=0', path], capture_output=True, text=True, timeout=20).stdout.strip()
            args = ['-ss', f'{float(d) * at:.2f}'] + args
        r = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', *args, '-frames:v', '1', '-vf',
                            'scale=640:480:force_original_aspect_ratio=decrease', '-q:v', '6',
                            '-f', 'image2pipe', '-c:v', 'mjpeg', '-'], capture_output=True, timeout=40)
        return 'data:image/jpeg;base64,' + base64.b64encode(r.stdout).decode() if r.stdout else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def cmd_build(a):
    plan = load(a.plan)
    src = plan.get('items') if isinstance(plan, dict) else None
    if not src:
        die('the plan needs an "items" list')
    out, problems = [], []
    for i, x in enumerate(src, 1):
        name = x.get('title') or f'item {i}'
        lack = [k for k in ('group', 'title', 'paths', 'what', 'consequence', 'recover', 'lean') if k not in x]
        if lack:
            problems.append(f'{name}: missing {", ".join(lack)}')
            continue
        if x['lean'] not in ('delete', 'ask', 'keep') or x['recover'] not in ('easy', 'effort', 'never'):
            problems.append(f'{name}: lean must be delete/ask/keep, recover must be easy/effort/never')
        paths = [os.path.abspath(p) for p in ([x['paths']] if isinstance(x['paths'], str) else x['paths'])]
        if not paths or len({drive_of(p) for p in paths}) != 1:
            problems.append(f'{name}: paths must be on one drive; split it into one item per drive')
            continue
        for p in paths:
            why = 'does not exist' if not os.path.lexists(ext(p)) else blocked(p)
            if why:
                problems.append(f'{name}: {p}: {why}')
        clean = {k: re.sub(r'\s+', ' ', str(x[k])).strip() for k in ('group', 'title', 'what', 'consequence')}
        out.append(dict(clean, id=hashlib.sha256('\n'.join(sorted(map(norm, paths))).encode()).hexdigest()[:8],
                        paths=paths, recover=x['recover'], lean=x['lean'], thumbs=x.get('thumbs', True)))
    flat = sorted((norm(p), x['title']) for x in out for p in x['paths'])
    for i, (p, t) in enumerate(flat):
        for q, u in flat[i + 1:]:
            if q == p or q.startswith(p + os.sep):
                problems.append(f'overlap, would be counted twice: "{t}" contains "{u}" ({q})')
    if problems:
        die('fix the plan first:\n  ' + '\n  '.join(problems))
    with ThreadPoolExecutor(8) as ex:
        for x, m in zip(out, ex.map(lambda x: total(x['paths']), out)):
            x.update(m, drive=drive_of(x['paths'][0]))
    run = hashlib.sha256((json.dumps(out, sort_keys=True) + str(time.time_ns())).encode()).hexdigest()[:10]
    folder = Path(a.out)
    if (folder / 'items.json').exists():
        die(f'{folder} already holds a report; use a new folder')
    if a.archive and not os.path.isdir(os.path.splitdrive(os.path.abspath(a.archive))[0] + '\\'):
        die('archive drive not found: ' + a.archive)
    folder.mkdir(parents=True, exist_ok=True)
    drives = sorted({x['drive'] for x in out} | ({drive_of(a.archive)} if a.archive else set()))
    rep = dict(run=run, lang=a.lang, made=time.strftime('%Y-%m-%d %H:%M'),
               archive=os.path.abspath(a.archive) if a.archive else None,
               free={d: free(d) for d in drives}, items=out)
    save(folder / 'items.json', rep)
    if not a.no_thumbs and shutil.which('ffmpeg'):
        jobs = [(x, j) for x in out if x['thumbs'] for j in pick_media(x['paths'])]
        pics = {}
        with ThreadPoolExecutor(6) as ex:
            for (x, _), pic in zip(jobs, ex.map(thumb, [j for _, j in jobs])):
                if pic:
                    pics.setdefault(x['id'], []).append(pic)
    else:
        pics = {}
    page = dict(rep, items=[dict(x, img=pics.get(x['id'], [])) for x in out])
    data = json.dumps(page, ensure_ascii=False).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    html = (HERE / 'review_template.html').read_text(encoding='utf-8')
    (folder / 'review.html').write_text(html.replace('"__DATA__"', data), encoding='utf-8')
    print(f'{len(out)} items, {sum(x["size"] for x in out)/GB:.1f} GB, {sum(map(len, pics.values()))} thumbnails')
    for x in out:
        if x['links'] or x['cloud'] or x['errors']:
            print(f"note: {x['title']}: {x['links']} links, {x['cloud']} cloud files, {x['errors']} unreadable")
    print('page: ' + str((folder / 'review.html').resolve()))


# ---------------------------------------------------------------- selection

def selection(a):
    """Parse the text copied from the page. Returns (report, {'DELETE': [...], 'ARCHIVE': [...], 'KEEP': [...]})."""
    rep = load(Path(a.report) / 'items.json')
    try:
        text = Path(a.selection).read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError) as e:
        die(f'cannot read the selection: {e}')
    m = re.search(r'^PCcleaner run ([0-9a-f]{10})', text, re.M)
    if not m or m[1] != rep['run']:
        die('this selection was not made on this report')
    by = {x['id']: x for x in rep['items']}
    sel, now, seen = dict(DELETE=[], ARCHIVE=[], KEEP=[]), None, set()
    for line in text.splitlines():
        h = re.match(r'\[(DELETE|ARCHIVE|KEEP)\]', line)
        r = re.match(r'([0-9a-f]{8})(\s|$)', line)
        if h:
            now = h[1]
        elif r:
            if now is None or r[1] not in by or r[1] in seen:
                die('bad line in selection: ' + line)
            seen.add(r[1])
            sel[now].append(by[r[1]])
    return rep, sel


def changed(x):
    """Why this item no longer matches what the person saw, or None."""
    for p in x['paths']:
        if not os.path.lexists(ext(p)):
            return 'missing: ' + p
        why = blocked(p)
        if why:
            return f'{p}: {why}'
    m = total(x['paths'])
    diff = [f'{k} {x[k]} -> {m[k]}' for k in ('size', 'n', 'mtime', 'links', 'cloud', 'errors') if m[k] != x[k]]
    return 'changed since the page was made: ' + ', '.join(diff) if diff else None


def verified(items):
    with ThreadPoolExecutor(8) as ex:
        res = list(zip(items, ex.map(changed, items)))
    for x, why in res:
        if why:
            print(f"SKIP {x['id']} {x['title']}: {why}")
    return [x for x, why in res if not why], sum(1 for _, w in res if w)


def cmd_check(a):
    _, sel = selection(a)
    bad = 0
    for k, items in sel.items():
        print(f"{k}: {len(items)} items, {sum(x['size'] for x in items)/GB:.2f} GB")
        if k != 'KEEP':
            bad += verified(items)[1]
    print('all chosen items are unchanged' if not bad else f'{bad} items will be skipped')
    return bool(bad)


# ---------------------------------------------------------------- stage, restore, purge

def staging(drive, run):
    home = os.path.expanduser('~')
    base = home if drive_of(home) == drive else drive + '\\'
    return os.path.join(base, '_PCcleaner', 'staged', run)


def manifest(a):
    f = Path(a.report) / 'staged.json'
    return f, load(f) if f.exists() else dict(run=load(Path(a.report) / 'items.json')['run'], entries=[])


def cmd_stage(a):
    rep, sel = selection(a)
    f, man = manifest(a)
    items, bad = verified(sel['DELETE'])
    size = 0
    for x in items:
        ok = True
        for p in x['paths']:
            dst = os.path.join(staging(x['drive'], rep['run']), os.path.splitdrive(p)[1].lstrip('\\'))
            e = dict(id=x['id'], title=x['title'], src=p, dst=dst, state='moving')
            try:
                if os.path.lexists(ext(dst)):
                    raise OSError('staging target already exists')
                os.makedirs(ext(os.path.dirname(dst)), exist_ok=True)
                man['entries'].append(e)
                save(f, man)             # written first, so an interrupted run can still be restored
                os.rename(ext(p), ext(dst))
                e['state'] = 'staged'
            except OSError as err:
                if e in man['entries']:
                    man['entries'].remove(e)
                print(f"FAIL {x['title']}: {p}: {err.strerror or err}")
                bad += 1
                ok = False
            save(f, man)
        size += x['size'] if ok else 0
    print(f'staged {size/GB:.2f} GB. Nothing is deleted yet and no space is freed yet. Failed or skipped: {bad}')
    return bool(bad)


def cmd_restore(a):
    f, man = manifest(a)
    known = {e['id'] for e in man['entries']}
    if set(a.id or []) - known:
        die('not in the staging list: ' + ', '.join(sorted(set(a.id) - known)))
    done = bad = 0
    for e in man['entries']:
        if e['state'] in ('restored', 'purged') or (a.id and e['id'] not in a.id):
            continue
        try:
            if os.path.lexists(ext(e['src'])):
                if os.path.lexists(ext(e['dst'])):
                    raise OSError('something new is at the original path')
            else:
                os.makedirs(ext(os.path.dirname(e['src'])), exist_ok=True)
                os.rename(ext(e['dst']), ext(e['src']))
            e['state'] = 'restored'
            done += 1
        except OSError as err:
            print(f"FAIL {e['src']}: {err.strerror or err}")
            bad += 1
        save(f, man)
    print(f'restored {done}, failed {bad}')
    return bool(bad)


def remove(path):
    """Delete one staged file or tree. Links are removed, never followed."""
    def retry(fn, p, _):
        os.chmod(p, stat.S_IWRITE)
        fn(p)
    p = ext(path)
    st = os.lstat(p)
    if attrs(st) & LINK:
        os.rmdir(p) if stat.S_ISDIR(st.st_mode) or attrs(st) & 0x10 else os.unlink(p)
    elif stat.S_ISDIR(st.st_mode):
        shutil.rmtree(p, **{'onexc' if sys.version_info >= (3, 12) else 'onerror': retry})
    else:
        os.chmod(p, stat.S_IWRITE)
        os.unlink(p)


def cmd_purge(a):
    f, man = manifest(a)
    if a.confirm != man['run']:
        die(f"purging cannot be undone. After the person agrees, pass --confirm {man['run']}")
    todo = [e for e in man['entries'] if e['state'] in ('moving', 'staged')]
    drives = sorted({drive_of(e['dst']) for e in todo})
    before, bad = {d: free(d) for d in drives}, 0
    for e in todo:
        root = staging(drive_of(e['dst']), man['run'])
        try:
            if not inside(e['dst'], root) or norm(e['dst']) == norm(root) \
                    or norm(os.path.realpath(root)) != norm(root):
                raise OSError('not inside the staging folder')
            remove(e['dst'])
            e['state'] = 'purged'
        except OSError as err:
            print(f"FAIL {e['dst']}: {err.strerror or err}")
            bad += 1
        save(f, man)
    for d in drives:
        root = staging(d, man['run'])
        if os.path.isdir(root):       # only empty folders are left; rmdir refuses anything else
            for r, _, _ in os.walk(ext(root), topdown=False):
                try:
                    os.rmdir(r)
                except OSError:
                    pass
        print(f'{d} free {before[d]/GB:.2f} -> {free(d)/GB:.2f} GB')
    print(f'purged {len(todo)-bad} paths, failed {bad}')
    return bool(bad)


# ---------------------------------------------------------------- archive

def digest(p):
    h = hashlib.blake2b()
    with open(ext(p), 'rb', buffering=0) as f:
        while True:
            b = f.read(8 * MB)
            if not b:
                return h.digest()
            h.update(b)


def cmd_archive(a):
    rep, sel = selection(a)
    if not rep['archive']:
        die('this report was built without --archive')
    items, bad = verified(sel['ARCHIVE'])
    root, log = rep['archive'], Path(a.report) / 'archived.json'
    done = load(log) if log.exists() else []
    need = sum(x['size'] for x in items)
    if need + GB > free(drive_of(root)):
        die(f'archive drive needs {need/GB:.1f} GB plus 1 GB spare')
    for x in items:
        if x['links'] or x['cloud'] or x['errors']:
            print(f"SKIP {x['title']}: has links, cloud files or unreadable files; move it by hand")
            bad += 1
            continue
        if x['drive'] == drive_of(root):
            print(f"SKIP {x['title']}: already on the archive drive")
            bad += 1
            continue
        files, folders = [], []
        for p in x['paths']:
            if os.path.isdir(ext(p)):
                for r, _, ff in os.walk(ext(p)):
                    folders.append(r)
                    files += [os.path.join(r, f) for f in ff]
            else:
                files.append(ext(p))

        def target(p):
            q = p[4:] if p.startswith('\\\\?\\') else p
            return os.path.join(root, q[0].upper(), q[3:])

        def copy(p):
            d = target(p)
            s = os.lstat(p)
            if os.path.lexists(ext(d)):
                return None if os.path.getsize(ext(d)) == s.st_size and digest(d) == digest(p) else 'different file already there'
            os.makedirs(ext(os.path.dirname(d)), exist_ok=True)
            part = d + '.pccleaner-part'  # an interrupted copy never looks like a finished one
            shutil.copy2(p, ext(part))
            if digest(p) != digest(part):
                os.unlink(ext(part))
                return 'copy does not match'
            os.replace(ext(part), ext(d))
        errs = []
        for p in files:
            try:
                why = copy(p)
            except OSError as err:
                why = err.strerror or str(err)
            if why:
                errs.append(f'{p}: {why}')
        for d in folders:
            os.makedirs(ext(target(d)), exist_ok=True)
        if not errs:
            why = changed(x)
            if why:
                errs.append(why)
        if errs:
            print(f"FAIL {x['title']}: originals kept. " + '; '.join(errs[:3]))
            bad += 1
            continue
        try:                          # every file was verified; now remove exactly those files
            for p in files:
                os.chmod(p, stat.S_IWRITE)
                os.unlink(p)
            for d in sorted(folders, key=len, reverse=True):
                os.rmdir(d)
        except OSError as err:
            print(f"FAIL {x['title']}: copied and verified, but an original could not be removed: {err}")
            bad += 1
            continue
        done.append(dict(id=x['id'], title=x['title'], moved=[[p, target(p)] for p in x['paths']]))
        save(log, done)
        print(f"moved {x['title']} ({len(files)} files verified)")
    print(f'failed or skipped: {bad}')
    return bool(bad)


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding='utf-8', errors='replace')
    if os.name != 'nt':
        die('Windows only')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('scan', help='list big folders and files (read only)')
    s.add_argument('roots', nargs='+', help='for example C: D:')
    s.add_argument('--out', default='scan.json')
    s.add_argument('--min-file-mb', type=int, default=100)
    s.add_argument('--min-dir-mb', type=int, default=200)
    s.add_argument('--top', type=int, default=40)
    s = sub.add_parser('build', help='make the review page from a plan (read only)')
    s.add_argument('plan')
    s.add_argument('--out', required=True, help='new folder for the report')
    s.add_argument('--archive', help='folder on another drive; adds a Move button')
    s.add_argument('--lang', choices=('en', 'zh'), default='en')
    s.add_argument('--no-thumbs', action='store_true')
    for name, text in (('check', 'compare the selection with the disk (read only)'),
                       ('stage', 'move DELETE items to a holding folder on the same drive'),
                       ('archive', 'copy ARCHIVE items to the archive, verify, remove originals')):
        s = sub.add_parser(name, help=text)
        s.add_argument('report')
        s.add_argument('selection', help='text file with what the page copied')
    s = sub.add_parser('restore', help='put staged items back')
    s.add_argument('report')
    s.add_argument('--id', action='append', help='only this item; repeatable')
    s = sub.add_parser('purge', help='permanently delete staged items')
    s.add_argument('report')
    s.add_argument('--confirm', default='')
    a = ap.parse_args()
    sys.exit(int(bool(globals()['cmd_' + a.cmd](a))))


if __name__ == '__main__':
    main()
