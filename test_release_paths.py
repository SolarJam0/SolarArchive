# SPDX-License-Identifier: GPL-3.0-only
import json, sqlite3, tempfile, unittest
from pathlib import Path
from contextlib import closing
from release_paths import locations, migrate_archive

class ReleasePathTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name).resolve(); self.old=self.root/'old'; self.data=self.old/'archive_data'; self.data.mkdir(parents=True); self.target=self.root/'new'/'archive_data'
        self.db=sqlite3.connect(self.data/'archive.sqlite3'); self.addCleanup(self.db.close)
        self.db.executescript("PRAGMA journal_mode=WAL; CREATE TABLE records(x); INSERT INTO records VALUES(42); CREATE TABLE tag_options(tag TEXT PRIMARY KEY); CREATE TABLE tag_aliases(alias TEXT PRIMARY KEY, tag TEXT); INSERT INTO tag_options VALUES('character:old');"); self.db.commit()
        (self.data/'reader_state').mkdir(); (self.data/'reader_state'/'test.json').write_text('{}'); (self.data/'instance.lock').write_text('lock'); (self.old/'exports').mkdir(); (self.old/'exports'/'test.solarworld').write_text('test')
    def test_paths(self):
        program=self.root/'program'; program.mkdir(); env={'LOCALAPPDATA':str(self.root/'appdata')}
        self.assertEqual(locations(program,True,env),(program,program/'archive_data',program/'exports',False))
        (program/'installed.mode').write_text('installed'); home=self.root/'appdata'/'SolarArchive'
        self.assertEqual(locations(program,True,env),(home,home/'archive_data',home/'exports',True))
        self.assertEqual(locations(program,False,env)[1],program/'archive_data')
    def test_migration_wal_and_aliases(self):
        (self.old/'personal-legacy-aliases.json').write_text(json.dumps({'character':[['Old','old','alias']]})); migrate_archive(self.old,self.target)
        with closing(sqlite3.connect(self.target/'archive.sqlite3')) as dest:
            self.assertEqual(dest.execute('SELECT x FROM records').fetchall(),[(42,)])
            self.assertEqual(dest.execute('SELECT * FROM tag_aliases').fetchall(),[('character:alias','character:old')])
        self.assertTrue((self.target/'reader_state'/'test.json').is_file()); self.assertFalse((self.target/'instance.lock').exists()); self.assertTrue((self.old/'exports'/'test.solarworld').is_file()); self.assertFalse((self.target.parent/'exports').exists()); self.assertTrue((self.data/'archive.sqlite3').is_file())
        with self.assertRaises(FileExistsError): migrate_archive(self.old,self.target)
    def test_reject_nested_and_missing(self):
        with self.assertRaises(ValueError): migrate_archive(self.old,self.data/'nested')
        with self.assertRaises(ValueError): migrate_archive(self.root/'missing',self.target)
        self.assertFalse(self.target.exists())
    def test_bad_database_cleanup(self):
        self.db.close(); (self.data/'archive.sqlite3').write_bytes(b'not sqlite')
        with self.assertRaises(sqlite3.DatabaseError): migrate_archive(self.old,self.target)
        self.assertFalse(self.target.exists()); self.assertFalse(list(self.target.parent.glob('.migration-*')))
    def test_link_rejected(self):
        try: (self.data/'linked').symlink_to(self.old/'exports',target_is_directory=True)
        except (OSError,NotImplementedError): self.skipTest('Symlinks not available')
        with self.assertRaises(ValueError): migrate_archive(self.old,self.target)
        self.assertFalse(self.target.exists())
if __name__=='__main__': unittest.main()
