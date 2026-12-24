import ctypes, json, os, re, shutil, subprocess, sys, tempfile, unittest
from argparse import Namespace as NS
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pccleaner as pc


class Flow(unittest.TestCase):
    def setUp(self):
        self.t = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(lambda: shutil.rmtree(pc.ext(self.t), ignore_errors=True))
        self.src, self.rep = self.t / 'src', self.t / 'report'
        for n in ('a', 'b', 'c', 'other'):
            (self.src / n / 'sub').mkdir(parents=True)
            (self.src / n / 'sub' / '文件.bin').write_bytes(n.encode() * 1000)
        (self.src / 'c' / 'empty').mkdir()
        old = pc.staging
        pc.staging = lambda d, run: str(self.t / 'hold' / run)
        self.addCleanup(setattr, pc, 'staging', old)

    def item(self, *names, **kw):
        return dict(dict(group='G', title='</script> ' + names[0], paths=[str(self.src / n) for n in names],
                         what='w', consequence='c', recover='easy', lean='ask'), **kw)

    def run_(self, cmd, **kw):
        out = StringIO()
        with redirect_stdout(out):
            code = getattr(pc, 'cmd_' + cmd)(NS(report=str(self.rep), **kw))
        self.out = out.getvalue()
        return bool(code)

    def build(self, *items):
        (self.t / 'p.json').write_text(json.dumps(dict(items=list(items))), encoding='utf-8')
        self.run_('build', plan=str(self.t / 'p.json'), out=str(self.rep), archive=str(self.t / 'arc'),
                  lang='zh', no_thumbs=True)
        self.data = json.loads((self.rep / 'items.json').read_text(encoding='utf-8'))
        return [x['id'] for x in self.data['items']]

    def select(self, **k):
        s = f"PCcleaner run {self.data['run']}\n"
        for h, ids in k.items():
            s += f'\n[{h}] x\n' + ''.join(f'{i}  1 GB  t\n' for i in ids)
        (self.t / 's.txt').write_text(s, encoding='utf-8')
        return str(self.t / 's.txt')

    def test_stage_restore_purge(self):
        a, b, c = self.build(self.item('a'), self.item('b'), self.item('c'))
        s = self.select(DELETE=[a, b], KEEP=[c])
        self.assertFalse(self.run_('check', selection=s))
        self.assertFalse(self.run_('stage', selection=s))
        self.assertEqual(sorted(os.listdir(self.src)), ['c', 'other'])
        self.assertFalse(self.run_('restore', id=[a]))
        self.assertTrue((self.src / 'a/sub/文件.bin').exists())
        with self.assertRaises(SystemExit):
            self.run_('purge', confirm='yes')
        os.chmod(self.t / 'hold' / self.data['run'] / os.path.splitdrive(self.src)[1][1:] / 'b/sub/文件.bin', 0o444)
        self.assertFalse(self.run_('purge', confirm=self.data['run']))
        self.assertFalse((self.t / 'hold' / self.data['run']).exists())
        self.assertEqual(sorted(os.listdir(self.src)), ['a', 'c', 'other'])

    def test_changed_item_is_skipped(self):
        a, = self.build(self.item('a'))
        (self.src / 'a/new.txt').write_text('new')
        self.assertTrue(self.run_('stage', selection=self.select(DELETE=[a])))
        self.assertTrue((self.src / 'a/new.txt').exists())

    def test_restore_never_overwrites(self):
        a, = self.build(self.item('a'))
        self.run_('stage', selection=self.select(DELETE=[a]))
        (self.src / 'a').mkdir()
        self.assertTrue(self.run_('restore', id=None))
        self.assertIn('something new', self.out)

    def test_open_file_is_left_alone(self):
        a, = self.build(self.item('a'))
        with open(self.src / 'a/sub/文件.bin', 'rb'):
            self.assertTrue(self.run_('stage', selection=self.select(DELETE=[a])))
        self.assertTrue((self.src / 'a/sub/文件.bin').exists())

    def test_links_are_not_followed(self):
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(self.src / 'a/link'), str(self.src / 'other')],
                       check=True, capture_output=True)
        a, = self.build(self.item('a'))
        self.assertEqual((self.data['items'][0]['links'], self.data['items'][0]['size']), (1, 1000))
        s = self.select(DELETE=[a])
        self.assertFalse(self.run_('stage', selection=s))
        self.assertFalse(self.run_('purge', confirm=self.data['run']))
        self.assertTrue((self.src / 'other/sub/文件.bin').exists())

    def archive(self, i):
        self.data['items'][0]['drive'] = 'Q:'       # pretend the source is on another drive
        (self.rep / 'items.json').write_text(json.dumps(self.data), encoding='utf-8')
        return self.run_('archive', selection=self.select(ARCHIVE=[i]))

    def test_archive(self):
        c, = self.build(self.item('c'))
        self.assertFalse(self.archive(c))
        d = self.t / 'arc' / str(self.src)[0].upper() / str(self.src)[3:] / 'c'
        self.assertEqual((d / 'sub/文件.bin').read_bytes(), b'c' * 1000)
        self.assertTrue((d / 'empty').is_dir())
        self.assertFalse((self.src / 'c').exists())

    def test_archive_conflict_keeps_original(self):
        c, = self.build(self.item('c'))
        d = self.t / 'arc' / str(self.src)[0].upper() / str(self.src)[3:] / 'c/sub'
        d.mkdir(parents=True)
        (d / '文件.bin').write_bytes(b'x' * 1000)
        self.assertTrue(self.archive(c))
        self.assertTrue((self.src / 'c/sub/文件.bin').exists())
        self.assertEqual((d / '文件.bin').read_bytes(), b'x' * 1000)

    def test_bad_plans_and_selections(self):
        for bad in ([self.item('a'), self.item('a\\sub')], [self.item('nope')], [self.item('a', lean='x')],
                    [self.item('a', paths=['C:\\Windows\\System32'])], [self.item('a', paths=['C:\\'])]):
            with self.assertRaises(SystemExit):
                self.build(*bad)
        a, = self.build(self.item('a'))
        self.assertNotIn('</script> a', (self.rep / 'review.html').read_text(encoding='utf-8'))
        for text in (self.select(DELETE=['deadbeef']), self.select(DELETE=[a, a])):
            with self.assertRaises(SystemExit):
                self.run_('stage', selection=text)
        s = self.select(DELETE=[a])
        Path(s).write_text(Path(s).read_text().replace(self.data['run'], '0' * 10))
        with self.assertRaises(SystemExit):
            self.run_('stage', selection=s)

    def test_protected(self):
        home = os.path.expanduser('~')
        for p in ('D:\\', 'C:\\Users', home, home + '\\Downloads', home + '\\.ssh\\id', 'C:\\Program Files',
                  'C:\\windows\\Temp', 'C:\\$Recycle.Bin\\x', 'C:\\$Extend\\$Deleted\\x', 'C:\\pagefile.sys',
                  '\\\\nas\\share\\x', str(pc.HERE.parent)):
            self.assertTrue(pc.blocked(p), p)

    def test_long_paths(self):
        deep = str(self.src / 'a')
        for _ in range(8):
            deep += '\\' + 'x' * 50
        os.makedirs(pc.ext(deep))
        with open(pc.ext(deep + '\\f'), 'wb') as f:
            f.write(b'1' * 5)
        a, = self.build(self.item('a'))
        self.assertEqual(self.data['items'][0]['n'], 2)
        self.assertFalse(self.run_('stage', selection=self.select(DELETE=[a])))
        self.assertFalse(self.run_('purge', confirm=self.data['run']))

    def test_scan(self):
        self.assertFalse(self.run_('scan', roots=[str(self.src)], out=str(self.t / 'scan.json'),
                                   min_file_mb=0, min_dir_mb=0, top=3))
        self.assertEqual(json.loads((self.t / 'scan.json').read_text(encoding='utf-8'))['dirs'][0]['n'], 4)


