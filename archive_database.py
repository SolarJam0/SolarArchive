# SPDX-License-Identifier: GPL-3.0-only
"""Open the creator database and run existing additive schema migrations."""
from __future__ import annotations
import os
import sqlite3
from archive_tags import initialize_categories
from archive_lore import initialize_world_v7


def open_archive(data, cache, database):
    data.mkdir(exist_ok=True)
    cache.mkdir(exist_ok=True)
    db = sqlite3.connect(database, timeout=30)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
            CREATE TABLE IF NOT EXISTS roots(path TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS images(
                hash TEXT PRIMARY KEY, width INTEGER NOT NULL, height INTEGER NOT NULL,
                added TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS paths(
                path TEXT PRIMARY KEY, hash TEXT NOT NULL REFERENCES images(hash),
                size INTEGER NOT NULL, mtime INTEGER NOT NULL,
                present INTEGER NOT NULL DEFAULT 1);
            CREATE INDEX IF NOT EXISTS path_hash ON paths(hash, present);
            CREATE TABLE IF NOT EXISTS tags(
                hash TEXT NOT NULL REFERENCES images(hash), tag TEXT NOT NULL,
                PRIMARY KEY(hash, tag));
            CREATE INDEX IF NOT EXISTS tag_index ON tags(tag, hash);
            CREATE TABLE IF NOT EXISTS tag_categories(
                key TEXT PRIMARY KEY, label TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('single','multi')));
            CREATE TABLE IF NOT EXISTS tag_options(
                tag TEXT PRIMARY KEY, category TEXT NOT NULL REFERENCES tag_categories(key), label TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS hidden_images(hash TEXT PRIMARY KEY REFERENCES images(hash));
            CREATE TABLE IF NOT EXISTS archive_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS folder_preferences(
                path TEXT PRIMARY KEY, watch INTEGER NOT NULL DEFAULT 1,
                inherit INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS folder_defaults(
                path TEXT NOT NULL REFERENCES folder_preferences(path) ON DELETE CASCADE,
                tag TEXT NOT NULL REFERENCES tag_options(tag) ON DELETE CASCADE,
                PRIMARY KEY(path,tag));
            CREATE TABLE IF NOT EXISTS saved_searches(name TEXT PRIMARY KEY COLLATE NOCASE, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tag_aliases(alias TEXT PRIMARY KEY, tag TEXT NOT NULL REFERENCES tag_options(tag) ON DELETE CASCADE);
            CREATE TABLE IF NOT EXISTS recent_tags(tag TEXT PRIMARY KEY, touched TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS record_recent_tag AFTER INSERT ON tags BEGIN
                INSERT INTO recent_tags(tag,touched) VALUES(new.tag,strftime('%Y-%m-%d %H:%M:%f','now'))
                ON CONFLICT(tag) DO UPDATE SET touched=excluded.touched;
            END;
            CREATE TABLE IF NOT EXISTS lore_entries(
                id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL,
                tag TEXT UNIQUE REFERENCES tag_options(tag) ON DELETE SET NULL,
                universe_id INTEGER REFERENCES lore_entries(id) ON DELETE SET NULL,
                status TEXT NOT NULL DEFAULT 'Unspecified', summary TEXT NOT NULL DEFAULT '',
                appearance TEXT NOT NULL DEFAULT '', body_html TEXT NOT NULL DEFAULT '',
                external TEXT NOT NULL DEFAULT '', cover_hash TEXT REFERENCES images(hash) ON DELETE SET NULL,
                updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS lore_suppressed(tag TEXT PRIMARY KEY REFERENCES tag_options(tag) ON DELETE CASCADE);
            CREATE TABLE IF NOT EXISTS lore_images(entry_id INTEGER REFERENCES lore_entries(id) ON DELETE CASCADE,
                hash TEXT REFERENCES images(hash), position INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(entry_id,hash));
            CREATE TABLE IF NOT EXISTS lore_fields(entry_id INTEGER REFERENCES lore_entries(id) ON DELETE CASCADE,
                name TEXT COLLATE NOCASE NOT NULL, value TEXT NOT NULL, PRIMARY KEY(entry_id,name));
            CREATE TABLE IF NOT EXISTS lore_links(source_id INTEGER REFERENCES lore_entries(id) ON DELETE CASCADE,
                target_id INTEGER REFERENCES lore_entries(id) ON DELETE CASCADE, label TEXT NOT NULL DEFAULT '',
                PRIMARY KEY(source_id,target_id), CHECK(source_id<>target_id));
            CREATE TABLE IF NOT EXISTS image_notes(hash TEXT PRIMARY KEY REFERENCES images(hash),
                notes TEXT NOT NULL DEFAULT '', prompt TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS filename_rules(
                pattern TEXT NOT NULL, tag TEXT NOT NULL REFERENCES tag_options(tag) ON DELETE CASCADE,
                PRIMARY KEY(pattern,tag));
        ''')
        if not any(r["name"] == "created" for r in db.execute("PRAGMA table_info(paths)")):
            db.execute("ALTER TABLE paths ADD COLUMN created INTEGER")
            db.commit()
        db.create_function("basename", 1, lambda p: os.path.basename(p) if p else "")
        initialize_categories(db)
        initialize_world_v7(db)
        return db
    except BaseException:
        db.close()
        raise
