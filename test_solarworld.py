# SPDX-License-Identifier: GPL-3.0-only
"""Run with python -m unittest -v test_solarworld. Qt is not required."""
import copy, hashlib, io, json, sqlite3, tempfile, unittest, zipfile
from pathlib import Path
from PIL import Image
import solarworld as sw
from archive_support import preflight_backup, health_report

ROOT='1'*32; CHARACTER='2'*32; H='a'*64

def fixture():
    def entry(uid,kind,title):
        return dict(id=uid,kind=kind,title=title,status='Established',summary='Example',appearance='',body_html='<p>Text</p>',external='',fields=[],images=[],cover=None)
    root=entry(ROOT,'Universe','Example world'); person=entry(CHARACTER,'Character','Example character')
    root['body_html']='<p>Text <a href="solarentry:'+CHARACTER+'">Character</a><img src="https://example.invalid/a.png"><script>bad()</script></p>'
    person['images']=[H]; person['cover']=H
    stream=io.BytesIO(); Image.new('RGB',(8,6),'gold').save(stream,'PNG'); raw=stream.getvalue()
    m=dict(format=sw.WORLD_FORMAT,format_version=1,universe=ROOT,title=root['title'],author='Example author',edition='1.0',entries=[root,person],relationships=[dict(source=ROOT,target=CHARACTER,label='contains')],timelines=[],assets={H:dict(sha256=hashlib.sha256(raw).hexdigest(),width=8,height=6,bytes=len(raw))},presentation=dict(guide=[CHARACTER],spoilers=[CHARACTER],theme='gold'))
    return m,raw

def write(path,m,raw,extra=None,manifest=None):
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('manifest.json',json.dumps(m) if manifest is None else manifest)
        z.writestr('assets/'+H+'.png',raw)
        if extra: z.writestr(extra,'bad')

class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.base=Path(self.tmp.name); self.path=self.base/'test.solarworld'; self.m,self.raw=fixture(); write(self.path,self.m,self.raw)
    def test_valid_and_sanitized(self):
        m=sw.read_world_package(self.path); self.assertEqual(m['title'],'Example world'); body=m['entries'][0]['body_html']; self.assertNotIn('https:',body); self.assertNotIn('bad()',body); self.assertIn('solarentry:',body); self.assertEqual(sw.verified_asset_bytes(self.path,m,H),self.raw)
    def test_spoilers(self):
        m=sw.visible_world(sw.read_world_package(self.path)); self.assertEqual(len(m['entries']),1); self.assertFalse(m['relationships']); self.assertFalse(m['assets']); self.assertFalse(m['presentation']['guide']); self.assertNotIn('solarentry:',m['entries'][0]['body_html'])
    def test_old_package(self):
        del self.m['presentation']; write(self.path,self.m,self.raw); self.assertEqual(sw.presentation_for(sw.read_world_package(self.path))['theme'],'gold')
    def test_import_and_duplicate(self):
        progress=[]; lib=self.base/'library'; p,m,new=sw.import_world_package(self.path,lib,progress=lambda *args:progress.append(args)); self.assertTrue(new); self.assertTrue(p.is_file()); self.assertEqual(p.read_bytes(),self.path.read_bytes()); self.assertFalse(sw.import_world_package(self.path,lib)[2]); self.assertTrue(any(x[0]=='Copying package' for x in progress)); self.assertTrue(any(x[0]=='Validating package' for x in progress)); self.assertEqual(len(list(lib.iterdir())),1)
    def test_cancel_cleanup(self):
        class Cancel(Exception): pass
        def stop(): raise Cancel()
        lib=self.base/'library'; self.assertRaises(Cancel,sw.import_world_package,self.path,lib,check=stop); self.assertFalse(list(lib.iterdir()))
    def test_cancel_validation_cleanup(self):
        class Cancel(Exception): pass
        count=0
        def stop():
            nonlocal count
            count+=1
            if count>=3: raise Cancel()
        lib=self.base/'library'; self.assertRaises(Cancel,sw.import_world_package,self.path,lib,check=stop); self.assertFalse(list(lib.iterdir()))
    def test_path_traversal(self):
        write(self.path,self.m,self.raw,extra='../escape'); self.assertRaises(ValueError,sw.read_world_package,self.path)
    def test_corrupted_asset(self):
        self.m['assets'][H]['sha256']='b'*64; write(self.path,self.m,self.raw); self.assertRaises(ValueError,sw.read_world_package,self.path)
    def test_duplicate_json_key(self):
        write(self.path,self.m,self.raw,manifest='{"format":1,"format":2}'); self.assertRaises(ValueError,sw.read_world_package,self.path)
    def test_nonfinite_json(self):
        write(self.path,self.m,self.raw,manifest='{"x":NaN}'); self.assertRaises(ValueError,sw.read_world_package,self.path)
    def test_unknown_spoiler(self):
        self.m['presentation']['spoilers']=['3'*32]; write(self.path,self.m,self.raw); self.assertRaises(ValueError,sw.read_world_package,self.path)
    def test_deep_json(self):
        write(self.path,self.m,self.raw,manifest='['*2000+']'*2000); self.assertRaises(ValueError,sw.read_world_package,self.path)
    def test_bad_reference(self):
        self.m['relationships'][0]['target']='3'*32; write(self.path,self.m,self.raw); self.assertRaises(ValueError,sw.read_world_package,self.path)
    def test_transfer(self):
        out=sw.merge_edition_state(self.m,dict(visited=[ROOT],bookmarks=[],recent=[],last=ROOT),dict(visited=[CHARACTER,'3'*32],bookmarks=[CHARACTER],recent=[CHARACTER],last=CHARACTER)); self.assertEqual(out['visited'],[ROOT,CHARACTER]); self.assertEqual(out['bookmarks'],[CHARACTER])

class BackupTests(unittest.TestCase):
    def test_wal_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp); db=data/'archive.sqlite3'; conn=sqlite3.connect(db)
            conn.execute('PRAGMA journal_mode=WAL'); conn.execute('CREATE TABLE example(x)'); conn.execute('INSERT INTO example VALUES (42)'); conn.commit()
            backup=preflight_backup(data,db); conn.execute('INSERT INTO example VALUES(99)'); conn.commit(); self.assertEqual(preflight_backup(data,db),backup)
            snap=sqlite3.connect(backup); self.assertEqual(snap.execute('SELECT x FROM example').fetchall(),[(42,)]); snap.close(); conn.close()
    def test_new_archive(self):
        with tempfile.TemporaryDirectory() as tmp: self.assertIsNone(preflight_backup(Path(tmp),Path(tmp)/'missing.sqlite3'))

if __name__=='__main__': unittest.main()
