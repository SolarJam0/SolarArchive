# SPDX-License-Identifier: GPL-3.0-only
"""Regression tests for data-loss prevention and package boundary checks."""
import hashlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from archive_database import open_archive
from archive_safeio import atomic_text_export, safe_export_destination
from archive_publish import write_world_package
from solarworld import import_world_package, read_world_package, public_html
from test_solarworld import fixture, write, ROOT, H


class SafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.data = self.base/'archive_data'
        self.database = self.data/'archive.sqlite3'
        self.db = open_archive(self.data,self.data/'thumbs',self.database)
        self.addCleanup(self.db.close)
        self.original = self.base/'original.png'
        Image.new('RGB',(2,2),'gold').save(self.original)
        self.before = self.original.read_bytes()
        h = hashlib.sha256(self.before).hexdigest()
        with self.db:
            self.db.execute('INSERT INTO images(hash,width,height) VALUES(?,2,2)',(h,))
            self.db.execute('INSERT INTO paths(path,hash,size,mtime) VALUES(?,?,?,?)',(str(self.original),h,len(self.before),0))
            self.root = self.db.execute("INSERT INTO lore_entries(kind,title) VALUES('Universe','Safety')").lastrowid
            self.db.execute("UPDATE lore_identity SET visibility='public' WHERE entry_id=?",(self.root,))

    def test_export_protects_database_and_internal_data(self):
        for dest in (self.database, self.data/'reader_state'/'x.json', self.data/'thumbs'/'new.jpg'):
            with self.subTest(dest=dest), self.assertRaises(ValueError): atomic_text_export(self.db,dest,'overwrite',self.data)
        self.assertEqual(self.db.execute('PRAGMA quick_check').fetchone()[0],'ok')

    def test_export_protects_original(self):
        with self.assertRaises(ValueError): atomic_text_export(self.db,self.original,'overwrite')
        self.assertEqual(self.original.read_bytes(),self.before)

    def test_export_protects_hardlink_alias(self):
        alias=self.base/'alias.txt'
        try: os.link(self.original,alias)
        except OSError as exc: self.skipTest('Hard links unavailable: '+str(exc))
        with self.assertRaises(ValueError): atomic_text_export(self.db,alias,'overwrite')
        self.assertEqual(alias.read_bytes(),self.before)
        self.assertEqual(self.original.read_bytes(),self.before)

    def test_atomic_export_and_failed_replace(self):
        dest=self.base/'entry.md'
        atomic_text_export(self.db,dest,'original')
        with patch('archive_safeio.os.replace',side_effect=OSError('simulated failure')):
            with self.assertRaises(OSError): atomic_text_export(self.db,dest,'replacement')
        self.assertEqual(dest.read_text(encoding='utf-8'),'original')
        self.assertFalse(list(self.base.glob('.solararchive-export-*.tmp')))
        atomic_text_export(self.db,dest,'replacement')
        self.assertEqual(dest.read_text(encoding='utf-8'),'replacement')

    def test_publication_cannot_overwrite_original_or_database(self):
        for dest in (self.original,self.database):
            with self.subTest(dest=dest), self.assertRaises(ValueError): write_world_package(self.db,self.root,dest,[self.root],[],'Author','1')
        self.assertEqual(self.original.read_bytes(),self.before)
        self.assertEqual(self.db.execute('PRAGMA quick_check').fetchone()[0],'ok')

    def test_bad_unicode_lore(self):
        m,raw=fixture(); m['entries'][0]['body_html']='\ud800'
        path=self.base/'world.solarworld'; write(path,m,raw)
        with self.assertRaisesRegex(ValueError,'Unicode'): read_world_package(path)

    def test_bad_unicode_presentation(self):
        m,raw=fixture(); m['presentation']['synopsis']='\udfff'
        path=self.base/'world.solarworld'; write(path,m,raw)
        with self.assertRaisesRegex(ValueError,'Unicode'): read_world_package(path)

    def test_import_collision_preserves_existing_bytes(self):
        m,raw=fixture(); path=self.base/'world.solarworld'; write(path,m,raw)
        lib=self.base/'library'; lib.mkdir()
        target=lib/(hashlib.sha256(path.read_bytes()).hexdigest()+'.solarworld')
        target.write_bytes(b'existing damaged file')
        with self.assertRaisesRegex(ValueError,'damaged local package'): import_world_package(path,lib)
        self.assertEqual(target.read_bytes(),b'existing damaged file')
        self.assertEqual(list(lib.iterdir()),[target])

    def test_html_resource_restrictions(self):
        text='<script>alert(1)</script><img src="file:///private.png"><img src="https://example.invalid"><a href="javascript:bad()">link</a><p onclick="bad()" style="background-image:url(x);font-weight:bold">safe</p>'
        clean=public_html(text,{ROOT},{H})
        for bad in ('script','file:','https:','javascript:','onclick','url(','bad()','alert(1)'): self.assertNotIn(bad,clean)
        self.assertIn('font-weight:bold',clean)
        self.assertIn('safe',clean)

if __name__=='__main__': unittest.main()
