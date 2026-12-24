#!/usr/bin/env python3
"""Find big files, let a person judge them on a local web page, then act on the choices.

scan -> build -> (person chooses) -> check -> stage -> restore | purge, and archive.
unfreed finds deleted files that still take up space.
Windows, Python 3.9+, standard library only. ffmpeg is optional (thumbnails).
"""
import argparse, base64, ctypes, hashlib, json, os, re, shutil, stat, struct, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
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
    for bad in ('$recycle.bin', '$extend', 'system volume information', '.ssh', '.gnupg'):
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


# ---------------------------------------------------------------- unfreed

# A file deleted while a program still has it open moves to a hidden NTFS folder and is freed when the
# program lets go. Sometimes that never happens: the space stays used and no normal listing shows why.
# In that folder a file is named after its number (the first 16 digits).

class FileId(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('type', wintypes.DWORD),
                ('id', ctypes.c_ulonglong), ('pad', ctypes.c_ulonglong)]


class Standard(ctypes.Structure):     # FILE_STANDARD_INFO
    _fields_ = [('disk', ctypes.c_longlong), ('size', ctypes.c_longlong), ('links', wintypes.DWORD),
                ('pending', ctypes.c_ubyte), ('folder', ctypes.c_ubyte)]


def k32():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    H, D, P, I, B = wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int, wintypes.BOOL
    for f, res, args in ((k.CreateFileW, H, [wintypes.LPCWSTR, D, D, P, D, D, H]),
                         (k.OpenFileById, H, [H, P, D, D, P, D]),
                         (k.GetFileInformationByHandleEx, B, [H, I, P, D]),
                         (k.SetFileInformationByHandle, B, [H, I, P, D]),
                         (k.DeviceIoControl, B, [H, D, P, D, P, D, ctypes.POINTER(D), P]),
                         (k.CloseHandle, B, [H])):
        f.restype, f.argtypes = res, args
    return k


def opened(h):
    return h not in (None, wintypes.HANDLE(-1).value)


def state(k, h):
    s = Standard()
    k.GetFileInformationByHandleEx(h, 1, ctypes.byref(s), ctypes.sizeof(s))
    return s


def unfreed_dir(drive):
    return '\\\\?\\' + drive + '\\$Extend\\$Deleted'


def volume(k, drive):
    vol = k.CreateFileW('\\\\.\\' + drive, 0x80000000, 3, None, 3, 0, None)
    if not opened(vol):
        raise PermissionError
    return vol


def records(k, vol, code, ask, start=0, end=1 << 64):
    """Read the file table or the change journal: (number, parent number, is folder, name in UTF-16)."""
    buf, n = ctypes.create_string_buffer(MB), wintypes.DWORD()
    while start < end:
        q = ask(start)
        if not k.DeviceIoControl(vol, code, q, len(q), buf, len(buf), ctypes.byref(n), None):
            err = ctypes.get_last_error()
            if err == 38:             # end of the table
                return
            raise OSError(0, 'cannot read the file system records', None, err)
        raw, at = buf.raw[:n.value], 8
        start = struct.unpack_from('<Q', raw)[0]
        if len(raw) == at:
            return
        while at < len(raw):
            size, _, _, number, parent = struct.unpack_from('<IHHQQ', raw, at)
            attr, length, offset = struct.unpack_from('<IHH', raw, at + 52)
            yield number, parent, attr & 0x10, raw[at + offset:at + offset + length]
            at += size


def hidden_names(k, drive):
    """Names in the hidden folder, and every folder on the drive as {number: (parent number, name)}.
    Windows does not list the hidden folder, not even for an administrator, so read the file table."""
    names, folders, hidden, vol = [], {}, os.stat(unfreed_dir(drive)).st_ino, volume(k, drive)
    try:                              # FSCTL_ENUM_USN_DATA
        for number, parent, folder, name in records(
                k, vol, 0x900B3, lambda at: struct.pack('<QqqHHI', at, 0, (1 << 63) - 1, 2, 2, 0)):
            if parent == hidden:
                names.append(name.decode('utf-16-le', 'replace'))
            elif folder:
                folders[number] = parent, name
    finally:
        k.CloseHandle(vol)
    return names, folders