class Unfreed(unittest.TestCase):
    """A normal folder stands in for the hidden one, which needs an administrator."""
    def setUp(self):
        self.t = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(lambda: shutil.rmtree(self.t, onerror=lambda f, p, _: (os.chmod(p, 0o666), f(p))))
        self.space = iter(range(0, 1 << 50, 1 << 40))        # free space grows each time it is read
        for name, fake in (('unfreed_dir', lambda d: pc.ext(self.t)), ('free', lambda d: next(self.space)),
                           ('hidden_names', lambda k, d: (os.listdir(self.t), {})),
                           ('origins', lambda k, d, rows, folders: None)):
            self.addCleanup(setattr, pc, name, getattr(pc, name))
            setattr(pc, name, fake)

    def leftover(self, data, number=None):
        p = self.t / 'new'
        p.write_bytes(data.ljust(300000, b'.'))
        q = self.t / f'{number or os.stat(p).st_ino:016X}0A1B2C3D'
        p.rename(q)
        return q

    def run_(self, confirm=''):
        out = StringIO()
        with redirect_stdout(out):
            bad = pc.cmd_unfreed(NS(drive=pc.drive_of(self.t), min_mb=0, confirm=confirm))
        self.out = out.getvalue()
        return bad

    def code(self):
        self.assertFalse(self.run_())
        return re.search(r'--confirm (\w{10})', self.out)[1]

    def test_lists_then_frees_only_with_the_code(self):
        a, b = self.leftover(b'PACK'), self.leftover(b'....ftypmp42')
        os.chmod(a, 0o444)
        (self.t / 'other.txt').write_text('not a leftover')
        code = self.code()
        self.assertIn('git data', self.out)
        self.assertIn('video', self.out)
        with self.assertRaises(SystemExit):
            self.run_('0' * 10)
        self.assertTrue(a.exists() and b.exists())
        self.assertFalse(self.run_(code))
        self.assertEqual(os.listdir(self.t), ['other.txt'])

    def test_unreadable_file_is_reported(self):
        a = self.leftover(b'1')
        subprocess.run(['icacls', str(a), '/deny', f"{os.environ['USERNAME']}:(R)"], check=True, capture_output=True)
        self.addCleanup(subprocess.run, ['icacls', str(a), '/reset'], capture_output=True)
        self.assertFalse(self.run_())
        self.assertIn('1 more could not be opened', self.out)

    def test_new_leftover_needs_a_new_yes(self):
        a = self.leftover(b'1')
        code = self.code()
        b = self.leftover(b'2')
        with self.assertRaises(SystemExit):
            self.run_(code)
        self.assertTrue(a.exists() and b.exists())

    def test_file_with_another_name_is_kept(self):
        a = self.leftover(b'1')
        os.link(a, self.t / 'still wanted')
        self.assertFalse(self.run_())
        self.assertNotIn('--confirm', self.out)

    def test_wrong_number_is_refused(self):
        wanted = self.t / 'wanted'
        wanted.write_bytes(b'x' * 300000)
        fake = self.leftover(b'1', os.stat(wanted).st_ino)
        self.assertTrue(self.run_(self.code()))
        self.assertIn('does not match', self.out)
        self.assertTrue(wanted.exists() and fake.exists())

    def test_last_check_before_freeing(self):
        a, k, drive = self.leftover(b'1'), pc.k32(), pc.drive_of(self.t)
        x = pc.find_unfreed(k, drive, 0)[0][0]
        os.link(a, self.t / 'still wanted')
        self.assertIn('changed', pc.release(k, drive, x))
        self.assertTrue(a.exists())

    def test_stops_when_space_does_not_come_back(self):
        a, b = self.leftover(b'1'), self.leftover(b'2')
        code = self.code()
        pc.free = lambda d: 0
        self.assertTrue(self.run_(code))
        self.assertIn('stopped after one file', self.out)
        self.assertEqual(a.exists() + b.exists(), 1)

    def test_file_in_use_is_busy(self):
        """A real deleted file that a program (this one) still holds open."""
        p, k = self.t / 'open', pc.k32()
        p.write_bytes(b'x' * 300000)
        number = os.stat(p).st_ino
        h = k.CreateFileW(str(p), 0x80000000, 7, None, 3, 0, None)
        self.addCleanup(k.CloseHandle, h)
        os.unlink(p)
        s = pc.state(k, h)
        self.assertEqual((s.links, s.pending), (0, 1))
        (self.t / f'{number:016X}0A1B2C3D').write_bytes(b'')  # so that the listing shows its number
        self.assertFalse(self.run_())
        self.assertIn('busy', self.out)
        self.assertNotIn('--confirm', self.out)
        self.assertGreaterEqual(pc.state(k, h).disk, 300000)


if __name__ == '__main__':
    unittest.main()
