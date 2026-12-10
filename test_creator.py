# SPDX-License-Identifier: GPL-3.0-only
"""Creator database/export integration tests. Requires installed desktop dependencies."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from PIL import Image
import main as app

class CreatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        for name,value in [('BASE',root),('DATA',root/'archive_data'),('CACHE',root/'archive_data'/'thumbnails'),('DB',root/'archive_data'/'archive.sqlite3'),('EXPORTS',root/'exports')]:
            previous=getattr(app,name); self.addCleanup(setattr,app,name,previous); setattr(app,name,value)
        self.db=app.connect(); self.addCleanup(self.db.close)
    def test_clean_install(self):
        self.assertEqual(self.db.execute("SELECT count(*) FROM tag_options WHERE category IN ('universe','character','story','race')").fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM lore_entries').fetchone()[0],0)
        self.assertTrue(self.db.execute("SELECT 1 FROM tag_options WHERE tag='type:character_card'").fetchone())
    def test_export_privacy_and_upgrade(self):
        db=self.db
        with db:
            root=db.execute("INSERT INTO lore_entries(kind,title) VALUES('Universe','Public test')").lastrowid
            public=db.execute("INSERT INTO lore_entries(kind,title,universe_id,body_html) VALUES('Character','Public character',?, '<p>Public lore</p>')",(root,)).lastrowid
            private=db.execute("INSERT INTO lore_entries(kind,title,universe_id,body_html) VALUES('Character','Private character',?, '<p>SECRET TEXT</p>')",(root,)).lastrowid
            db.executemany("UPDATE lore_identity SET visibility='public' WHERE entry_id=?",[(root,),(public,)])
            db.execute('INSERT INTO lore_links VALUES(?,?,?)',(public,private,'SECRET LINK'))
        image=app.BASE/'art.png'; Image.new('RGB',(12,8),'gold').save(image)
        h=app.fingerprint(image); before=image.read_bytes(); stat=image.stat()
        with db:
            db.execute('INSERT INTO images(hash,width,height) VALUES(?,?,?)',(h,12,8))
            db.execute('INSERT INTO paths(path,hash,size,mtime,present) VALUES(?,?,?,?,1)',(str(image),h,stat.st_size,stat.st_mtime_ns))
            db.execute('INSERT INTO lore_images(entry_id,hash,position) VALUES(?,?,0)',(public,h))
        p=app.BASE/'public.solarworld'; app.write_world_package(db,root,p,[root,public],[h],'Test author','1.0'); m=app.read_world_package(p)
        self.assertEqual({e['title'] for e in m['entries']},{'Public test','Public character'}); self.assertEqual(m['relationships'],[]); self.assertEqual(set(m['assets']),{h}); self.assertEqual(image.read_bytes(),before)
        with self.assertRaises(ValueError): app.write_world_package(db,root,app.BASE/'bad.solarworld',[root,public,private],[],'Author','1.0')
        old=app.preflight_backup(app.DATA,app.DB); self.assertTrue(old.is_file()); reopened=app.connect()
        try: self.assertEqual(reopened.execute('SELECT count(*) FROM lore_entries').fetchone()[0],3); self.assertEqual(reopened.execute('PRAGMA integrity_check').fetchone()[0],'ok'); self.assertIsNone(reopened.execute('PRAGMA foreign_key_check').fetchone())
        finally: reopened.close()
        report=app.health_report(app.BASE,app.DATA,app.DB,app.EXPORTS,False); self.assertIn('Database quick check: PASS',report); self.assertNotIn('SECRET TEXT',report)

if __name__=='__main__': unittest.main()