def origins(k, drive, rows, folders):
    """Add the path each file had before it was deleted, if the change journal still goes back that far."""
    vol, info, n = volume(k, drive), ctypes.create_string_buffer(80), wintypes.DWORD()
    want, was = {int(x['name'][:16], 16): x for x in rows}, {}
    hidden, root = os.stat(unfreed_dir(drive)).st_ino, os.stat(drive + '\\').st_ino
    try:
        if not k.DeviceIoControl(vol, 0x900F4, None, 0, info, 80, ctypes.byref(n), None):
            return                    # no journal on this drive
        journal, first, end = struct.unpack_from('<QQQ', info)
        for number, parent, folder, name in records(         # FSCTL_READ_USN_JOURNAL
                k, vol, 0x900BB, lambda at: struct.pack('<QIIQQQHHI', at, 0xFFFFFFFF, 0, 0, 0, journal, 2, 2, 0),
                first, end):
            if parent != hidden and (number in want or folder and number not in folders):
                was[number] = parent, name
    finally:
        k.CloseHandle(vol)
    for number, x in want.items():
        if number not in was:
            continue
        parts, at = [], number
        while at != root and len(parts) < 60 and (at in was or at in folders):
            at, name = was.get(at) or folders[at]
            parts.append(name.decode('utf-16-le', 'replace'))
        x['was'] = '\\'.join([drive if at == root else '...'] + parts[::-1])


def kind(head):
    for mark, text in ((b'PACK', 'git data'), (b'SQLite', 'database'), (b'MZ', 'program'),
                       (b'PK\x03\x04', 'zip or app package'), (b'vhdxfile', 'virtual disk'),
                       (b'\x28\xb5\x2f\xfd', 'zst archive'), (b'\x1f\x8b', 'gzip archive'),
                       (b'7z\xbc\xaf', '7z archive')):
        if head.startswith(mark):
            return text
    return 'video' if head[4:8] == b'ftyp' else 'unknown'


def find_unfreed(k, drive, least):
    """Deleted files that still exist on disk, biggest first, and how many could not be checked.
    Read only: opens each file by its number and reads 16 bytes."""
    import msvcrt
    names, folders = hidden_names(k, drive)
    out, closed, vol = [], 0, k.CreateFileW(drive + '\\', 0, 7, None, 3, 0x02000000, None)
    try:
        for name in names:
            if not re.fullmatch('[0-9A-F]{24}', name):
                continue
            fid = FileId(24, 0, int(name[:16], 16), 0)
            h = k.OpenFileById(vol, ctypes.byref(fid), 0x81, 7, None, 0x02000000)
            if not opened(h):         # anything but "access denied" means it was freed a moment ago
                closed += ctypes.get_last_error() == 5
                continue
            fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
            try:
                s = state(k, h)
                if not s.folder and s.disk >= least:
                    st = os.fstat(fd)
                    out.append(dict(name=name, size=s.disk, made=getattr(st, 'st_birthtime', st.st_ctime),
                                    kind=kind(os.read(fd, 16)), ready=s.links == 1 and not s.pending))
            except OSError:
                closed += 1
            finally:
                os.close(fd)
    finally:
        k.CloseHandle(vol)
    if out:
        origins(k, drive, out, folders)
    return sorted(out, key=lambda x: -x['size']), closed


