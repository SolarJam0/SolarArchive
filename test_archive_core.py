# SPDX-License-Identifier: GPL-3.0-only
"""Headless regression tests against the actual creator schema and extracted services."""
import tempfile
import unittest
from pathlib import Path
from archive_database import open_archive
from archive_tags import (assign_tags, change_category_mode, delete_library_tag,
                          merge_tag, resolve_tag, save_aliases, set_category)
from archive_search import gallery_rows, organization_query, search_query, filename_suggestions, normpath
from archive_lore import record_lore_revision, sync_wiki_links


class ArchiveCoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / 'archive_data'
        self.cache = self.data / 'thumbnails'
        self.path = self.data / 'archive.sqlite3'
        self.db = open_archive(self.data, self.cache, self.path)
        self.addCleanup(self.db.close)
        with self.db:
            self.db.executemany('INSERT INTO images(hash,width,height) VALUES(?,?,?)',
                                [('a', 20, 10), ('b', 10, 20), ('c', 10, 10), ('d', 40, 20)])
            self.db.executemany('INSERT INTO paths(path,hash,size,mtime,present) VALUES(?,?,?,?,?)',
                                [(normpath(self.root/'art'/'Alpha.png'),'a',1,1,1),
                                 (normpath(self.root/'art'/'Beta.jpg'),'b',1,1,1),
                                 (normpath(self.root/'other'/'Gamma.png'),'c',1,1,0),
                                 (normpath(self.root/'art'/'Delta.png'),'d',1,1,1)])
            self.db.execute("INSERT INTO hidden_images VALUES('d')")
        assign_tags(self.db, ['a'], ['type:character','favorite','universe:one'])
        assign_tags(self.db, ['b'], ['type:environment','universe:two'])

    def tags(self, digest):
        return {r[0] for r in self.db.execute('SELECT tag FROM tags WHERE hash=?',(digest,))}

    def results(self, text='', **options):
        where, params = search_query(text, db=self.db, **options)
        return {r['hash'] for r in gallery_rows(self.db, where, params, 0)}

    def test_single_category_replaces_only_its_tags(self):
        assign_tags(self.db, ['a'], ['universe:two'])
        self.assertEqual(self.tags('a'), {'type:character','favorite','universe:two'})
        set_category(self.db, ['a'], 'universe', None)
        self.assertEqual(self.tags('a'), {'type:character','favorite'})

    def test_conflicting_single_assignment_rolls_back(self):
        before = self.tags('a')
        with self.assertRaises(ValueError):
            assign_tags(self.db, ['a'], ['universe:three','universe:four'])
        self.assertEqual(self.tags('a'), before)
        self.assertIsNone(self.db.execute("SELECT 1 FROM tag_options WHERE tag='universe:three'").fetchone())

    def test_alias_and_filename_suggestions(self):
        assign_tags(self.db, ['a'], ['character:example_name'])
        save_aliases(self.db, 'character:example_name', ['alternate'])
        self.assertEqual(resolve_tag(self.db, 'character:alternate'), 'character:example_name')
        self.assertIn('character:example_name', filename_suggestions(self.db, 'alternate portrait.png'))
        self.assertEqual(self.results('character:alternate'), {'a'})

    def test_search_visibility_and_boolean_modes(self):
        self.assertEqual(self.results(), {'a','b'})
        self.assertEqual(self.results('type:character favorite'), {'a'})
        self.assertEqual(self.results('type:character type:environment', mode='any'), {'a','b'})
        self.assertEqual(self.results('-favorite'), {'b'})
        self.assertEqual(self.results('file:beta'), {'b'})
        self.assertEqual(self.results(missing=True, show_hidden=True), {'a','b','c','d'})
        self.assertEqual(self.results(favorites=True), {'a'})

    def test_filters_and_pagination(self):
        where, params = organization_query('',False,False,False,self.db,folder=self.root/'art',
                                           filters={'orientation':'landscape','format':'png','width':20})
        self.assertEqual([r['hash'] for r in gallery_rows(self.db,where,params,0)], ['a'])
        where, params = search_query('',db=self.db)
        self.assertEqual([r['hash'] for r in gallery_rows(self.db,where,params,2,limit=1,offset=1)], ['b'])

    def test_delete_tag_preserves_lore_gallery(self):
        assign_tags(self.db, ['a'], ['character:example'])
        with self.db:
            eid = self.db.execute("INSERT INTO lore_entries(kind,title,tag) VALUES('Character','Example','character:example')").lastrowid
        delete_library_tag(self.db,'character:example')
        self.assertNotIn('character:example', self.tags('a'))
        self.assertIsNone(self.db.execute('SELECT tag FROM lore_entries WHERE id=?',(eid,)).fetchone()[0])
        self.assertEqual(self.db.execute('SELECT hash FROM lore_images WHERE entry_id=?',(eid,)).fetchone()[0],'a')

    def test_merge_and_category_conflict(self):
        assign_tags(self.db,['a'],['character:first','character:second'])
        with self.assertRaises(ValueError): change_category_mode(self.db,'character','single')
        merge_tag(self.db,'character:first','character:second')
        self.assertEqual(resolve_tag(self.db,'character:first'),'character:second')
        self.assertNotIn('character:first', self.tags('a'))
        change_category_mode(self.db,'character','single')
        self.assertEqual(self.db.execute("SELECT mode FROM tag_categories WHERE key='character'").fetchone()[0],'single')

    def test_lore_identity_revision_and_reopen(self):
        with self.db:
            source = self.db.execute("INSERT INTO lore_entries(kind,title) VALUES('Universe','Example')").lastrowid
            target = self.db.execute("INSERT INTO lore_entries(kind,title,universe_id) VALUES('Character','Person',?)",(source,)).lastrowid
            uid, visibility = self.db.execute('SELECT uuid,visibility FROM lore_identity WHERE entry_id=?',(target,)).fetchone()
            self.assertEqual(visibility,'private')
            self.assertTrue(record_lore_revision(self.db,target,'First'))
            self.assertFalse(record_lore_revision(self.db,target,'Unchanged'))
            sync_wiki_links(self.db,source,'<a href="solarentry:'+uid+'">Person</a>')
        self.db.close()
        db = open_archive(self.data,self.cache,self.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute('SELECT uuid FROM lore_identity WHERE entry_id=?',(target,)).fetchone()[0],uid)
        self.assertEqual(db.execute('SELECT target_id FROM lore_wiki_links WHERE source_id=?',(source,)).fetchone()[0],target)
        self.assertEqual(db.execute('SELECT count(*) FROM lore_revisions WHERE entry_id=?',(target,)).fetchone()[0],1)
        self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        self.assertIsNone(db.execute('PRAGMA foreign_key_check').fetchone())


if __name__ == '__main__':
    unittest.main()
