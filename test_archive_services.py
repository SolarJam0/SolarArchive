# SPDX-License-Identifier: GPL-3.0-only
"""Filesystem and publication regression tests, using disposable archives."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from PIL import Image, PngImagePlugin
from archive_database import open_archive
from archive_index import scan_roots, unregister_root, relocate_root, save_folder_preferences
from archive_search import normpath
from archive_tags import assign_tags
from archive_publish import package_candidates, package_assets, write_world_package
from solarworld import fingerprint, read_world_package


class ArchiveServicesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root/'archive_data'
        self.cache = self.data/'thumbnails'
        self.db = open_archive(self.data, self.cache, self.data/'archive.sqlite3')
        self.addCleanup(self.db.close)
        self.art = self.root/'art'
        self.art.mkdir()
        with self.db:
            self.db.execute('INSERT INTO roots VALUES(?)',(normpath(self.art),))

    def image(self, name='art.png', parent=None):
        path = (parent or self.art)/name
        info = PngImagePlugin.PngInfo(); info.add_text('private', 'SECRET SOURCE METADATA')
        Image.new('RGB',(12,8),'gold').save(path,pnginfo=info)
        return path

    def scan(self, root=None, **kw):
        return scan_roots(self.db,[root or self.art],data=self.data,cache=self.cache,**kw)

    def present(self, path):
        return self.db.execute('SELECT present FROM paths WHERE path=?',(normpath(path),)).fetchone()[0]

    def test_scan_deduplicates_and_preserves_originals(self):
        one=self.image(); two=self.art/'copy.png'; two.write_bytes(one.read_bytes()); original=one.read_bytes()
        self.assertEqual(self.scan(),(2,0))
        h=fingerprint(one)
        self.assertEqual(self.db.execute('SELECT count(*) FROM images').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM paths').fetchone()[0],2)
        self.assertTrue((self.cache/(h+'.jpg')).is_file())
        assign_tags(self.db,[h],['favorite'])
        self.assertEqual(self.scan(),(2,0))
        self.assertEqual(self.db.execute('SELECT tag FROM tags WHERE hash=?',(h,)).fetchone()[0],'favorite')
        self.assertEqual(one.read_bytes(),original); self.assertEqual(two.read_bytes(),original)

    def test_missing_and_cancelled_scans(self):
        one=self.image(); self.scan(); one.unlink()
        self.assertEqual(self.scan(cancelled=lambda: True),(0,0))
        self.assertEqual(self.present(one),1)
        self.assertEqual(self.scan(),(0,0)); self.assertEqual(self.present(one),0)
        self.image(); self.scan(); self.assertEqual(self.present(one),1)

    def test_archive_cache_excluded(self):
        self.image(parent=self.data); self.image()
        self.assertEqual(self.scan(root=self.root),(1,0))
        self.assertEqual(self.db.execute('SELECT count(*) FROM paths').fetchone()[0],1)

    def test_relocate_keeps_tags_and_preferences(self):
        one=self.image(); self.scan(); h=fingerprint(one)
        assign_tags(self.db,[h],['favorite'])
        save_folder_preferences(self.db,self.art,True,True,['type:character_card'])
        dest=self.root/'relocated'; self.art.rename(dest)
        relocate_root(self.db,self.art,dest,data=self.data)
        self.assertEqual(self.present(one),0)
        self.assertEqual(self.scan(root=dest),(1,0))
        self.assertEqual(self.present(dest/one.name),1)
        self.assertEqual(self.db.execute('SELECT tag FROM tags WHERE hash=?',(h,)).fetchone()[0],'favorite')
        self.assertEqual(self.db.execute('SELECT path FROM folder_preferences').fetchone()[0],normpath(dest))
        unregister_root(self.db,normpath(dest))
        self.assertEqual(self.present(dest/one.name),0)
        self.assertTrue((dest/one.name).is_file())

    def world(self):
        p=self.image(); self.scan(); h=fingerprint(p)
        with self.db:
            root=self.db.execute("INSERT INTO lore_entries(kind,title) VALUES('Universe','Example')").lastrowid
            public=self.db.execute("INSERT INTO lore_entries(kind,title,universe_id) VALUES('Character','Public',?)",(root,)).lastrowid
            private=self.db.execute("INSERT INTO lore_entries(kind,title,universe_id,summary) VALUES('Character','Private',?,'SECRET LORE')",(root,)).lastrowid
            other=self.db.execute("INSERT INTO lore_entries(kind,title) VALUES('Universe','Other')").lastrowid
            outsider=self.db.execute("INSERT INTO lore_entries(kind,title,universe_id) VALUES('Character','Outsider',?)",(other,)).lastrowid
            self.db.executemany("UPDATE lore_identity SET visibility='public' WHERE entry_id=?",[(root,),(public,),(other,),(outsider,)])
            self.db.execute('INSERT INTO lore_images(entry_id,hash,position) VALUES(?,?,0)',(public,h))
            self.db.execute('INSERT INTO lore_links VALUES(?,?,?)',(public,private,'SECRET LINK'))
        return root,public,private,outsider,h,p

    def test_publication_isolation_and_metadata_stripping(self):
        root,public,private,outsider,h,p=self.world(); original=p.read_bytes(); dest=self.root/'world.solarworld'
        candidates=package_candidates(self.db,root)
        self.assertEqual({r['id'] for r in candidates},{root,public})
        self.assertEqual(set(package_assets(self.db,candidates)),{h})
        write_world_package(self.db,root,dest,[root,public],[h],'Author','1')
        m=read_world_package(dest)
        self.assertEqual({e['title'] for e in m['entries']},{'Example','Public'})
        self.assertFalse(m['relationships']); self.assertEqual(set(m['assets']),{h})
        with zipfile.ZipFile(dest) as z:
            for name in z.namelist(): self.assertNotIn(b'SECRET',z.read(name))
        self.assertEqual(p.read_bytes(),original)
        for invalid in (private,outsider):
            with self.assertRaises(ValueError): write_world_package(self.db,root,dest,[root,public,invalid],[],'Author','1')

    def test_hidden_assets_cannot_be_approved(self):
        root,public,_,_,h,_=self.world()
        with self.db: self.db.execute('INSERT INTO hidden_images VALUES(?)',(h,))
        self.assertNotIn(h,package_assets(self.db,package_candidates(self.db,root)))
        with self.assertRaises(ValueError): write_world_package(self.db,root,self.root/'world.solarworld',[root,public],[h],'Author','1')

    def test_failed_export_preserves_previous_file(self):
        root,public,_,_,h,p=self.world(); dest=self.root/'world.solarworld'
        write_world_package(self.db,root,dest,[root,public],[h],'Author','1'); before=dest.read_bytes()
        p.write_bytes(b'changed after scan')
        with self.assertRaises(ValueError): write_world_package(self.db,root,dest,[root,public],[h],'Author','2')
        self.assertEqual(dest.read_bytes(),before); self.assertFalse(list(self.root.glob('*.tmp')))

    def test_cancelled_export_preserves_previous_file(self):
        root,public,_,_,h,_=self.world(); dest=self.root/'world.solarworld'
        write_world_package(self.db,root,dest,[root,public],[h],'Author','1'); before=dest.read_bytes()
        class Cancelled(Exception): pass
        def progress(stage,done,total,detail):
            if stage=='Writing manifest': raise Cancelled()
        with self.assertRaises(Cancelled):
            write_world_package(self.db,root,dest,[root,public],[h],'Author','2',progress=progress)
        self.assertEqual(dest.read_bytes(),before); self.assertFalse(list(self.root.glob('*.tmp')))


if __name__=='__main__': unittest.main()