def release(k, drive, x):
    """Free one leftover. Returns the reason if it was left alone."""
    path = unfreed_dir(drive) + '\\' + x['name']
    try:
        if os.stat(path).st_ino != int(x['name'][:16], 16):
            return 'its number does not match its name'
    except OSError as err:
        return err.strerror or str(err)
    h = k.CreateFileW(path, 0x10080, 7, None, 3, 0x02200000, None)      # may delete; never follows a link
    if not opened(h):
        return f'Windows error {ctypes.get_last_error()}'
    try:
        s = state(k, h)
        if (s.disk, s.links, s.pending, s.folder) != (x['size'], 1, 0, 0):
            return 'it changed since it was listed'
        how = wintypes.DWORD(0x13)    # delete, at once, also when read only
        if not k.SetFileInformationByHandle(h, 21, ctypes.byref(how), 4):
            return f'Windows error {ctypes.get_last_error()}'
    finally:
        k.CloseHandle(h)


def cmd_unfreed(a):
    drive = a.drive.rstrip('\\').upper()
    if not re.fullmatch('[A-Z]:', drive):
        die('give one drive, for example C:')
    k = k32()
    try:
        rows, closed = find_unfreed(k, drive, a.min_mb * MB)
    except FileNotFoundError:
        print(f'{drive} has no hidden folder for deleted files, so nothing to free')
        return False
    except PermissionError:
        die('only an administrator can look for these files. Tell the person, then run this as administrator')
    except OSError as err:
        die(f'{drive} {err.strerror}: Windows error {err.winerror}')
    ready, busy = [x for x in rows if x['ready']], [x for x in rows if not x['ready']]
    code = hashlib.sha256('\n'.join(sorted(f"{x['name']} {x['size']}" for x in ready)).encode()).hexdigest()[:10]
    if not a.confirm:
        def gb(items):
            return f"{len(items)} files, {sum(x['size'] for x in items)/GB:.2f} GB"
        print(f'{drive} deleted files of {a.min_mb} MB or more that still take up space: {gb(rows)}')
        for x in rows[:60]:
            print(f"{x['size']/MB:8.0f} MB  created {time.strftime('%Y-%m-%d %H:%M', time.localtime(x['made']))}  "
                  f"{'ready' if x['ready'] else 'busy '}  {x['kind']}  {x['name']}")
            if 'was' in x:
                print(f"{'':13}was {x['was']}")
        if len(rows) > 60:
            print(f'... and {len(rows) - 60} smaller ones')
        if closed:
            print(f'{closed} more could not be opened, so their size is unknown')
        if busy:
            print(f'busy: {gb(busy)}. A running program may still use them, so they are never touched. '
                  'If this is large, choose Restart (not Shut down) and look again.')
        if ready:
            print(f'ready: {gb(ready)}. Left from before the last full start, so the program that deleted them is '
                  f'long gone. This cannot be undone. After the person agrees, add --confirm {code}')
        return False
    if not ready or a.confirm != code:
        die('the list is not the one the person saw. List again and ask again')
    start, done, bad = free(drive), 0, 0
    for x in ready:
        why = release(k, drive, x)
        if why:
            print(f"FAIL {x['name']}: {why}")
            bad += 1
            continue
        done += 1
        if done == 1:                 # the biggest one goes first and shows whether this works at all
            time.sleep(1)
            if free(drive) - start < x['size'] / 2:
                print('stopped after one file: it is gone, but the free space did not grow by its size')
                bad += 1
                break
    print(f'{drive} free {start/GB:.2f} -> {free(drive)/GB:.2f} GB\nfreed {done} files, failed {bad}')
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
    s = sub.add_parser('unfreed', help='find deleted files that still take up space (administrator; read only)')
    s.add_argument('drive', help='for example C:')
    s.add_argument('--min-mb', type=int, default=10)
    s.add_argument('--confirm', default='', help='free the listed files; the listing prints the code')
    s = sub.add_parser('purge', help='permanently delete staged items')
    s.add_argument('report')
    s.add_argument('--confirm', default='')
    a = ap.parse_args()
    sys.exit(int(bool(globals()['cmd_' + a.cmd](a))))


if __name__ == '__main__':
    main()
