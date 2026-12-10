"""SolarArchive 1.0 release candidate — local, reference-based image archive."""
from __future__ import annotations

import hashlib
import json
import random
import os
import shlex
import sqlite3
import sys
import re
import time
import uuid
import zipfile
import html
import math
import difflib
import traceback
import base64
from html.parser import HTMLParser
from collections import defaultdict

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
except ImportError:
    Observer = None
    FileSystemEventHandler = object
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps
from solarworld import (PublicLoreHTML, READER_THEMES, WORLD_ASSET_LIMIT, WORLD_FORMAT, WORLD_MANIFEST_LIMIT, WORLD_MEMBER_LIMIT, WORLD_PIXELS, WORLD_TOTAL_LIMIT, WORLD_VERSION, fingerprint, import_world_package, merge_edition_state, presentation_for, public_html, read_world_package, same_world, validate_presentation, verified_asset_bytes, visible_world, world_hash, world_uuid)
from archive_support import VERSION, diagnostic_log, health_report, preflight_backup
from release_paths import locations, asset_path, migrate_archive, preserve_legacy_aliases
from PySide6.QtCore import Qt, QSize, QThread, Signal, QUrl, QFile, QTimer, QSettings, QByteArray, QItemSelectionModel, QRegularExpression, QLockFile
from PySide6.QtGui import QIcon, QPixmap, QImage, QDesktopServices, QShortcut, QKeySequence, QImageReader, QPainter, QTextCharFormat, QFont, QTextCursor, QTextDocument, QTextListFormat, QTextImageFormat, QColor, QBrush, QPen
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QLineEdit, QListWidget, QListWidgetItem, QFileDialog,
    QSplitter, QMessageBox, QAbstractItemView, QInputDialog, QCompleter,
    QComboBox, QCheckBox, QStatusBar, QProgressBar, QDialog, QScrollArea, QGroupBox, QMenu, QTreeWidget, QTreeWidgetItem, QSlider, QStackedWidget, QFrame, QGraphicsView, QGraphicsScene, QPlainTextEdit, QSpinBox, QTextEdit, QTabWidget, QFormLayout, QTableWidget, QTableWidgetItem, QTextBrowser, QGraphicsRectItem, QGraphicsSimpleTextItem, QGraphicsItem, QStyle, QGridLayout, QSizePolicy,
)

BASE = Path(sys.executable).resolve().parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent
HOME, DATA, EXPORTS, INSTALLED = locations(BASE, getattr(sys,'frozen',False))
CACHE = DATA / 'thumbnails'
DB = DATA / 'archive.sqlite3'
EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff', '.avif'}
PAGE_SIZE = 160


def connect():
    DATA.mkdir(exist_ok=True)
    CACHE.mkdir(exist_ok=True)
    db = sqlite3.connect(DB, timeout=30)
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


def normpath(path):
    return os.path.normcase(os.path.abspath(path))


def is_under(path, root):
    try:
        return os.path.commonpath([normpath(path), normpath(root)]) == normpath(root)
    except ValueError:  # Different Windows drives.
        return False


def unregister_root(db, root):
    """Remove a scan root, not files, hashes, tags, or thumbnail records."""
    with db:
        db.execute('DELETE FROM roots WHERE path=?', (root,))
        remaining = [r['path'] for r in db.execute('SELECT path FROM roots')]
        inactive = [(r['path'],) for r in db.execute('SELECT path FROM paths WHERE present=1')
                    if not any(is_under(r['path'], other) for other in remaining)]
        db.executemany('UPDATE paths SET present=0 WHERE path=?', inactive)
        for row in db.execute('SELECT path FROM folder_preferences').fetchall():
            if not any(is_under(row['path'],other) for other in remaining):
                db.execute('DELETE FROM folder_preferences WHERE path=?',(row['path'],))
    return len(inactive)




def thumb_path(digest):
    return CACHE / (digest + '.jpg')


def inspect_image(path, digest):
    with Image.open(path) as source:
        im = ImageOps.exif_transpose(source)
        width, height = im.size
        im.thumbnail((320, 320), Image.Resampling.LANCZOS)
        rgba = im.convert('RGBA')
        bg = Image.new('RGBA', rgba.size, '#222222')
        bg.alpha_composite(rgba)
        dest = thumb_path(digest)
        tmp = dest.with_suffix('.tmp')
        bg.convert('RGB').save(tmp, 'JPEG', quality=83)
        os.replace(tmp, dest)
    return width, height


def backup_database(force=False):
    """Consistent SQLite snapshot, even when WAL contains uncheckpointed writes."""
    if not DB.is_file(): return None
    folder=DATA/'backups'; folder.mkdir(exist_ok=True)
    today=datetime.now().strftime('%Y-%m-%d')
    if not force and list(folder.glob('archive-'+today+'-*.sqlite3')): return None
    name=folder/('archive-'+datetime.now().strftime('%Y-%m-%d-%H%M%S-%f')+'.sqlite3')
    tmp=name.with_suffix('.tmp')
    try:
        source=sqlite3.connect(DB,timeout=15); target=sqlite3.connect(tmp)
        try:
            source.backup(target)
            if target.execute('PRAGMA quick_check').fetchone()[0]!='ok': raise sqlite3.DatabaseError('Backup integrity check failed')
        finally:
            target.close(); source.close()
        os.replace(tmp,name)
        # Keep the latest 14 automatic/manual snapshots; never delete other files.
        for old in sorted(folder.glob('archive-????-??-??-??????-??????.sqlite3'),reverse=True)[14:]:
            try: old.unlink()
            except OSError: pass
        return name
    finally:
        if tmp.exists(): tmp.unlink()


def folder_defaults_for(db,path):
    directory=normpath(os.path.dirname(path))
    rows=db.execute("""SELECT f.path,f.inherit,d.tag,o.category,c.mode
        FROM folder_preferences f JOIN folder_defaults d ON d.path=f.path
        JOIN tag_options o ON o.tag=d.tag JOIN tag_categories c ON c.key=o.category
        ORDER BY length(f.path),f.path,d.tag""").fetchall()
    single={}; multi=set()
    for r in rows:
        if directory!=r['path'] and not (r['inherit'] and is_under(directory,r['path'])): continue
        if r['mode']=='single': single[r['category']]=r['tag']
        else: multi.add(r['tag'])
    return sorted(multi | set(single.values()))


def save_folder_preferences(db,path,watch,inherit,tags):
    path=normpath(path)
    with db:
        db.execute('INSERT INTO folder_preferences VALUES(?,?,?) ON CONFLICT(path) DO UPDATE SET watch=excluded.watch,inherit=excluded.inherit',(path,int(watch),int(inherit)))
        db.execute('DELETE FROM folder_defaults WHERE path=?',(path,))
        db.executemany('INSERT INTO folder_defaults VALUES(?,?)',[(path,t) for t in set(tags)])


def apply_folder_defaults(db,digest,path):
    # Only called for genuinely new hashes. Existing records are never retagged by scans.
    tags=folder_defaults_for(db,path)
    db.executemany('INSERT OR IGNORE INTO tags VALUES(?,?)',[(digest,t) for t in tags])
    return len(tags)


def relocate_root(db,old,new):
    old,new=normpath(old),normpath(new)
    if old==new: return
    if is_under(old,new) or is_under(new,old): raise ValueError('Choose a separate destination, not a parent or child of the old folder.')
    if not os.path.isdir(new): raise ValueError('Destination folder is unavailable.')
    if is_under(new,DATA): raise ValueError('Choose an original image folder, not the archive cache.')
    with db:
        if not db.execute('SELECT 1 FROM roots WHERE path=?',(old,)).fetchone(): raise ValueError('Select an indexed root.')
        db.execute('INSERT OR IGNORE INTO roots VALUES(?)',(new,))
        for r in db.execute('SELECT * FROM folder_preferences').fetchall():
            if not is_under(r['path'],old): continue
            dest=normpath(os.path.join(new,os.path.relpath(r['path'],old)))
            if not db.execute('SELECT 1 FROM folder_preferences WHERE path=?',(dest,)).fetchone():
                db.execute('INSERT INTO folder_preferences VALUES(?,?,?)',(dest,r['watch'],r['inherit']))
                db.execute('INSERT INTO folder_defaults(path,tag) SELECT ?,tag FROM folder_defaults WHERE path=?',(dest,r['path']))
        db.execute('DELETE FROM roots WHERE path=?',(old,))
        remaining=[r['path'] for r in db.execute('SELECT path FROM roots')]
        db.executemany('UPDATE paths SET present=0 WHERE path=?',[(r['path'],) for r in db.execute('SELECT path FROM paths WHERE present=1') if not any(is_under(r['path'],x) for x in remaining)])
        for r in db.execute('SELECT path FROM folder_preferences').fetchall():
            if not any(is_under(r['path'],x) for x in remaining): db.execute('DELETE FROM folder_preferences WHERE path=?',(r['path'],))


def scan_roots(db, roots, progress=lambda s: None, cancelled=lambda: False):
    scanned=errors=autotags=0
    for root in roots:
        if cancelled(): break
        root=normpath(root)
        if not os.path.isdir(root):
            errors+=1; progress('Unavailable folder: '+root)
            # Preserve all metadata; do not pretend disconnected files are available.
            with db:
                db.executemany('UPDATE paths SET present=0 WHERE path=?',[(r['path'],) for r in db.execute('SELECT path FROM paths WHERE present=1') if is_under(r['path'],root)])
            continue
        seen=set(); incomplete=False
        def walk_error(exc):
            nonlocal incomplete,errors
            incomplete=True; errors+=1
        for directory,dirs,names in os.walk(root,onerror=walk_error,followlinks=False):
            dirs[:]=[d for d in dirs if not is_under(os.path.join(directory,d),DATA)]
            if cancelled(): incomplete=True; break
            for name in names:
                if cancelled(): incomplete=True; break
                if Path(name).suffix.lower() not in EXTENSIONS: continue
                path=normpath(os.path.join(directory,name))
                if is_under(path,DATA) or path in seen: continue
                seen.add(path)
                try:
                    stat=os.stat(path); created=getattr(stat,'st_birthtime_ns',None)
                    if created is None and hasattr(stat,'st_birthtime'): created=int(stat.st_birthtime*1_000_000_000)
                    previous=db.execute('SELECT hash,size,mtime,present,created FROM paths WHERE path=?',(path,)).fetchone()
                    if previous and previous['size']==stat.st_size and previous['mtime']==stat.st_mtime_ns and thumb_path(previous['hash']).is_file():
                        if not previous['present'] or previous['created']!=created:
                            with db: db.execute('UPDATE paths SET present=1,created=? WHERE path=?',(created,path))
                    else:
                        digest=fingerprint(path)
                        known=db.execute('SELECT hash FROM images WHERE hash=?',(digest,)).fetchone()
                        dimensions=inspect_image(path,digest) if not known or not thumb_path(digest).is_file() else None
                        after=os.stat(path)
                        if (after.st_size,after.st_mtime_ns)!=(stat.st_size,stat.st_mtime_ns): raise OSError('File changed during scan')
                        with db:
                            if dimensions:
                                cur=db.execute('INSERT OR IGNORE INTO images(hash,width,height) VALUES(?,?,?)',(digest,*dimensions))
                                if cur.rowcount: autotags+=apply_folder_defaults(db,digest,path)
                            db.execute("""INSERT INTO paths(path,hash,size,mtime,present,created) VALUES(?,?,?,?,1,?)
                                ON CONFLICT(path) DO UPDATE SET hash=excluded.hash,size=excluded.size,mtime=excluded.mtime,present=1,created=excluded.created""",(path,digest,stat.st_size,stat.st_mtime_ns,created))
                    scanned+=1
                except (OSError,ValueError,Image.DecompressionBombError,SyntaxError): errors+=1
                if (scanned+errors)%25==0: progress(f'Indexed {scanned:,} files · {autotags:,} default tags · {errors} skipped')
        if not incomplete:
            with db:
                db.executemany('UPDATE paths SET present=0 WHERE path=?',[(r['path'],) for r in db.execute('SELECT path FROM paths WHERE present=1') if is_under(r['path'],root) and r['path'] not in seen])
    return scanned,errors


class Scanner(QThread):
    progress=Signal(str); result=Signal(int,int); failure=Signal(str)
    def __init__(self,roots):
        super().__init__(); self.roots=roots
    def run(self):
        db=None
        try:
            db=connect(); count,errors=scan_roots(db,self.roots,self.progress.emit,self.isInterruptionRequested); self.result.emit(count,errors)
        except Exception as exc: self.failure.emit(str(exc))
        finally:
            if db is not None: db.close()


class FolderEvents(FileSystemEventHandler):
    def __init__(self,root,notify):
        super().__init__(); self.root=root; self.notify=notify
    def on_any_event(self,event):
        if event.event_type not in ('created','deleted','modified','moved','closed'): return
        # Directory modifications are noisy; create/delete/move still matter.
        if event.is_directory and event.event_type in ('modified','closed'): return
        paths=[event.src_path,getattr(event,'dest_path','')]
        if any(p and not is_under(p,DATA) and (event.is_directory or Path(p).suffix.lower() in EXTENSIONS) for p in paths): self.notify(self.root)


def normalize_tag(tag):
    return '_'.join(tag.strip().lower().split())



def display_name(key):
    return key.replace('_', ' ').title()


def initialize_categories(db):
    # Additive migration: never rewrite the original tag assignments.
    with db:
        if not db.execute("SELECT 1 FROM archive_settings WHERE key='categories_v1'").fetchone():
            db.executemany('INSERT OR IGNORE INTO tag_categories VALUES(?,?,?)', [
                ('universe','Universe','single'), ('type','Type','multi'), ('character','Character','multi')])
            db.executemany('INSERT OR IGNORE INTO tag_options VALUES(?,?,?)', [
                ('type:environment','type','Environment'), ('type:character','type','Character'),
                ('type:character_card','type','Card')])
            db.execute("INSERT INTO archive_settings VALUES('categories_v1','1')")
        for row in db.execute("SELECT DISTINCT tag FROM tags WHERE instr(tag,':')>0").fetchall():
            register_tag(db,row['tag'])
        if not db.execute("SELECT 1 FROM archive_settings WHERE key='starter_tags_v022'").fetchone():
            seed_starter_tags(db)
            db.execute("INSERT INTO archive_settings VALUES('starter_tags_v022','1')")


def register_tag(db, tag):
    key, sep, value = tag.partition(':')
    if not sep or not key or not value or key == 'file':
        return
    db.execute('INSERT OR IGNORE INTO tag_categories VALUES(?,?,?)', (key,display_name(key),'multi'))
    db.execute('INSERT OR IGNORE INTO tag_options VALUES(?,?,?)', (tag,key,display_name(value)))


# Display labels and established aliases. Existing keys remain valid for search.
STARTER_TAGS = {
    'universe': [], 'character': [], 'story': [], 'race': [],
    'environment': [(v,normalize_tag(v)) for v in ['Forest','Castle','City','Swamp','Settlement','Village','Interior','Exterior','Library','Study','Throne Room','Dungeon','Ruins','Cavern','Mountains','Sea','Coast','Road','Battlefield','Desert','Plains']],
    'type': [('Character','character'),('Environment','environment'),('Card','character_card','card'),('Object','object'),('Creature','creature'),('Map','map'),('Group','group'),('Symbol','symbol')],
    'purpose': [(v,normalize_tag(v)) for v in ['Audiobook Illustration','Thumbnail','Concept Art','Reference','Character Design','Location Design','Cover Art','Banner','Profile Picture']],
}


def seed_starter_tags(db):
    for key, entries in STARTER_TAGS.items():
        db.execute('INSERT OR IGNORE INTO tag_categories VALUES(?,?,?)',
                   (key,display_name(key),'single' if key=='universe' else 'multi'))
        for label, *aliases in entries:
            keys=[key+':'+v for v in aliases]
            existing=db.execute('SELECT tag,label FROM tag_options WHERE category=?',(key,)).fetchall()
            matches=[r for r in existing if r['tag'] in keys or r['label'].casefold()==label.casefold()]
            if not matches:
                db.execute('INSERT OR IGNORE INTO tag_options VALUES(?,?,?)',(keys[0],key,label))
            else:
                # Prefer the original stable identifier, including the old short universe key.
                chosen=next((r for k in keys for r in matches if r['tag']==k),matches[0])
                if key=='universe':
                    # Consolidate only clear synonyms of a universe, without losing assignments.
                    db.execute('UPDATE tag_options SET label=? WHERE tag=?',(label,chosen['tag']))
                    for other in matches:
                        if other['tag']==chosen['tag']: continue
                        db.execute('INSERT OR IGNORE INTO tags(hash,tag) SELECT hash,? FROM tags WHERE tag=?',(chosen['tag'],other['tag']))
                        db.execute('DELETE FROM tags WHERE tag=?',(other['tag'],))
                        db.execute('DELETE FROM tag_options WHERE tag=?',(other['tag'],))
                elif chosen['label'].casefold() in aliases and chosen['tag'] != key+':'+normalize_tag(label):
                    # Preserve the key, but make obvious abbreviated names readable.
                    db.execute('UPDATE tag_options SET label=? WHERE tag=?',(label,chosen['tag']))


def delete_library_tag(db, tag):
    with db:
        preserve_lore_gallery(db,tag)
        db.execute('DELETE FROM tags WHERE tag=?',(tag,))
        db.execute('DELETE FROM tag_options WHERE tag=?',(tag,))
        db.execute('DELETE FROM recent_tags WHERE tag=?',(tag,))


def delete_library_category(db, key):
    with db:
        for r in db.execute('SELECT tag FROM tag_options WHERE category=?',(key,)).fetchall(): preserve_lore_gallery(db,r['tag'])
        db.execute('DELETE FROM tags WHERE tag IN (SELECT tag FROM tag_options WHERE category=?)',(key,))
        db.execute('DELETE FROM tag_options WHERE category=?',(key,))
        db.execute('DELETE FROM tag_categories WHERE key=?',(key,))


def category_options(db, key):
    return db.execute('SELECT tag,label FROM tag_options WHERE category=? ORDER BY label COLLATE NOCASE,tag',(key,)).fetchall()


def set_category(db, ids, key, tag):
    # Replaces only the selected category, for the selected images.
    with db:
        db.executemany('DELETE FROM tags WHERE hash=? AND tag IN (SELECT tag FROM tag_options WHERE category=?)',[(i,key) for i in ids])
        if tag is not None:
            db.executemany('INSERT OR IGNORE INTO tags VALUES(?,?)',[(i,tag) for i in ids])


def set_option(db, ids, tag, checked):
    with db:
        sql = 'INSERT OR IGNORE INTO tags VALUES(?,?)' if checked else 'DELETE FROM tags WHERE hash=? AND tag=?'
        db.executemany(sql,[(i,tag) for i in ids])


def resolve_tag(db, tag):
    # Existing exact IDs take priority; use the display name or known synonyms otherwise.
    if db.execute('SELECT 1 FROM tag_options WHERE tag=?',(tag,)).fetchone(): return tag
    alias=db.execute('SELECT tag FROM tag_aliases WHERE alias=?',(tag,)).fetchone()
    if alias: return alias['tag']
    key, sep, value=tag.partition(':')
    if not sep: return tag
    options=db.execute('SELECT tag,label FROM tag_options WHERE category=?',(key,)).fetchall()
    for row in options:
        if normalize_tag(row['label'])==value: return row['tag']
    for label,*aliases in STARTER_TAGS.get(key,[]):
        if value in aliases or value==normalize_tag(label):
            for row in options:
                if row['tag'] in [key+':'+a for a in aliases] or row['label'].casefold()==label.casefold():
                    return row['tag']
    return tag


def assign_tags(db, ids, tags):
    tags={resolve_tag(db,t) for t in tags}
    # Keep the old free-text workflow; enforce single-choice categories there too.
    with db:
        for tag in tags:
            register_tag(db,tag)
        single = {}
        for tag in tags:
            key = tag.partition(':')[0]
            row=db.execute("SELECT c.key FROM tag_options o JOIN tag_categories c ON c.key=o.category WHERE o.tag=? AND c.mode='single'",(tag,)).fetchone()
            if row:
                if key in single and single[key]!=tag:
                    raise ValueError('Only one option can be assigned for '+key+'.')
                single[key]=tag
        for key in single:
            db.executemany('DELETE FROM tags WHERE hash=? AND tag IN (SELECT tag FROM tag_options WHERE category=?)',[(i,key) for i in ids])
        db.executemany('INSERT OR IGNORE INTO tags VALUES(?,?)',[(i,t) for i in ids for t in tags])


def change_category_mode(db, key, mode):
    if mode=='single':
        conflict=db.execute('''SELECT 1 FROM tags t JOIN tag_options o ON o.tag=t.tag
            WHERE o.category=? GROUP BY t.hash HAVING count(*)>1 LIMIT 1''',(key,)).fetchone()
        if conflict:
            raise ValueError('Some images already have multiple options in this category. Remove the extra assignments before switching to single choice.')
    with db:
        db.execute('UPDATE tag_categories SET mode=? WHERE key=?',(mode,key))


def save_aliases(db,tag,aliases):
    category=tag.partition(':')[0]; clean=set()
    for raw in aliases:
        alias=normalize_tag(raw)
        if not alias: continue
        if ':' not in alias: alias=category+':'+alias
        if alias==tag or alias.partition(':')[0]!=category or any(c in alias for c in ('"',"'",',',chr(92))): raise ValueError('Use a distinct alias in the same category without quotes or commas.')
        if db.execute('SELECT 1 FROM tag_options WHERE tag=? UNION SELECT 1 FROM tags WHERE tag=?',(alias,alias)).fetchone(): raise ValueError('Alias is an existing tag: '+alias)
        resolved=resolve_tag(db,alias)
        if resolved not in (alias,tag): raise ValueError('Alias already refers to another tag: '+alias)
        clean.add(alias)
    with db:
        db.execute('DELETE FROM tag_aliases WHERE tag=?',(tag,))
        db.executemany('INSERT INTO tag_aliases VALUES(?,?)',[(a,tag) for a in clean])


def merge_tag(db,source,target):
    rows=db.execute('SELECT tag,category FROM tag_options WHERE tag IN (?,?)',(source,target)).fetchall()
    if len(rows)!=2 or rows[0]['category']!=rows[1]['category']: raise ValueError('Choose two distinct tags in the same category.')
    with db:
        preserve_lore_gallery(db,source)
        db.execute('INSERT OR IGNORE INTO tags(hash,tag) SELECT hash,? FROM tags WHERE tag=?',(target,source))
        db.execute('DELETE FROM tags WHERE tag=?',(source,))
        for table,key in [('folder_defaults','path'),('filename_rules','pattern')]:
            db.execute(f'INSERT OR IGNORE INTO {table}({key},tag) SELECT {key},? FROM {table} WHERE tag=?',(target,source))
        db.execute('UPDATE tag_aliases SET tag=? WHERE tag=?',(target,source))
        old_profile=db.execute('SELECT id FROM lore_entries WHERE tag=?',(source,)).fetchone()
        new_profile=db.execute('SELECT id FROM lore_entries WHERE tag=?',(target,)).fetchone()
        if old_profile:
            if not new_profile: db.execute('UPDATE lore_entries SET tag=? WHERE id=?',(target,old_profile['id']))
            else:
                # Preserve both written entries instead of silently merging conflicting lore.
                db.execute('INSERT OR IGNORE INTO lore_links VALUES(?,?,?)',(old_profile['id'],new_profile['id'],'Merged tag → related profile'))
        db.execute('DELETE FROM tag_options WHERE tag=?',(source,))
        db.execute('INSERT OR REPLACE INTO tag_aliases VALUES(?,?)',(source,target))
        db.execute('DELETE FROM recent_tags WHERE tag=?',(source,))


def tag_catalog(db):
    return db.execute("""SELECT t.tag, o.category, coalesce(o.label,t.tag) label, count(a.hash) n
        FROM (SELECT tag FROM tags UNION SELECT tag FROM tag_options) t
        LEFT JOIN tag_options o ON o.tag=t.tag LEFT JOIN tags a ON a.tag=t.tag
        GROUP BY t.tag,o.category,o.label ORDER BY coalesce(o.label,t.tag) COLLATE NOCASE,t.tag""").fetchall()


def save_search(db,name,state):
    if not name.strip(): raise ValueError('Enter a name.')
    with db: db.execute('INSERT INTO saved_searches VALUES(?,?) ON CONFLICT(name) DO UPDATE SET state=excluded.state',(name.strip(),json.dumps(state)))


class TagManager(QDialog):
    def __init__(self, db, parent=None):
        super().__init__(parent); self.db=db
        self.setWindowTitle('SolarArchive · Tag manager'); self.resize(710,460)
        outer=QVBoxLayout(self)
        intro=QLabel('Create categories and their reusable options. Choose a dropdown for exclusive categories or checkboxes for multiple selections.'); intro.setWordWrap(True); outer.addWidget(intro)
        columns=QHBoxLayout(); outer.addLayout(columns,1)
        left=QVBoxLayout(); columns.addLayout(left,1)
        left.addWidget(QLabel('CATEGORIES'))
        self.categories=QListWidget(); left.addWidget(self.categories,1)
        add=QPushButton('+ New category'); add.clicked.connect(self.add_category); left.addWidget(add)
        rename=QPushButton('Rename category'); rename.clicked.connect(self.rename_category); left.addWidget(rename)
        self.delete_cat=QPushButton('Delete category…'); self.delete_cat.clicked.connect(self.delete_category); left.addWidget(self.delete_cat)
        right=QVBoxLayout(); columns.addLayout(right,2)
        right.addWidget(QLabel('SELECTION STYLE'))
        self.mode=QComboBox(); self.mode.addItem('Single choice · dropdown','single'); self.mode.addItem('Multiple choice · checkboxes','multi'); right.addWidget(self.mode)
        right.addWidget(QLabel('SUB-TAGS / OPTIONS'))
        self.options=QListWidget(); right.addWidget(self.options,1)
        add_opt=QPushButton('+ Add sub-tag'); add_opt.clicked.connect(self.add_option); right.addWidget(add_opt)
        rename_opt=QPushButton('Rename option label'); rename_opt.clicked.connect(self.rename_option); right.addWidget(rename_opt)
        delete_opt=QPushButton('Delete selected tag…'); delete_opt.clicked.connect(self.delete_option); right.addWidget(delete_opt)
        merge=QPushButton('Merge into another tag…'); merge.clicked.connect(self.merge_option); right.addWidget(merge)
        alias=QPushButton('Manage aliases…'); alias.clicked.connect(self.manage_aliases); right.addWidget(alias)
        self.add_opt=add_opt; self.rename_opt=rename_opt; self.rename_cat=rename
        note=QLabel('Renaming changes the display label only. Existing search tags and assignments stay intact.'); note.setWordWrap(True); outer.addWidget(note)
        close=QPushButton('Done'); close.setObjectName('primary'); close.clicked.connect(self.accept); outer.addWidget(close)
        self.categories.currentItemChanged.connect(self.load_category); self.mode.currentIndexChanged.connect(self.mode_changed)
        self.reload()

    def key(self):
        item=self.categories.currentItem(); return item.data(Qt.ItemDataRole.UserRole) if item else None

    def reload(self,key=None):
        key=key or self.key(); self.categories.blockSignals(True); self.categories.clear()
        for row in self.db.execute('SELECT * FROM tag_categories ORDER BY label COLLATE NOCASE'):
            item=QListWidgetItem(row['label']); item.setData(Qt.ItemDataRole.UserRole,row['key']); self.categories.addItem(item)
            if row['key']==key: self.categories.setCurrentItem(item)
        item=QListWidgetItem('Uncategorized'); item.setData(Qt.ItemDataRole.UserRole,'__uncategorized__'); self.categories.addItem(item)
        if key=='__uncategorized__': self.categories.setCurrentItem(item)
        if self.categories.currentRow()<0 and self.categories.count(): self.categories.setCurrentRow(0)
        self.categories.blockSignals(False); self.load_category()

    def load_category(self,*_):
        self.options.clear(); key=self.key(); regular=bool(key) and key!='__uncategorized__'
        self.mode.setEnabled(regular); self.add_opt.setEnabled(regular); self.rename_opt.setEnabled(regular)
        self.rename_cat.setEnabled(regular); self.delete_cat.setEnabled(regular)
        if not key: return
        if not regular:
            for row in self.db.execute('SELECT DISTINCT tag FROM tags WHERE tag NOT IN (SELECT tag FROM tag_options) ORDER BY tag'):
                item=QListWidgetItem(row['tag']); item.setData(Qt.ItemDataRole.UserRole,row['tag']); self.options.addItem(item)
            return
        row=self.db.execute('SELECT mode FROM tag_categories WHERE key=?',(key,)).fetchone()
        self.mode.blockSignals(True); self.mode.setCurrentIndex(self.mode.findData(row['mode'])); self.mode.blockSignals(False)
        for row in category_options(self.db,key):
            item=QListWidgetItem(row['label']); item.setData(Qt.ItemDataRole.UserRole,row['tag']); item.setToolTip(row['tag']); self.options.addItem(item)

    def add_category(self):
        label,ok=QInputDialog.getText(self,'New category','Category name (e.g. Story):')
        if not ok or not label.strip(): return
        key=normalize_tag(label)
        if chr(92) in key or ':' in key or key.startswith('-') or key in ('file','__uncategorized__') or any(c in key for c in ('\"',"'",',')):
            QMessageBox.warning(self,'Invalid name','Use a simple category name without punctuation.'); return
        if self.db.execute('SELECT 1 FROM tag_categories WHERE key=?',(key,)).fetchone():
            QMessageBox.information(self,'Already exists','A category with that name already exists.'); return
        style,ok=QInputDialog.getItem(self,'Selection style','How should images be tagged?', ['Multiple choice · checkboxes','Single choice · dropdown'],0,False)
        if not ok: return
        with self.db: self.db.execute('INSERT INTO tag_categories VALUES(?,?,?)',(key,label.strip(),'single' if style.startswith('Single') else 'multi'))
        self.reload(key)

    def add_option(self):
        key=self.key()
        if not key: return
        label,ok=QInputDialog.getText(self,'New sub-tag','Option name:')
        if not ok or not label.strip(): return
        value=normalize_tag(label)
        if chr(92) in value or any(c in value for c in (':',',', '\"', "'")):
            QMessageBox.warning(self,'Invalid name','Use a simple option name without colons, commas or quotes.'); return
        tag=resolve_tag(self.db,key+':'+value)
        if self.db.execute('SELECT 1 FROM tag_options WHERE tag=? OR (category=? AND lower(label)=lower(?))',(tag,key,label.strip())).fetchone():
            QMessageBox.information(self,'Already exists','That option already exists.'); return
        with self.db: self.db.execute('INSERT INTO tag_options VALUES(?,?,?)',(tag,key,label.strip()))
        self.load_category()

    def rename_category(self):
        key=self.key()
        if not key: return
        label,ok=QInputDialog.getText(self,'Rename category','Display name:',text=self.categories.currentItem().text())
        if ok and label.strip():
            with self.db: self.db.execute('UPDATE tag_categories SET label=? WHERE key=?',(label.strip(),key))
            self.reload(key)

    def rename_option(self):
        item=self.options.currentItem()
        if not item: return
        label,ok=QInputDialog.getText(self,'Rename option','Display name:',text=item.text())
        if ok and label.strip():
            with self.db: self.db.execute('UPDATE tag_options SET label=? WHERE tag=?',(label.strip(),item.data(Qt.ItemDataRole.UserRole)))
            self.load_category()

    def delete_option(self):
        item=self.options.currentItem()
        if not item: return
        tag=item.data(Qt.ItemDataRole.UserRole)
        n=self.db.execute('SELECT count(*) FROM tags WHERE tag=?',(tag,)).fetchone()[0]
        answer=QMessageBox.question(self,'Delete tag?',f'Delete "{item.text()}" from the tag library and remove its assignments from {n} image(s)? No image files will be changed.',QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
        if answer==QMessageBox.StandardButton.Yes:
            delete_library_tag(self.db,tag); self.load_category()

    def delete_category(self):
        key=self.key()
        if not key or key=='__uncategorized__': return
        n=self.db.execute('SELECT count(*) FROM tag_options WHERE category=?',(key,)).fetchone()[0]
        answer=QMessageBox.question(self,'Delete category?',f'Delete "{self.categories.currentItem().text()}" and all {n} of its sub-tags and image assignments? No image files will be changed.',QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
        if answer==QMessageBox.StandardButton.Yes:
            delete_library_category(self.db,key); self.reload()

    def merge_option(self):
        item=self.options.currentItem(); key=self.key()
        if not item or not key or key=='__uncategorized__': return
        source=item.data(Qt.ItemDataRole.UserRole)
        options={r['label']+'  ['+r['tag']+']':r['tag'] for r in category_options(self.db,key) if r['tag']!=source}
        if not options: return
        label,ok=QInputDialog.getItem(self,'Merge tags','Merge into (same category):',list(options),0,False)
        if not ok: return
        if QMessageBox.question(self,'Confirm merge',f'Merge {source} into {options[label]}? Assignments and folder/filename rules will be combined; the old key becomes an alias.',QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)!=QMessageBox.StandardButton.Yes: return
        try: merge_tag(self.db,source,options[label]); self.load_category()
        except (ValueError,sqlite3.Error) as exc: QMessageBox.warning(self,'Merge failed',str(exc))

    def manage_aliases(self):
        item=self.options.currentItem()
        if not item or self.key()=='__uncategorized__': return
        tag=item.data(Qt.ItemDataRole.UserRole)
        old=[r[0] for r in self.db.execute('SELECT alias FROM tag_aliases WHERE tag=? ORDER BY alias',(tag,))]
        value,ok=QInputDialog.getMultiLineText(self,'Search aliases','One alias per line (category prefix optional). Remove a line to delete that alias.', '\n'.join(old))
        if not ok: return
        try: save_aliases(self.db,tag,value.splitlines())
        except (ValueError,sqlite3.Error) as exc: QMessageBox.warning(self,'Aliases not saved',str(exc))

    def mode_changed(self,*_):
        key=self.key()
        if not key: return
        try: change_category_mode(self.db,key,self.mode.currentData())
        except ValueError as exc:
            QMessageBox.warning(self,'Cannot change selection style',str(exc)); self.load_category()


def search_query(text, missing=False, favorites=False, show_hidden=False, db=None, mode='all'):
    clauses = []
    if not show_hidden:
        clauses.append('NOT EXISTS (SELECT 1 FROM hidden_images h WHERE h.hash=i.hash)')
    params = []
    if not missing:
        clauses.append('EXISTS (SELECT 1 FROM paths p WHERE p.hash=i.hash AND p.present=1)')
    if favorites:
        clauses.append("EXISTS (SELECT 1 FROM tags t WHERE t.hash=i.hash AND t.tag='favorite')")
    positives=[]; positive_params=[]
    for token in shlex.split(text):
        negative = token.startswith('-') and len(token)>1
        term = token[1:] if negative else token
        if term.lower().startswith('file:'):
            term = term[5:]
            clause = 'EXISTS (SELECT 1 FROM paths p WHERE p.hash=i.hash AND instr(lower(p.path),lower(?))>0)'
        else:
            term = normalize_tag(term)
            if db is not None: term=resolve_tag(db,term)
            clause = 'EXISTS (SELECT 1 FROM tags t WHERE t.hash=i.hash AND t.tag=?)'
        if not negative and mode=='any':
            positives.append(clause); positive_params.append(term)
        else:
            clauses.append(('NOT ' if negative else '') + clause); params.append(term)
    if positives:
        clauses.append('('+' OR '.join(positives)+')'); params.extend(positive_params)
    return (' WHERE ' + ' AND '.join(clauses) if clauses else ''), params



def organization_query(text,missing,favorites,show_hidden,db,folder=None,smart='all',mode='all',filters=None):
    where,params=search_query(text,missing or smart in ('missing','hidden'),favorites or smart=='favorites',show_hidden or smart=='hidden',db,mode)
    clauses=[]
    if folder:
        root=normpath(folder); prefix=root.rstrip(os.sep)+os.sep
        clauses.append('EXISTS (SELECT 1 FROM paths p WHERE p.hash=i.hash '+('' if missing or smart in ('missing','hidden') else 'AND p.present=1 ')+'AND substr(p.path,1,?)=?)')
        params.extend([len(prefix),prefix])
    extra={
        'recent': "i.added>=datetime('now','-7 days')",
        'untagged': 'NOT EXISTS (SELECT 1 FROM tags t WHERE t.hash=i.hash)',
        'unidentified': "EXISTS (SELECT 1 FROM tags t WHERE t.hash=i.hash AND t.tag IN ('type:character','type:character_card','type:card')) AND NOT EXISTS (SELECT 1 FROM tags t JOIN tag_options o ON o.tag=t.tag WHERE t.hash=i.hash AND o.category='character')",
        'canonical': "EXISTS (SELECT 1 FROM tags t WHERE t.hash=i.hash AND t.tag='canonical_reference')",
        'missing': 'NOT EXISTS (SELECT 1 FROM paths p WHERE p.hash=i.hash AND p.present=1)',
        'hidden': 'EXISTS (SELECT 1 FROM hidden_images h WHERE h.hash=i.hash)',
    }.get(smart)
    if extra: clauses.append(extra)
    f=filters or {}
    orientation={'landscape':'i.width>i.height','portrait':'i.height>i.width','square':'i.width=i.height'}.get(f.get('orientation'))
    if orientation: clauses.append(orientation)
    for dim in ('width','height'):
        if f.get(dim,0)>0: clauses.append('i.'+dim+'>=?'); params.append(int(f[dim]))
    fmt=f.get('format','')
    if fmt:
        extensions=['.jpg','.jpeg'] if fmt=='jpeg' else ['.tif','.tiff'] if fmt=='tiff' else ['.'+fmt]
        clauses.append('EXISTS (SELECT 1 FROM paths p WHERE p.hash=i.hash '+('' if missing or smart in ('missing','hidden') else 'AND p.present=1 ')+'AND ('+' OR '.join('lower(substr(p.path,-?))=?' for _ in extensions)+'))')
        for ext in extensions: params.extend([len(ext),ext])
    if f.get('category'):
        clauses.append('NOT EXISTS (SELECT 1 FROM tags t JOIN tag_options o ON o.tag=t.tag WHERE t.hash=i.hash AND o.category=?)'); params.append(f['category'])
    if clauses: where+=(' AND ' if where else ' WHERE ')+' AND '.join('('+c+')' for c in clauses)
    return where,params


def filename_key(value):
    return re.sub(r'[^\w]+',' ',value.casefold().replace('_',' ')).strip()


def filename_suggestions(db,path):
    name=filename_key(Path(path).stem); compact=name.replace(' ',''); words=' '+name+' '
    result=set()
    for r in db.execute('SELECT pattern,tag FROM filename_rules'):
        pattern=filename_key(r['pattern'])
        if pattern and pattern in name: result.add(r['tag'])
    for r in db.execute("SELECT tag,label,category FROM tag_options WHERE category IN ('character','story','environment','purpose')"):
        label=filename_key(r['label']); key=filename_key(r['tag'].partition(':')[2])
        aliases={label,key}
        aliases.update(filename_key(a['alias'].partition(':')[2]) for a in db.execute('SELECT alias FROM tag_aliases WHERE tag=?',(r['tag'],)))
        for title,*vals in STARTER_TAGS.get(r['category'],[]):
            if r['tag'].partition(':')[2] in vals or title.casefold()==r['label'].casefold(): aliases.update(filename_key(v) for v in vals)
        for alias in aliases:
            if not alias or len(alias)<3: continue
            if (' '+alias+' ' in words) or (len(alias.replace(' ',''))>=5 and alias.replace(' ','')==compact): result.add(r['tag']); break
    return sorted(result)


class FolderRuleDialog(QDialog):
    def __init__(self,db,path,is_root,parent=None):
        super().__init__(parent); self.db=db; self.path=path; self.is_root=is_root; self.controls=[]
        self.setWindowTitle('Folder settings'); self.resize(520,660)
        outer=QVBoxLayout(self); label=QLabel(path); label.setWordWrap(True); outer.addWidget(label)
        old=db.execute('SELECT * FROM folder_preferences WHERE path=?',(path,)).fetchone()
        assigned={r['tag'] for r in db.execute('SELECT tag FROM folder_defaults WHERE path=?',(path,))}
        self.watch=QCheckBox('Monitor indexed folder for changes'); self.watch.setChecked(bool(old['watch']) if old else True); self.watch.setEnabled(is_root); outer.addWidget(self.watch)
        self.inherit=QCheckBox('Apply default tags to subfolders'); self.inherit.setChecked(bool(old['inherit']) if old else True); outer.addWidget(self.inherit)
        note=QLabel('Defaults apply only to newly discovered image content. Existing tags are never overwritten. For single-choice categories, the nearest applicable folder wins.'); note.setWordWrap(True); outer.addWidget(note)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); panel=QWidget(); layout=QVBoxLayout(panel); scroll.setWidget(panel); outer.addWidget(scroll,1)
        for cat in db.execute("SELECT * FROM tag_categories ORDER BY CASE key WHEN 'universe' THEN 0 WHEN 'type' THEN 1 ELSE 2 END,label"):
            group=QGroupBox(cat['label']); box=QVBoxLayout(group); options=category_options(db,cat['key'])
            if cat['mode']=='single':
                combo=QComboBox(); combo.addItem('No default',None)
                for r in options: combo.addItem(r['label'],r['tag'])
                for tag in assigned:
                    idx=combo.findData(tag)
                    if idx>=0: combo.setCurrentIndex(idx)
                self.controls.append((combo,None)); box.addWidget(combo)
            else:
                for r in options:
                    cb=QCheckBox(r['label']); cb.setChecked(r['tag'] in assigned); self.controls.append((cb,r['tag'])); box.addWidget(cb)
            layout.addWidget(group)
        layout.addStretch(); buttons=QHBoxLayout(); save=QPushButton('Save settings'); save.setObjectName('primary'); save.clicked.connect(self.save); buttons.addWidget(save); cancel=QPushButton('Cancel'); cancel.clicked.connect(self.reject); buttons.addWidget(cancel); outer.addLayout(buttons)
    def save(self):
        tags=[]
        for widget,tag in self.controls:
            if tag is None:
                if widget.currentData(): tags.append(widget.currentData())
            elif widget.isChecked(): tags.append(tag)
        save_folder_preferences(self.db,self.path,self.watch.isChecked(),self.inherit.isChecked(),tags); self.accept()


class FilenameRuleDialog(QDialog):
    def __init__(self,db,parent=None):
        super().__init__(parent); self.db=db; self.setWindowTitle('Filename suggestion rules'); self.resize(600,420)
        lay=QVBoxLayout(self); label=QLabel('One rule per line: filename text = existing tag. Matching is case-insensitive; rules only suggest tags, never assign them. Built-in suggestions also match known character, story, environment and purpose names.'); label.setWordWrap(True); lay.addWidget(label)
        self.edit=QPlainTextEdit(); self.edit.setPlaceholderText('scholarbones = character:scholar_bones\nthumbnail = purpose:thumbnail'); self.edit.setPlainText('\n'.join(r['pattern']+' = '+r['tag'] for r in db.execute('SELECT * FROM filename_rules ORDER BY pattern,tag'))); lay.addWidget(self.edit,1)
        row=QHBoxLayout(); save=QPushButton('Save'); save.clicked.connect(self.save); row.addWidget(save); cancel=QPushButton('Cancel'); cancel.clicked.connect(self.reject); row.addWidget(cancel); lay.addLayout(row)
    def save(self):
        rules=[]
        for n,line in enumerate(self.edit.toPlainText().splitlines(),1):
            if not line.strip(): continue
            pattern,sep,tag=line.partition('='); pattern=pattern.strip(); tag=resolve_tag(self.db,normalize_tag(tag))
            if not sep or not filename_key(pattern) or not self.db.execute('SELECT 1 FROM tag_options WHERE tag=?',(tag,)).fetchone():
                QMessageBox.warning(self,'Invalid rule',f'Line {n}: use filename text = an existing namespaced tag.'); return
            rules.append((pattern,tag))
        with self.db:
            self.db.execute('DELETE FROM filename_rules'); self.db.executemany('INSERT OR IGNORE INTO filename_rules VALUES(?,?)',rules)
        self.accept()


STYLE = '''
QWidget {background:#18191c;color:#e4e2dd;font-family:Segoe UI;font-size:12px;}
QLabel#brand {color:#e1b965;font-size:25px;font-weight:700;}
QLabel#heading {color:#d6b36a;font-size:13px;font-weight:600;}
QLineEdit,QComboBox,QListWidget,QTreeWidget {background:#212226;border:1px solid #393a3e;border-radius:5px;padding:6px;}
QLineEdit:focus {border:1px solid #d6b36a;}
QPushButton {background:#292a2e;border:1px solid #444348;border-radius:5px;padding:8px 12px;}
QPushButton:hover {background:#39352d;border-color:#d6b36a;}
QPushButton:disabled {color:#777;background:#222326;}
QPushButton#primary {background:#d6b36a;color:#18191c;font-weight:600;border:none;}
QListWidget::item:selected,QTreeWidget::item:selected {background:#54472e;color:#fff0c7;}
QListWidget::item:hover,QTreeWidget::item:hover {background:#333138;}
QSplitter::handle {background:#34353a;}
QScrollArea {border:1px solid #393a3e;border-radius:5px;}
QGroupBox {border:1px solid #393a3e;border-radius:5px;margin-top:12px;padding-top:8px;font-weight:600;color:#d6b36a;}
QGroupBox::title {subcontrol-origin:margin;left:8px;padding:0 4px;}
QCheckBox {font-weight:normal;color:#e4e2dd;}

QSlider::groove:horizontal {height:5px;background:#393a3e;border-radius:2px;}
QSlider::handle:horizontal {background:#d6b36a;width:14px;margin:-5px 0;border-radius:7px;}
QGraphicsView {background:#101114;border:1px solid #393a3e;}
QStatusBar {color:#b2b1ac;}
QProgressBar {border:1px solid #444;border-radius:3px;max-height:8px;}
QProgressBar::chunk {background:#d6b36a;}
'''



SORTS = [
    ('Newest indexed', 'i.added DESC,i.rowid DESC'),
    ('Oldest indexed', 'i.added ASC,i.rowid ASC'),
    ('Filename A–Z', 'basename(path) COLLATE NOCASE,path COLLATE NOCASE,i.hash'),
    ('Filename Z–A', 'basename(path) COLLATE NOCASE DESC,path COLLATE NOCASE,i.hash'),
    ('Newest created', 'created IS NULL,created DESC,i.hash'),
    ('Oldest created', 'created IS NULL,created ASC,i.hash'),
    ('Newest modified', 'modified IS NULL,modified DESC,i.hash'),
    ('Oldest modified', 'modified IS NULL,modified ASC,i.hash'),
    ('Largest dimensions', 'i.width*i.height DESC,i.width DESC,i.hash'),
    ('Smallest dimensions', 'i.width*i.height ASC,i.width ASC,i.hash'),
    ('Width (largest first)', 'i.width DESC,i.height DESC,i.hash'),
    ('Height (largest first)', 'i.height DESC,i.width DESC,i.hash'),
]


def gallery_rows(db, where, params, sort, limit=None, offset=0):
    sql = """SELECT i.hash,i.width,i.height,i.added,
        (SELECT p.path FROM paths p WHERE p.hash=i.hash ORDER BY p.present DESC,p.path LIMIT 1) path,
        (SELECT p.created FROM paths p WHERE p.hash=i.hash ORDER BY p.present DESC,p.path LIMIT 1) created,
        (SELECT p.mtime FROM paths p WHERE p.hash=i.hash ORDER BY p.present DESC,p.path LIMIT 1) modified,
        EXISTS(SELECT 1 FROM paths p WHERE p.hash=i.hash AND p.present=1) available,
        EXISTS(SELECT 1 FROM hidden_images h WHERE h.hash=i.hash) hidden
        FROM images i""" + where + ' ORDER BY ' + SORTS[sort][1]
    if limit is not None:
        sql += ' LIMIT ? OFFSET ?'; params = (*params,limit,offset)
    return db.execute(sql,params).fetchall()


def date_label(ns):
    if ns is None: return 'Unknown'
    try: return datetime.fromtimestamp(ns / 1e9).strftime('%Y-%m-%d %H:%M')
    except (ValueError, OverflowError, OSError): return 'Unknown'


class MasonryTile(QFrame):
    def __init__(self, host, index, item, row):
        super().__init__(host.body); self.host=host; self.index=index; self.row=row
        self.setToolTip(item.toolTip()); self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pic=QLabel(self); self.pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.caption=QLabel(item.text(),self); self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.pix=QPixmap(str(thumb_path(row['hash'])))
        self.highlight(False)

    def highlight(self, selected):
        color='#d6b36a' if selected else '#393a3e'
        bg='#54472e' if selected else '#242529'
        self.setStyleSheet(f'QFrame {{background:{bg};border:2px solid {color};border-radius:5px;}} QLabel {{background:transparent;border:0;color:#e4e2dd;}}')

    def place(self,x,y,w,h):
        self.setGeometry(x,y,w,h+32)
        self.pic.setGeometry(4,4,w-8,h)
        if not self.pix.isNull(): self.pic.setPixmap(self.pix.scaled(w-8,h,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        self.caption.setGeometry(7,h+7,w-14,19)
        item=self.host.window.gallery.item(self.index)
        if item: self.caption.setText(self.caption.fontMetrics().elidedText(item.text(),Qt.TextElideMode.ElideRight,w-14))

    def mousePressEvent(self,e):
        self.host.setFocus()
        if e.button()==Qt.MouseButton.LeftButton: self.host.select(self.index,e.modifiers())
        elif e.button()==Qt.MouseButton.RightButton:
            if not self.host.window.gallery.item(self.index).isSelected(): self.host.select(self.index,Qt.KeyboardModifier.NoModifier)
            self.host.window.image_actions_menu(e.globalPosition().toPoint())
        e.accept()

    def mouseDoubleClickEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton:
            self.host.select(self.index,Qt.KeyboardModifier.NoModifier); self.host.window.open_viewer()
        e.accept()


class MasonryGallery(QScrollArea):
    def __init__(self,window):
        super().__init__(); self.window=window; self.tiles=[]; self.anchor=None; self.size=170
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus); self.setWidgetResizable(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body=QWidget(); self.setWidget(self.body)

    def rebuild(self,rows,size):
        for tile in self.tiles: tile.hide(); tile.deleteLater()
        self.tiles=[]; self.anchor=None; self.size=size
        for i,row in enumerate(rows):
            tile=MasonryTile(self,i,self.window.gallery.item(i),row); self.tiles.append(tile); tile.show()
        self.reflow(); self.sync()

    def reflow(self):
        if not hasattr(self,'body'): return
        width=max(1,self.viewport().width()); gap=8
        columns=max(1,(width-gap)//(self.size+gap)); w=max(16,(width-gap*(columns+1))//columns)
        heights=[gap]*columns
        for tile in self.tiles:
            col=min(range(columns),key=heights.__getitem__)
            h=max(36,min(w*3,round((w-8)*tile.row['height']/max(1,tile.row['width']))))
            tile.place(gap+col*(w+gap),heights[col],w,h)
            heights[col]+=h+32+gap
        self.body.resize(width,max(self.viewport().height(),max(heights)))

    def resizeEvent(self,e):
        super().resizeEvent(e); self.reflow()

    def sync(self):
        for i,tile in enumerate(self.tiles):
            item=self.window.gallery.item(i)
            if item is not None: tile.highlight(item.isSelected())

    def select(self,index,mods):
        g=self.window.gallery; item=g.item(index)
        if item is None: return
        g.blockSignals(True)
        ctrl=bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift=bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if shift and self.anchor is not None:
            if not ctrl: g.clearSelection()
            for i in range(min(index,self.anchor),max(index,self.anchor)+1): g.item(i).setSelected(True)
        elif ctrl: item.setSelected(not item.isSelected()); self.anchor=index
        else: g.clearSelection(); item.setSelected(True); self.anchor=index
        g.setCurrentItem(item,QItemSelectionModel.SelectionFlag.NoUpdate)
        g.blockSignals(False); self.window.update_details()

    def keyPressEvent(self,e):
        g=self.window.gallery
        if e.matches(QKeySequence.StandardKey.SelectAll): g.selectAll(); e.accept(); return
        if e.key()==Qt.Key.Key_Delete: self.window.recycle_selected(); e.accept(); return
        if e.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter): self.window.open_viewer(); e.accept(); return
        if e.key() in (Qt.Key.Key_Left,Qt.Key.Key_Right,Qt.Key.Key_Up,Qt.Key.Key_Down) and g.count():
            step=-1 if e.key() in (Qt.Key.Key_Left,Qt.Key.Key_Up) else 1
            n=max(0,min(g.count()-1,g.currentRow()+step)); self.select(n,e.modifiers()); self.ensureWidgetVisible(self.tiles[n]); e.accept(); return
        super().keyPressEvent(e)


class ImageCanvas(QGraphicsView):
    zoom_changed=Signal(float)
    def __init__(self):
        super().__init__(); self.setScene(QGraphicsScene(self)); self.photo=None; self.fitting=True
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def load(self,pix):
        self.scene().clear(); self.photo=None; self.resetTransform()
        if not pix.isNull():
            self.photo=self.scene().addPixmap(pix); self.scene().setSceneRect(self.photo.boundingRect()); self.fit_photo()
        else: self.scene().setSceneRect(0,0,1,1); self.zoom_changed.emit(1.0)

    def fit_photo(self):
        self.fitting=True
        if self.photo is not None:
            self.resetTransform(); self.fitInView(self.photo,Qt.AspectRatioMode.KeepAspectRatio)
            self.zoom_changed.emit(self.transform().m11())

    def actual(self):
        if self.photo is None: return
        self.fitting=False; self.resetTransform(); self.centerOn(self.photo); self.zoom_changed.emit(1.0)

    def zoom(self,factor):
        if self.photo is None: return
        current=self.transform().m11(); target=max(.01,min(16.0,current*factor))
        self.fitting=False; self.scale(target/current,target/current); self.zoom_changed.emit(target)

    def wheelEvent(self,e):
        if e.angleDelta().y(): self.zoom(1.25**(e.angleDelta().y()/120)); e.accept()
        else: super().wheelEvent(e)

    def resizeEvent(self,e):
        super().resizeEvent(e)
        if self.fitting: self.fit_photo()


class ImageViewer(QDialog):
    def __init__(self,window,rows,index):
        super().__init__(window); self.window=window; self.rows=rows; self.index=index
        self.setWindowTitle('SolarArchive · Image viewer'); self.resize(1100,760)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint)
        outer=QVBoxLayout(self); bar=QHBoxLayout(); outer.addLayout(bar)
        self.prev=QPushButton('← Previous'); self.prev.clicked.connect(lambda: self.navigate(-1)); bar.addWidget(self.prev)
        self.next=QPushButton('Next →'); self.next.clicked.connect(lambda: self.navigate(1)); bar.addWidget(self.next)
        self.name=QLabel(); self.name.setTextFormat(Qt.TextFormat.PlainText); bar.addWidget(self.name,1)
        self.canvas=ImageCanvas(); outer.addWidget(self.canvas,1)
        controls=QHBoxLayout(); outer.addLayout(controls)
        for label,func in [('Fit',self.canvas.fit_photo),('100%',self.canvas.actual),('−',lambda: self.canvas.zoom(.8)),('+',lambda: self.canvas.zoom(1.25))]:
            b=QPushButton(label); b.clicked.connect(func); controls.addWidget(b)
        self.zoom_label=QLabel(); controls.addWidget(self.zoom_label); self.canvas.zoom_changed.connect(lambda n:self.zoom_label.setText(f'{n*100:.0f}%'))
        controls.addStretch(); self.message=QLabel(); controls.addWidget(self.message)
        close=QPushButton('Close'); close.clicked.connect(self.accept); controls.addWidget(close)
        self.shortcuts=[]
        for key,fn in [('Left',lambda: self.navigate(-1)),('Right',lambda: self.navigate(1)),('Home',lambda: self.go(0)),('End',lambda: self.go(len(self.rows)-1)),('0',self.canvas.fit_photo),('1',self.canvas.actual),('Escape',self.reject)]:
            shortcut=QShortcut(QKeySequence(key),self); shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut); shortcut.activated.connect(fn); self.shortcuts.append(shortcut)
        self.display()

    def go(self,index):
        if 0<=index<len(self.rows): self.index=index; self.display()

    def navigate(self,delta): self.go(self.index+delta)

    def display(self):
        row=self.rows[self.index]; path=self.window.original_path(row['hash']); pix=QPixmap(); self.message.clear()
        if path:
            reader=QImageReader(path); reader.setAutoTransform(True); pix=QPixmap.fromImage(reader.read())
            if pix.isNull():
                try:
                    with Image.open(path) as source:
                        im=ImageOps.exif_transpose(source).convert('RGBA'); data=im.tobytes(); pix=QPixmap.fromImage(QImage(data,im.width,im.height,im.width*4,QImage.Format.Format_RGBA8888).copy())
                except (OSError,ValueError,MemoryError,Image.DecompressionBombError): pass
        if pix.isNull():
            pix=QPixmap(str(thumb_path(row['hash']))); self.message.setText('Original unavailable or unreadable · cached preview only' if not pix.isNull() else 'No preview available')
        self.name.setText(f"{self.index+1:,} / {len(self.rows):,}   ·   {Path(row['path']).name if row['path'] else row['hash'][:12]}   ·   {row['width']} × {row['height']}")
        self.name.setToolTip(path or 'Original unavailable'); self.canvas.load(pix)
        self.prev.setEnabled(self.index>0); self.next.setEnabled(self.index+1<len(self.rows))


LORE_TYPES = ('Universe','Character','Story','Race','Location','Faction','Metaphysics','History','Object','Creature','Custom','Collection','Revision group')
LORE_STATUS = ('Unspecified','Established','Tentative','Deprecated','Abandoned')
LORE_TAG_TYPES = {'universe':'Universe','character':'Character','story':'Story','race':'Race'}


def preserve_lore_gallery(db,tag):
    row=db.execute('SELECT id FROM lore_entries WHERE tag=?',(tag,)).fetchone()
    if not row: return
    # Called within the enclosing tag operation's transaction; never commit separately.
    position=db.execute('SELECT coalesce(max(position),-1)+1 FROM lore_images WHERE entry_id=?',(row[0],)).fetchone()[0]
    for n,r in enumerate(db.execute('SELECT hash FROM tags WHERE tag=? ORDER BY hash',(tag,)).fetchall()):
        db.execute('INSERT OR IGNORE INTO lore_images(entry_id,hash,position) VALUES(?,?,?)',(row[0],r[0],position+n))


def sync_lore_profiles(db):
    """Make blank profiles for existing relevant tags; never infer lore or overwrite it."""
    with db:
        for row in db.execute('SELECT tag,category,label FROM tag_options').fetchall():
            kind=LORE_TAG_TYPES.get(row['category'])
            if kind and not db.execute('SELECT 1 FROM lore_entries WHERE tag=? UNION SELECT 1 FROM lore_suppressed WHERE tag=?',(row['tag'],row['tag'])).fetchone():
                db.execute('INSERT INTO lore_entries(kind,title,tag) VALUES(?,?,?)',(kind,row['label'],row['tag']))


def lore_gallery(db,entry_id):
    entry=db.execute('SELECT * FROM lore_entries WHERE id=?',(entry_id,)).fetchone()
    if not entry: return []
    rows=gallery_rows(db," WHERE (EXISTS(SELECT 1 FROM lore_images li WHERE li.entry_id=? AND li.hash=i.hash) OR EXISTS(SELECT 1 FROM tags t WHERE t.hash=i.hash AND t.tag=?))",(entry_id,entry['tag']),0)
    order={r['hash']:r['position'] for r in db.execute('SELECT hash,position FROM lore_images WHERE entry_id=?',(entry_id,))}
    return sorted(rows,key=lambda r:(r['hash'] not in order,order.get(r['hash'],0)))


def link_lore_images(db,entry_id,hashes):
    with db:
        pos=db.execute('SELECT coalesce(max(position),-1)+1 FROM lore_images WHERE entry_id=?',(entry_id,)).fetchone()[0]
        for h in dict.fromkeys(hashes):
            db.execute('INSERT OR IGNORE INTO lore_images(entry_id,hash,position) VALUES(?,?,?)',(entry_id,h,pos)); pos+=1


def move_lore_image(db,entry_id,digest,delta):
    # Ordered manual links; auto-only images stay after manual links.
    hashes=[r[0] for r in db.execute('SELECT hash FROM lore_images WHERE entry_id=? ORDER BY position,hash',(entry_id,))]
    if digest not in hashes: return
    i=hashes.index(digest); j=i+delta
    if 0<=j<len(hashes):
        hashes[i],hashes[j]=hashes[j],hashes[i]
        with db: db.executemany('UPDATE lore_images SET position=? WHERE entry_id=? AND hash=?',[(n,entry_id,h) for n,h in enumerate(hashes)])


def lore_payload(db,entry_id):
    row=db.execute('SELECT * FROM lore_entries WHERE id=?',(entry_id,)).fetchone()
    if not row: raise ValueError('Entry not found.')
    result=dict(row)
    identity=db.execute('SELECT uuid,visibility FROM lore_identity WHERE entry_id=?',(entry_id,)).fetchone()
    if identity: result.update(dict(identity))
    result['wiki_links']=[dict(r) for r in db.execute('SELECT e.id,e.title,i.uuid FROM lore_wiki_links l JOIN lore_entries e ON e.id=l.target_id JOIN lore_identity i ON i.entry_id=e.id WHERE l.source_id=?',(entry_id,))]
    result['fields']=[dict(r) for r in db.execute('SELECT name,value FROM lore_fields WHERE entry_id=? ORDER BY name COLLATE NOCASE',(entry_id,))]
    result['links']=[dict(r) for r in db.execute('SELECT l.target_id,e.title,l.label FROM lore_links l JOIN lore_entries e ON e.id=l.target_id WHERE l.source_id=? ORDER BY e.title',(entry_id,))]
    result['images']=[dict(r) for r in lore_gallery(db,entry_id)]
    result['manual_images']=[dict(r) for r in db.execute('SELECT hash,position FROM lore_images WHERE entry_id=? ORDER BY position,hash',(entry_id,))]
    result['image_notes']=[dict(r) for r in db.execute('SELECT n.hash,n.notes,n.prompt FROM image_notes n WHERE n.hash IN (SELECT hash FROM lore_images WHERE entry_id=? UNION SELECT hash FROM tags WHERE tag=?)',(entry_id,row['tag']))]
    return result


def delete_lore_entry(db,entry_id):
    row=db.execute('SELECT tag FROM lore_entries WHERE id=?',(entry_id,)).fetchone()
    if not row: return
    with db:
        if row['tag']: db.execute('INSERT OR IGNORE INTO lore_suppressed VALUES(?)',(row['tag'],))
        db.execute('DELETE FROM lore_entries WHERE id=?',(entry_id,))


def lore_export_text(payload,plain):
    out=[f"# {payload['title']}",f"Type: {payload['kind']}  \nCanon: {payload['status']}"]
    for key,label in [('summary','Summary'),('appearance','Appearance'),('external','External links')]:
        if payload[key]: out += ['## '+label,payload[key]]
    if plain: out+=['## Entry',plain]
    if payload['fields']: out+=['## Custom fields']+[f"- {r['name']}: {r['value']}" for r in payload['fields']]
    if payload['links']: out+=['## Related entries']+[f"- {r['title']} ({r['label'] or 'related'})" for r in payload['links']]
    if payload['images']: out+=['## Associated images']+[f"- {r['path'] or r['hash']}" for r in payload['images']]
    return '\n\n'.join(out)+'\n'


def write_reference_pack(db,entry_id,destination,scope='canonical',include_notes=True):
    """Portable ZIP; copy only verified original bytes, never change originals."""
    data=lore_payload(db,entry_id); digest_set={r['hash'] for r in data['images']}
    canonical={r[0] for r in db.execute("SELECT hash FROM tags WHERE tag='canonical_reference'")}
    if scope=='canonical': digest_set &= canonical | ({data['cover_hash']} if data['cover_hash'] else set())
    elif scope=='cover': digest_set &= {data['cover_hash']}
    dest=Path(destination); tmp=dest.with_name(dest.name+'.'+uuid.uuid4().hex+'.tmp'); included=[]; skipped=[]
    try:
        with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for row in data['images']:
                h=row['hash']
                if h not in digest_set: continue
                path=None
                for candidate in db.execute('SELECT path FROM paths WHERE hash=? AND present=1 ORDER BY path',(h,)):
                    try:
                        p=Path(candidate[0]); raw=p.read_bytes()
                        if hashlib.sha256(raw).hexdigest()==h: path=p; break
                    except OSError: continue
                if path is None: skipped.append(h); continue
                name=f'images/{h[:16]}-{path.name}'; z.writestr(name,raw); included.append({'hash':h,'file':name})
            manifest=dict(data) if include_notes else {k:data[k] for k in ('id','title','kind','tag','cover_hash')}
            manifest['images']=included; manifest['missing_or_changed']=skipped
            if include_notes:
                manifest['manual_images']=[r for r in manifest['manual_images'] if r['hash'] in digest_set]
                manifest['image_notes']=[r for r in manifest['image_notes'] if r['hash'] in digest_set]
            z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
            if include_notes: z.writestr('entry.html',entry_html(data))
        os.replace(tmp,dest)
    finally:
        if tmp.exists(): tmp.unlink()
    return len(included),len(skipped)



class LorePanel(QWidget):
    """Separate encyclopedia; image metadata stays keyed by content hash."""
    def __init__(self,window):
        super().__init__(window); self.window=window; self.db=window.db; self.entry_id=None; self.loading=False; self.dirty=False; self.image_rows=[]
        outer=QVBoxLayout(self); bar=QHBoxLayout(); outer.addLayout(bar)
        heading=QLabel('WORLDBUILDING'); heading.setObjectName('brand'); bar.addWidget(heading)
        bar.addStretch()
        self.search=QLineEdit(); self.search.setPlaceholderText('Search titles, lore, fields…'); self.search.textChanged.connect(self.reload_tree); bar.addWidget(self.search,1)
        self.kind_filter=QComboBox(); self.kind_filter.addItems(['All entry types',*LORE_TYPES]); self.kind_filter.currentIndexChanged.connect(self.reload_tree); bar.addWidget(self.kind_filter)
        for text,fn in [('+ New entry',self.create_entry),('Export encyclopedia…',self.export_all),('Refresh',self.refresh)]:
            b=QPushButton(text); b.clicked.connect(fn); bar.addWidget(b)
        split=QSplitter(Qt.Orientation.Horizontal); outer.addWidget(split,1)
        nav=QWidget(); nl=QVBoxLayout(nav); nl.setContentsMargins(0,0,0,0)
        self.tree=QTreeWidget(); self.tree.setHeaderHidden(True); self.tree.currentItemChanged.connect(self.change_entry); nl.addWidget(self.tree,1)
        self.count=QLabel(); nl.addWidget(self.count); split.addWidget(nav)
        editor=QWidget(); el=QVBoxLayout(editor); el.setContentsMargins(4,0,4,0)
        toolbar=QHBoxLayout(); el.addLayout(toolbar); self.title=QLineEdit(); self.title.setPlaceholderText('Entry title'); toolbar.addWidget(self.title,1)
        self.save_btn=QPushButton('Save entry'); self.save_btn.setObjectName('primary'); self.save_btn.clicked.connect(self.save); toolbar.addWidget(self.save_btn)
        delete=QPushButton('Delete entry…'); delete.clicked.connect(self.delete_entry); toolbar.addWidget(delete)
        self.notice=QLabel('Select an entry to begin.'); self.notice.setWordWrap(True); el.addWidget(self.notice)
        self.editor_tabs=QTabWidget(); el.addWidget(self.editor_tabs,1)
        overview=QWidget(); ov=QVBoxLayout(overview); self.editor_tabs.addTab(overview,'Overview & lore')
        form=QFormLayout(); ov.addLayout(form)
        self.kind=QComboBox(); self.kind.addItems(LORE_TYPES); form.addRow('Entry type',self.kind)
        self.universe=QComboBox(); form.addRow('Universe',self.universe)
        self.status=QComboBox(); self.status.addItems(LORE_STATUS); form.addRow('Canon status',self.status)
        self.tag=QComboBox(); form.addRow('Automatic gallery tag',self.tag)
        self.summary=QLineEdit(); form.addRow('Summary',self.summary)
        self.appearance=QPlainTextEdit(); self.appearance.setMaximumHeight(75); form.addRow('Appearance / key details',self.appearance)
        self.external=QPlainTextEdit(); self.external.setMaximumHeight(55); self.external.setPlaceholderText('Manuscript / video URLs, one per line'); form.addRow('External links',self.external)
        formats=QHBoxLayout(); ov.addLayout(formats)
        for text,fn in [('Bold',lambda:self.format_text('bold')),('Italic',lambda:self.format_text('italic')),('Underline',lambda:self.format_text('underline')),('Heading',self.heading_text),('Normal text',self.normal_text),('Bullet',self.bullet_text)]:
            b=QPushButton(text); b.clicked.connect(fn); formats.addWidget(b)
        formats.addStretch(); self.body=QTextEdit(); self.body.setAcceptRichText(True); self.body.setPlaceholderText('Write lore, biography, history or notes here…'); ov.addWidget(self.body,1)
        fields_page=QWidget(); fl=QVBoxLayout(fields_page); self.editor_tabs.addTab(fields_page,'Custom fields')
        self.fields=QTableWidget(0,2); self.fields.setHorizontalHeaderLabels(['Field','Value']); self.fields.horizontalHeader().setStretchLastSection(True); fl.addWidget(self.fields,1)
        row=QHBoxLayout(); fl.addLayout(row)
        for text,fn in [('+ Field',self.add_field),('Remove field',self.remove_field)]:
            b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        row.addStretch()
        links_page=QWidget(); ll=QVBoxLayout(links_page); self.editor_tabs.addTab(links_page,'Related entries')
        ll.addWidget(QLabel('Outgoing links (double-click to open)')); self.links=QListWidget(); self.links.itemDoubleClicked.connect(self.open_link); ll.addWidget(self.links,1)
        row=QHBoxLayout(); ll.addLayout(row)
        for text,fn in [('+ Link entry',self.add_link),('Remove link',self.remove_link)]:
            b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        ll.addWidget(QLabel('Backlinks and universe members')); self.backlinks=QListWidget(); self.backlinks.itemDoubleClicked.connect(self.open_link); ll.addWidget(self.backlinks,1)
        gallery_page=QWidget(); gl=QVBoxLayout(gallery_page); self.editor_tabs.addTab(gallery_page,'Images / collection')
        self.cover=QLabel('No cover selected'); self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter); self.cover.setMinimumHeight(100); self.cover.setMaximumHeight(140); gl.addWidget(self.cover)
        self.gallery_info=QLabel(); gl.addWidget(self.gallery_info)
        self.gallery=QListWidget(); self.gallery.setViewMode(QListWidget.ViewMode.IconMode); self.gallery.setIconSize(QSize(128,100)); self.gallery.setGridSize(QSize(150,135)); self.gallery.setResizeMode(QListWidget.ResizeMode.Adjust); self.gallery.setMovement(QListWidget.Movement.Static); self.gallery.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection); self.gallery.itemDoubleClicked.connect(self.view_image); gl.addWidget(self.gallery,1)
        for buttons in [[('Set cover',self.set_cover),('Clear cover',self.clear_cover),('Link archive selection',self.link_archive),('Unlink manual images',self.unlink_images)],[('Move earlier',lambda:self.move_image(-1)),('Move later',lambda:self.move_image(1)),('Image notes…',self.edit_image_notes),('Show tagged images in archive',self.show_archive)],[('Export reference ZIP…',self.export_pack),('Export entry…',self.export_entry)]]:
            row=QHBoxLayout(); gl.addLayout(row)
            for text,fn in buttons:
                b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
            row.addStretch()
        split.addWidget(editor); split.setSizes([300,900]); split.setStretchFactor(1,1)
        self.editor=editor; editor.setEnabled(False)
        for widget in (self.title,self.summary): widget.textChanged.connect(self.mark_dirty)
        for widget in (self.appearance,self.external,self.body): widget.textChanged.connect(self.mark_dirty)
        for widget in (self.kind,self.universe,self.status,self.tag): widget.currentIndexChanged.connect(self.mark_dirty)
        self.fields.itemChanged.connect(self.mark_dirty)
        self.refresh()

    def mark_dirty(self,*_):
        if not self.loading and self.entry_id is not None:
            self.dirty=True; self.save_btn.setText('Save entry *')

    def confirm_leave(self):
        if not self.dirty: return True
        ans=QMessageBox.question(self,'Unsaved lore','Save changes to this entry?',QMessageBox.StandardButton.Save|QMessageBox.StandardButton.Discard|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Save)
        if ans==QMessageBox.StandardButton.Cancel: return False
        if ans==QMessageBox.StandardButton.Save: return self.save()
        self.dirty=False; self.save_btn.setText('Save entry'); return True

    def refresh(self):
        sync_lore_profiles(self.db); self.reload_tree()
        if self.entry_id is not None and not self.dirty:
            self.load_entry(self.entry_id)

    def reload_tree(self,*_):
        needle=self.search.text().strip().casefold(); filt=self.kind_filter.currentText(); current=self.entry_id
        rows=self.db.execute('SELECT e.*,u.title universe_title FROM lore_entries e LEFT JOIN lore_entries u ON u.id=e.universe_id ORDER BY e.title COLLATE NOCASE,e.id').fetchall()
        expanded=set()
        for i in range(self.tree.topLevelItemCount()):
            top=self.tree.topLevelItem(i)
            if top.isExpanded(): expanded.add(top.text(0))
            for j in range(top.childCount()):
                sub=top.child(j)
                if sub.isExpanded(): expanded.add(top.text(0)+'/'+sub.text(0))
        self.tree.blockSignals(True); self.tree.clear(); groups={}; subgroups={}; active=None; n=0
        for r in rows:
            if filt!='All entry types' and r['kind']!=filt: continue
            if needle:
                # Search visible prose rather than raw formatting markup.
                doc=QTextDocument(); doc.setHtml(r['body_html']); fields=' '.join(' '.join(f) for f in self.db.execute('SELECT name,value FROM lore_fields WHERE entry_id=?',(r['id'],)))
                hay=' '.join(str(v or '') for v in (r['title'],r['kind'],r['summary'],r['appearance'],r['external'],doc.toPlainText(),fields,r['universe_title'])).casefold()
                if needle not in hay: continue
            group=r['universe_title'] or ('Universes' if r['kind']=='Universe' else 'Unassigned / standalone')
            if group not in groups:
                groups[group]=QTreeWidgetItem(self.tree,[group]); groups[group].setExpanded(bool(needle) or not expanded or group in expanded)
            key=(group,r['kind'])
            if key not in subgroups:
                subgroups[key]=QTreeWidgetItem(groups[group],[r['kind']]); subgroups[key].setExpanded(bool(needle) or not expanded or '/'.join(key) in expanded)
            item=QTreeWidgetItem(subgroups[key],[r['title']]); item.setData(0,Qt.ItemDataRole.UserRole,r['id']); n+=1
            if r['id']==current: active=item
        if active: self.tree.setCurrentItem(active)
        self.tree.blockSignals(False); self.count.setText(f'{n:,} entries')

    def change_entry(self,item,previous):
        target=item.data(0,Qt.ItemDataRole.UserRole) if item else None
        if target is None or target==self.entry_id: return
        if not self.confirm_leave():
            self.tree.blockSignals(True); self.tree.setCurrentItem(previous); self.tree.blockSignals(False); return
        self.load_entry(target); self.reload_tree()

    def load_entry(self,eid):
        r=self.db.execute('SELECT * FROM lore_entries WHERE id=?',(eid,)).fetchone()
        if not r:
            self.entry_id=None; self.editor.setEnabled(False); return
        self.loading=True; self.entry_id=eid; self.editor.setEnabled(True)
        try:
            self.title.setText(r['title']); self.kind.setCurrentText(r['kind']); self.status.setCurrentText(r['status']); self.summary.setText(r['summary']); self.appearance.setPlainText(r['appearance']); self.external.setPlainText(r['external']); self.body.setHtml(r['body_html'])
            self.universe.clear(); self.universe.addItem('Unassigned',None)
            for u in self.db.execute("SELECT id,title FROM lore_entries WHERE kind='Universe' AND id<>? ORDER BY title COLLATE NOCASE",(eid,)):
                self.universe.addItem(u['title'],u['id'])
            self.universe.setCurrentIndex(max(0,self.universe.findData(r['universe_id'])))
            self.tag.clear(); self.tag.addItem('None — manually linked images only',None)
            for t in self.db.execute('SELECT tag,label FROM tag_options ORDER BY category,label COLLATE NOCASE'):
                self.tag.addItem(f"{t['tag'].partition(':')[0]} / {t['label']}",t['tag'])
            self.tag.setCurrentIndex(max(0,self.tag.findData(r['tag'])))
            self.fields.setRowCount(0)
            for f in self.db.execute('SELECT name,value FROM lore_fields WHERE entry_id=? ORDER BY name COLLATE NOCASE',(eid,)):
                n=self.fields.rowCount(); self.fields.insertRow(n); self.fields.setItem(n,0,QTableWidgetItem(f['name'])); self.fields.setItem(n,1,QTableWidgetItem(f['value']))
            self.notice.setText('Auto-linked gallery: '+r['tag'] if r['tag'] else 'Manual entry · link images from the archive.'); self.refresh_links(); self.refresh_gallery()
        finally:
            self.loading=False; self.dirty=False; self.save_btn.setText('Save entry')

    def save(self):
        if self.entry_id is None: return True
        title=self.title.text().strip(); tag=self.tag.currentData(); eid=self.entry_id
        if not title: QMessageBox.warning(self,'Title required','Enter a title.'); return False
        owner=self.db.execute('SELECT id,title FROM lore_entries WHERE tag=? AND id<>?',(tag,eid)).fetchone() if tag else None
        if owner: QMessageBox.warning(self,'Tag already linked',f"This tag already has a profile: {owner['title']}. Open that entry instead."); return False
        fields={}; seen=set()
        for n in range(self.fields.rowCount()):
            k=self.fields.item(n,0); v=self.fields.item(n,1); key=k.text().strip() if k else ''; val=v.text() if v else ''
            if not key:
                if val: QMessageBox.warning(self,'Field name required','Give every populated custom field a name.'); return False
                continue
            if key.casefold() in seen: QMessageBox.warning(self,'Duplicate field','Custom field names must be unique.'); return False
            seen.add(key.casefold()); fields[key]=val
        old=self.db.execute('SELECT tag,kind FROM lore_entries WHERE id=?',(eid,)).fetchone()
        if not old: return False
        if self.kind.currentText()!='Universe' and old['kind']=='Universe' and self.db.execute('SELECT 1 FROM lore_entries WHERE universe_id=? UNION SELECT 1 FROM timelines WHERE universe_id=?',(eid,eid)).fetchone():
            QMessageBox.warning(self,'Universe has members','Reassign its members and remove its timelines before changing its type.'); return False
        uid=self.universe.currentData() if self.kind.currentText()!='Universe' else None
        try:
            with self.db:
                record_lore_revision(self.db,eid,'Before first or external change')
                self.db.execute('''UPDATE lore_entries SET title=?,kind=?,tag=?,universe_id=?,status=?,summary=?,appearance=?,body_html=?,external=?,updated=CURRENT_TIMESTAMP WHERE id=?''',(title,self.kind.currentText(),tag,uid,self.status.currentText(),self.summary.text(),self.appearance.toPlainText(),self.body.toHtml(),self.external.toPlainText(),eid))
                if old['tag'] and old['tag']!=tag: self.db.execute('INSERT OR IGNORE INTO lore_suppressed VALUES(?)',(old['tag'],))
                if tag: self.db.execute('DELETE FROM lore_suppressed WHERE tag=?',(tag,))
                self.db.execute('DELETE FROM lore_fields WHERE entry_id=?',(eid,)); self.db.executemany('INSERT INTO lore_fields VALUES(?,?,?)',[(eid,k,v) for k,v in fields.items()])
                if hasattr(self,'visibility'): self.db.execute('UPDATE lore_identity SET visibility=? WHERE entry_id=?',(self.visibility.currentData(),eid))
                sync_wiki_links(self.db,eid,self.body.toHtml()); record_lore_revision(self.db,eid,'Saved content')
        except sqlite3.Error as exc: QMessageBox.warning(self,'Save failed',str(exc)); return False
        self.dirty=False; self.save_btn.setText('Save entry'); self.reload_tree(); self.refresh_links(); self.refresh_gallery(); self.notice.setText('Saved · '+('Auto-linked gallery: '+tag if tag else 'Manual entry')); return True

    def create_entry(self):
        if not self.confirm_leave(): return
        kind,ok=QInputDialog.getItem(self,'New entry','Entry type',list(LORE_TYPES),1,False)
        if not ok: return
        title,ok=QInputDialog.getText(self,'New entry','Title')
        if not ok or not title.strip(): return
        with self.db: eid=self.db.execute('INSERT INTO lore_entries(kind,title) VALUES(?,?)',(kind,title.strip())).lastrowid
        self.search.clear(); self.kind_filter.setCurrentIndex(0); self.load_entry(eid); self.reload_tree()

    def delete_entry(self):
        if not self.entry_id or not self.confirm_leave(): return
        if QMessageBox.question(self,'Delete lore entry?', 'Delete this entry, its notes, links and manual collection membership? Original images and their tags will remain. A tag-linked profile will not be recreated automatically.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)!=QMessageBox.StandardButton.Yes: return
        delete_lore_entry(self.db,self.entry_id); self.entry_id=None; self.editor.setEnabled(False); self.reload_tree()

    def format_text(self,kind):
        f=QTextCharFormat(); cur=self.body.currentCharFormat()
        if kind=='bold': f.setFontWeight(int(QFont.Weight.Normal if cur.fontWeight()>int(QFont.Weight.Normal) else QFont.Weight.Bold))
        elif kind=='italic': f.setFontItalic(not cur.fontItalic())
        else: f.setFontUnderline(not cur.fontUnderline())
        self.body.mergeCurrentCharFormat(f); self.body.setFocus()

    def heading_text(self):
        f=QTextCharFormat(); f.setFontPointSize(16); f.setFontWeight(int(QFont.Weight.Bold)); self.body.mergeCurrentCharFormat(f); self.body.setFocus()

    def normal_text(self):
        f=QTextCharFormat(); f.setFontPointSize(10); f.setFontWeight(int(QFont.Weight.Normal)); f.setFontItalic(False); f.setFontUnderline(False); self.body.mergeCurrentCharFormat(f); self.body.setFocus()

    def bullet_text(self):
        cur=self.body.textCursor(); cur.insertList(QTextListFormat.Style.ListDisc); self.body.setFocus()

    def add_field(self):
        n=self.fields.rowCount(); self.fields.insertRow(n); item=QTableWidgetItem(''); self.fields.setItem(n,0,item); self.fields.setItem(n,1,QTableWidgetItem('')); self.fields.editItem(item); self.mark_dirty()

    def remove_field(self):
        n=self.fields.currentRow()
        if n>=0: self.fields.removeRow(n); self.mark_dirty()

    def refresh_links(self):
        self.links.clear(); self.backlinks.clear(); eid=self.entry_id
        if eid is None: return
        for r in self.db.execute('SELECT e.id,e.title,l.label FROM lore_links l JOIN lore_entries e ON e.id=l.target_id WHERE l.source_id=? ORDER BY e.title',(eid,)):
            item=QListWidgetItem(r['title']+(' — '+r['label'] if r['label'] else '')); item.setData(Qt.ItemDataRole.UserRole,r['id']); self.links.addItem(item)
        for r in self.db.execute('SELECT e.id,e.title,l.label FROM lore_links l JOIN lore_entries e ON e.id=l.source_id WHERE l.target_id=? ORDER BY e.title',(eid,)):
            item=QListWidgetItem(r['title']+(' — '+r['label'] if r['label'] else '')); item.setData(Qt.ItemDataRole.UserRole,r['id']); self.backlinks.addItem(item)
        for r in self.db.execute('SELECT id,title,kind FROM lore_entries WHERE universe_id=? ORDER BY kind,title',(eid,)):
            item=QListWidgetItem(r['kind']+' / '+r['title']); item.setData(Qt.ItemDataRole.UserRole,r['id']); self.backlinks.addItem(item)

    def add_link(self):
        entries={f"{r['kind']} / {r['title']} [#{r['id']}]":r['id'] for r in self.db.execute('SELECT id,kind,title FROM lore_entries WHERE id<>? ORDER BY title COLLATE NOCASE',(self.entry_id,))}
        if not entries: return
        choice,ok=QInputDialog.getItem(self,'Link entry','Related entry',list(entries),0,False)
        if not ok: return
        label,ok=QInputDialog.getText(self,'Relationship','Relationship label (optional)')
        if not ok: return
        with self.db: self.db.execute('INSERT INTO lore_links VALUES(?,?,?) ON CONFLICT(source_id,target_id) DO UPDATE SET label=excluded.label',(self.entry_id,entries[choice],label.strip()))
        self.refresh_links()

    def remove_link(self):
        item=self.links.currentItem()
        if item:
            with self.db: self.db.execute('DELETE FROM lore_links WHERE source_id=? AND target_id=?',(self.entry_id,item.data(Qt.ItemDataRole.UserRole)))
            self.refresh_links()

    def open_link(self,item):
        target=item.data(Qt.ItemDataRole.UserRole)
        if self.confirm_leave(): self.search.clear(); self.kind_filter.setCurrentIndex(0); self.load_entry(target); self.reload_tree()

    def refresh_gallery(self):
        eid=self.entry_id
        if not eid: return
        self.image_rows=lore_gallery(self.db,eid); self.gallery.clear()
        row=self.db.execute('SELECT cover_hash FROM lore_entries WHERE id=?',(eid,)).fetchone(); cover=row['cover_hash']
        self.cover.clear(); pix=QPixmap(str(thumb_path(cover))) if cover else QPixmap()
        if pix.isNull(): self.cover.setText('No available cover selected')
        else: self.cover.setPixmap(pix.scaled(300,130,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        manual={r[0] for r in self.db.execute('SELECT hash FROM lore_images WHERE entry_id=?',(eid,))}
        canonical={r[0] for r in self.db.execute("SELECT hash FROM tags WHERE tag='canonical_reference'")}
        for r in self.image_rows:
            digest=r['hash']; prefix=('★ ' if digest==cover else '')+('✓ ' if digest in canonical else '')+('[Missing] ' if not r['available'] else '')+('[Hidden] ' if r['hidden'] else '')
            name=prefix+(Path(r['path']).name if r['path'] else digest[:12]); item=QListWidgetItem(QIcon(str(thumb_path(digest))),name); item.setData(Qt.ItemDataRole.UserRole,digest); item.setToolTip(('Manual link' if digest in manual else 'Automatic tag match')+'\n'+str(r['path'] or 'Unavailable')); self.gallery.addItem(item)
        self.gallery_info.setText(f'{len(self.image_rows)} images · {len(manual)} manual links · {sum(r["hash"] in canonical for r in self.image_rows)} canonical')

    def selected_images(self): return [i.data(Qt.ItemDataRole.UserRole) for i in self.gallery.selectedItems()]

    def view_image(self,item):
        digest=item.data(Qt.ItemDataRole.UserRole); idx=next((i for i,r in enumerate(self.image_rows) if r['hash']==digest),None)
        if idx is not None: ImageViewer(self.window,self.image_rows,idx).exec()

    def set_cover(self):
        ids=self.selected_images()
        if len(ids)!=1: return
        link_lore_images(self.db,self.entry_id,ids)
        with self.db: self.db.execute('UPDATE lore_entries SET cover_hash=? WHERE id=?',(ids[0],self.entry_id))
        self.refresh_gallery()

    def clear_cover(self):
        with self.db: self.db.execute('UPDATE lore_entries SET cover_hash=NULL WHERE id=?',(self.entry_id,))
        self.refresh_gallery()

    def link_archive(self):
        ids=self.window.selected()
        if not ids: QMessageBox.information(self,'Select images first','Select images in the Archive tab, then return here and click Link archive selection.'); return
        link_lore_images(self.db,self.entry_id,ids); self.refresh_gallery()

    def unlink_images(self):
        ids=self.selected_images()
        if not ids: return
        with self.db:
            self.db.executemany('DELETE FROM lore_images WHERE entry_id=? AND hash=?',[(self.entry_id,h) for h in ids]); self.db.executemany('UPDATE lore_entries SET cover_hash=NULL WHERE id=? AND cover_hash=?',[(self.entry_id,h) for h in ids])
        self.refresh_gallery(); self.window.statusBar().showMessage('Manual links removed; automatic tag matches remain.',5000)

    def move_image(self,delta):
        ids=self.selected_images()
        if len(ids)!=1: return
        move_lore_image(self.db,self.entry_id,ids[0],delta); self.refresh_gallery()
        for n in range(self.gallery.count()):
            item=self.gallery.item(n)
            if item.data(Qt.ItemDataRole.UserRole)==ids[0]: self.gallery.setCurrentItem(item); break

    def edit_image_notes(self):
        ids=self.selected_images()
        if len(ids)==1: self.window.edit_image_notes(ids[0])

    def show_archive(self):
        if not self.confirm_leave(): return
        self.load_entry(self.entry_id)
        r=self.db.execute('SELECT tag FROM lore_entries WHERE id=?',(self.entry_id,)).fetchone()
        if r and r['tag']:
            self.window.tabs.setCurrentIndex(0); self.window.apply_search_state(dict(text=r['tag'],mode='all',filters={},folder=None,smart='all',missing=False,favorites=False,hidden=False,sort=self.window.sort.currentIndex()))
        else: QMessageBox.information(self,'No linked tag','This entry uses manual image links. Its images are available in this gallery.')

    def export_pack(self):
        if not self.save(): return
        choice,ok=QInputDialog.getItem(self,'Reference pack','Images to include',['Canonical + cover','All associated images','Cover only'],0,False)
        if not ok: return
        path,_=QFileDialog.getSaveFileName(self,'Export reference pack',safe_export_name(self.title.text())+'.zip','ZIP archive (*.zip)')
        if not path: return
        if not path.lower().endswith('.zip'): path+='.zip'
        try:
            n,skipped=write_reference_pack(self.db,self.entry_id,path,{'Canonical + cover':'canonical','All associated images':'all','Cover only':'cover'}[choice]); QMessageBox.information(self,'Reference pack exported',f'{n} verified original images exported; {skipped} missing or changed originals skipped. Entry HTML and metadata included.\n{path}')
        except (OSError,ValueError,sqlite3.Error,zipfile.BadZipFile) as exc: QMessageBox.warning(self,'Export failed',str(exc))

    def export_entry(self):
        if not self.save(): return
        path,fmt=QFileDialog.getSaveFileName(self,'Export entry',safe_export_name(self.title.text())+'.md','Markdown (*.md);;JSON (*.json);;HTML (*.html)')
        if not path: return
        data=lore_payload(self.db,self.entry_id)
        suffix='.json' if fmt.startswith('JSON') else '.html' if fmt.startswith('HTML') else '.md'
        if not path.lower().endswith(suffix): path+=suffix
        try:
            if suffix=='.json': content=json.dumps(data,ensure_ascii=False,indent=2)
            elif suffix=='.html': content=entry_html(data)
            else: content=lore_export_text(data,self.body.toMarkdown())
            Path(path).write_text(content,encoding='utf-8'); self.window.statusBar().showMessage('Export saved: '+path,7000)
        except OSError as exc: QMessageBox.warning(self,'Export failed',str(exc))

    def export_all(self):
        if self.entry_id and self.dirty and not self.save(): return
        path,_=QFileDialog.getSaveFileName(self,'Export encyclopedia','SolarArchive-encyclopedia.json','JSON (*.json)')
        if not path: return
        if not path.lower().endswith('.json'): path+='.json'
        try:
            data={'format':'SolarArchive lore v2','timelines':[dict(t,events=[dict(e) for e in timeline_rows(self.db,t['id'])]) for t in self.db.execute('SELECT * FROM timelines')], 'entries':[lore_payload(self.db,r[0]) for r in self.db.execute('SELECT id FROM lore_entries ORDER BY id')], 'image_notes':[dict(r) for r in self.db.execute('SELECT * FROM image_notes')]}
            Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8'); QMessageBox.information(self,'Encyclopedia exported',path+'\nOriginal image files are not copied by this export. This is a private backup export; it includes private entries and local paths, not a shareable universe package.')
        except (OSError,sqlite3.Error) as exc: QMessageBox.warning(self,'Export failed',str(exc))


def safe_export_name(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',name).strip(' .')[:100] or 'entry'


def entry_html(data):
    # Keep the QTextEdit-generated body formatting, plus the structured metadata.
    e=html.escape; body=data['body_html']; match=re.search(r'<body[^>]*>(.*)</body>',body,re.S|re.I); content=match.group(1) if match else body
    chunks=[f"<!doctype html><html><head><meta charset='utf-8'><title>{e(data['title'])}</title></head><body><h1>{e(data['title'])}</h1>",f"<p>{e(data['kind'])} · {e(data['status'])}</p>"]
    for key,label in [('summary','Summary'),('appearance','Appearance'),('external','External links')]:
        if data[key]: chunks.append(f"<h2>{label}</h2><p style='white-space:pre-wrap'>{e(data[key])}</p>")
    def embed(m):
        p=thumb_path(m.group(1))
        return 'data:image/jpeg;base64,'+base64.b64encode(p.read_bytes()).decode('ascii') if p.is_file() else m.group(0)
    content=re.sub(r'solarimage:([0-9a-f]{64})',embed,content)
    chunks.extend(['<h2>Lore</h2>',content])
    for f in data['fields']: chunks.append(f"<p><b>{e(f['name'])}</b>: {e(f['value'])}</p>")
    for link in data['links']: chunks.append(f"<p>Related: {e(link['title'])} — {e(link['label'])}</p>")
    chunks.append('</body></html>'); return '\n'.join(chunks)



# v0.7 — structured worldbuilding and stable, package-ready identifiers.
TEMPLATE_DEFAULTS = {
    'Character': ['Full name','Aliases','Race','Affiliation','Abilities','Appearance','Personality','Motivation','Status','Associated stories'],
    'Race': ['Origin','Anatomy','Lifespan','Abilities','Limitations','Culture','Religion'],
    'Location': ['Region','Population','Government','Architecture','History','Inhabitants'],
    'Metaphysics': ['Definition','Origin','Mechanics','Limitations','Exceptions','Consequences'],
    'History': ['Era','Date','Participants','Causes','Outcome','Consequences'],
    'Story': ['Genre','Narrative period','Main characters','Publication status'],
    'Faction': ['Purpose','Leadership','Membership','Allies','Rivals'],
    'Universe': ['Genre','Premise','Themes'],
}
REV_FIELDS = ('title','status','summary','appearance','body_html','external')

def initialize_world_v7(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS lore_identity(
        entry_id INTEGER PRIMARY KEY REFERENCES lore_entries(id) ON DELETE CASCADE,
        uuid TEXT NOT NULL UNIQUE, visibility TEXT NOT NULL DEFAULT 'private' CHECK(visibility IN ('private','public')));
    CREATE TRIGGER IF NOT EXISTS lore_identity_create AFTER INSERT ON lore_entries BEGIN
        INSERT OR IGNORE INTO lore_identity(entry_id,uuid) VALUES(new.id,lower(hex(randomblob(16))));
    END;
    INSERT OR IGNORE INTO lore_identity(entry_id,uuid) SELECT id,lower(hex(randomblob(16))) FROM lore_entries;
    CREATE TABLE IF NOT EXISTS lore_templates(name TEXT PRIMARY KEY COLLATE NOCASE, fields TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS lore_revisions(id INTEGER PRIMARY KEY AUTOINCREMENT,
        entry_id INTEGER NOT NULL REFERENCES lore_entries(id) ON DELETE CASCADE,
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, note TEXT NOT NULL, snapshot TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS lore_revisions_entry ON lore_revisions(entry_id,id);
    CREATE TABLE IF NOT EXISTS timelines(id INTEGER PRIMARY KEY AUTOINCREMENT,
        universe_id INTEGER NOT NULL REFERENCES lore_entries(id) ON DELETE CASCADE,
        title TEXT NOT NULL COLLATE NOCASE, uuid TEXT NOT NULL UNIQUE, UNIQUE(universe_id,title));
    CREATE TABLE IF NOT EXISTS timeline_events(id INTEGER PRIMARY KEY AUTOINCREMENT,
        timeline_id INTEGER NOT NULL REFERENCES timelines(id) ON DELETE CASCADE,
        entry_id INTEGER NOT NULL REFERENCES lore_entries(id) ON DELETE CASCADE,
        position INTEGER NOT NULL, era TEXT NOT NULL DEFAULT '', date_label TEXT NOT NULL DEFAULT '',
        prerequisite INTEGER REFERENCES timeline_events(id) ON DELETE SET NULL,
        UNIQUE(timeline_id,entry_id));
    CREATE TABLE IF NOT EXISTS lore_wiki_links(source_id INTEGER NOT NULL REFERENCES lore_entries(id) ON DELETE CASCADE,
        target_id INTEGER NOT NULL REFERENCES lore_entries(id) ON DELETE CASCADE, PRIMARY KEY(source_id,target_id));
    ''')
    with db:
        if not db.execute("SELECT 1 FROM archive_settings WHERE key='v7_templates'").fetchone():
            db.executemany('INSERT OR IGNORE INTO lore_templates VALUES(?,?)',[(k,json.dumps(v)) for k,v in TEMPLATE_DEFAULTS.items()])
            db.execute("INSERT INTO archive_settings VALUES('v7_templates','1')")
        if not db.execute("SELECT 1 FROM archive_settings WHERE key='v7_wiki_migration'").fetchone():
            for r in db.execute('SELECT id,body_html FROM lore_entries').fetchall():
                sync_wiki_links(db,r['id'],r['body_html'])
            db.execute("INSERT INTO archive_settings VALUES('v7_wiki_migration','1')")

def snapshot_lore(db,eid):
    r=db.execute('SELECT * FROM lore_entries WHERE id=?',(eid,)).fetchone()
    if r is None: return None
    return {**{k:r[k] for k in REV_FIELDS},'fields':[dict(f) for f in db.execute('SELECT name,value FROM lore_fields WHERE entry_id=? ORDER BY name COLLATE NOCASE',(eid,))]}

def record_lore_revision(db,eid,note):
    data=snapshot_lore(db,eid)
    if data is None: return False
    raw=json.dumps(data,ensure_ascii=False,sort_keys=True)
    latest=db.execute('SELECT snapshot FROM lore_revisions WHERE entry_id=? ORDER BY id DESC LIMIT 1',(eid,)).fetchone()
    if latest and latest[0]==raw: return False
    db.execute('INSERT INTO lore_revisions(entry_id,note,snapshot) VALUES(?,?,?)',(eid,note,raw)); return True

def wiki_targets(body):
    return set(re.findall(r'solarentry:([0-9a-f]{32})(?![0-9a-f])',body or ''))

def sync_wiki_links(db,eid,body):
    db.execute('DELETE FROM lore_wiki_links WHERE source_id=?',(eid,))
    for uid in wiki_targets(body):
        r=db.execute('SELECT entry_id FROM lore_identity WHERE uuid=?',(uid,)).fetchone()
        if r and r[0]!=eid: db.execute('INSERT OR IGNORE INTO lore_wiki_links VALUES(?,?)',(eid,r[0]))

def resolve_wiki_title(db,title,source):
    rows=db.execute('SELECT e.id,e.title,e.universe_id,i.uuid FROM lore_entries e JOIN lore_identity i ON i.entry_id=e.id WHERE e.title=? COLLATE NOCASE',(title.strip(),)).fetchall()
    if len(rows)==1: return rows[0]
    owner=db.execute('SELECT universe_id,kind FROM lore_entries WHERE id=?',(source,)).fetchone()
    if owner:
        scope=source if owner['kind']=='Universe' else owner['universe_id']
        matches=[r for r in rows if scope is not None and (r['universe_id']==scope or r['id']==scope)]
        if len(matches)==1: return matches[0]
    return None

def timeline_rows(db,tid):
    return db.execute('''SELECT t.*,e.title,e.kind FROM timeline_events t JOIN lore_entries e ON e.id=t.entry_id WHERE t.timeline_id=? ORDER BY t.position,t.id''',(tid,)).fetchall()

def timeline_add(db,tid,eid,era='',date=''):
    scope=db.execute('SELECT universe_id FROM timelines WHERE id=?',(tid,)).fetchone()
    entry=db.execute('SELECT id,universe_id FROM lore_entries WHERE id=?',(eid,)).fetchone()
    if not scope or not entry or entry['universe_id']!=scope[0]: raise ValueError('Assign the entry to this timeline’s universe first.')
    with db:
        pos=db.execute('SELECT coalesce(max(position),-1)+1 FROM timeline_events WHERE timeline_id=?',(tid,)).fetchone()[0]
        return db.execute('INSERT INTO timeline_events(timeline_id,entry_id,position,era,date_label) VALUES(?,?,?,?,?)',(tid,eid,pos,era,date)).lastrowid

def timeline_move(db,tid,event,delta):
    ids=[r['id'] for r in timeline_rows(db,tid)]
    if event not in ids: return
    i=ids.index(event); j=i+delta
    if 0<=j<len(ids):
        ids[i],ids[j]=ids[j],ids[i]
        with db: db.executemany('UPDATE timeline_events SET position=? WHERE id=?',[(n,v) for n,v in enumerate(ids)])

def timeline_issues(db,tid):
    rows=timeline_rows(db,tid); pos={r['id']:n for n,r in enumerate(rows)}; issues=[]
    scope=db.execute('SELECT universe_id FROM timelines WHERE id=?',(tid,)).fetchone()
    for r in rows:
        owner=db.execute('SELECT universe_id FROM lore_entries WHERE id=?',(r['entry_id'],)).fetchone()
        if scope and owner and owner[0]!=scope[0]: issues.append(r['title']+' — entry is no longer assigned to this universe.')
        p=r['prerequisite']
        if p is not None and (p not in pos or pos[p]>=pos[r['id']]): issues.append(r['title']+' — prerequisite must appear earlier in this timeline.')
    return issues

def world_checks(db,scope=None):
    rows=db.execute('SELECT e.*,i.uuid FROM lore_entries e JOIN lore_identity i ON i.entry_id=e.id ORDER BY e.title').fetchall()
    relevant=[r for r in rows if scope is None or r['id']==scope or r['universe_id']==scope]
    all_ids={r['uuid']:r for r in rows}; results=[]; names={}
    for r in relevant:
        eid=r['id']; title=r['title']; key=(r['universe_id'],title.casefold())
        if key in names: results.append((eid,'Duplicate title in same scope: '+title))
        names[key]=eid
        if r['kind']!='Universe' and r['universe_id'] is None: results.append((eid,'Unassigned universe: '+title))
        if r['kind']=='Character' and not lore_gallery(db,eid): results.append((eid,'Character has no artwork: '+title))
        if r['kind']!='Universe' and not db.execute('SELECT 1 FROM lore_links WHERE source_id=? OR target_id=? UNION SELECT 1 FROM lore_wiki_links WHERE source_id=? OR target_id=?',(eid,eid,eid,eid)).fetchone(): results.append((eid,'No explicit lore links: '+title))
        parser=PlainHTML(); parser.feed(r['body_html'] or '')
        for name in set(re.findall(r'\[\[([^\[\]\n]+)\]\]',parser.text())):
            if not resolve_wiki_title(db,name,eid): results.append((eid,'Unresolved or ambiguous wiki reference: '+title+' → '+name))
        for u in wiki_targets(r['body_html']):
            if u not in all_ids: results.append((eid,'Broken internal link: '+title))
        if r['status']=='Established':
            for target in db.execute('SELECT e.title FROM lore_entries e WHERE e.status IN (\'Deprecated\',\'Abandoned\') AND e.id IN (SELECT target_id FROM lore_links WHERE source_id=? UNION SELECT target_id FROM lore_wiki_links WHERE source_id=?)',(eid,eid)):
                results.append((eid,'Established lore references inactive entry: '+title+' → '+target[0]))
    for t in db.execute('SELECT id,title FROM timelines WHERE ? IS NULL OR universe_id=?',(scope,scope)):
        results.extend((None,t['title']+': '+msg) for msg in timeline_issues(db,t['id']))
    return results

class PlainHTML(HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True); self.parts=[]; self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ('style','script','head'): self.skip+=1
        elif tag in ('p','br','div','li'): self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in ('style','script','head'): self.skip=max(0,self.skip-1)
    def handle_data(self,data):
        if not self.skip: self.parts.append(data)
    def text(self): return ''.join(self.parts)

class ArchiveLoreDocument(QTextDocument):
    """Only resolve explicitly inserted local archive thumbnails, never remote URLs."""
    def loadResource(self,kind,url):
        match=re.fullmatch(r'solarimage:([0-9a-f]{64})',url.toString())
        if match:
            img=QImage(str(thumb_path(match.group(1))))
            if not img.isNull(): return img
        return None


def world_scope(db,eid):
    r=db.execute('SELECT kind,universe_id FROM lore_entries WHERE id=?',(eid,)).fetchone()
    return (eid if r['kind']=='Universe' else r['universe_id']) if r else None


class TimelineDialog(QDialog):
    def __init__(self,panel):
        super().__init__(panel); self.panel=panel; self.db=panel.db; self.setWindowTitle('Historical timelines'); self.resize(900,610)
        l=QVBoxLayout(self); row=QHBoxLayout(); l.addLayout(row)
        self.universe=QComboBox(); row.addWidget(QLabel('Universe')); row.addWidget(self.universe,1)
        for r in self.db.execute("SELECT id,title FROM lore_entries WHERE kind='Universe' ORDER BY title"):
            self.universe.addItem(r['title'],r['id'])
        self.universe.setCurrentIndex(max(0,self.universe.findData(world_scope(self.db,panel.entry_id))))
        self.timeline=QComboBox(); row.addWidget(QLabel('Timeline')); row.addWidget(self.timeline,1)
        for label,fn in [('+ Timeline',self.new),('Delete timeline…',self.delete_timeline)]:
            b=QPushButton(label); b.clicked.connect(fn); row.addWidget(b)
        self.table=QTableWidget(0,5); self.table.setHorizontalHeaderLabels(['Order','Event / entry','Era','Date / relative date','Prerequisite']); self.table.horizontalHeader().setStretchLastSection(True); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); l.addWidget(self.table,1)
        self.table.cellDoubleClicked.connect(lambda *_:self.open_entry())
        row=QHBoxLayout(); l.addLayout(row)
        for label,fn in [('+ Existing entry',self.add),('+ Historical event',self.create),('Edit event…',self.edit),('Earlier',lambda:self.move(-1)),('Later',lambda:self.move(1)),('Remove',self.remove),('Open entry',self.open_entry)]:
            b=QPushButton(label); b.clicked.connect(fn); row.addWidget(b)
        self.info=QLabel(); self.info.setWordWrap(True); l.addWidget(self.info)
        self.universe.currentIndexChanged.connect(self.load_timelines); self.timeline.currentIndexChanged.connect(self.refresh); self.load_timelines()
    def load_timelines(self,*_):
        old=self.timeline.currentData(); self.timeline.blockSignals(True); self.timeline.clear()
        for r in self.db.execute('SELECT id,title FROM timelines WHERE universe_id=? ORDER BY title',(self.universe.currentData(),)): self.timeline.addItem(r['title'],r['id'])
        self.timeline.setCurrentIndex(max(0,self.timeline.findData(old))); self.timeline.blockSignals(False); self.refresh()
    def refresh(self,*_):
        tid=self.timeline.currentData(); self.table.setRowCount(0); self.rows=timeline_rows(self.db,tid) if tid else []; names={r['id']:r['title'] for r in self.rows}
        for n,r in enumerate(self.rows):
            self.table.insertRow(n)
            for col,val in enumerate([str(n+1),r['title'],r['era'],r['date_label'],names.get(r['prerequisite'],'')]): self.table.setItem(n,col,QTableWidgetItem(val))
        issues=timeline_issues(self.db,tid) if tid else []
        self.info.setText('Relative order is authoritative; date labels are free text. '+('Warnings: '+'; '.join(issues) if issues else f'{len(self.rows)} events. No prerequisite-order warnings.'))
    def selected(self):
        n=self.table.currentRow(); return self.rows[n] if 0<=n<len(self.rows) else None
    def new(self):
        uid=self.universe.currentData()
        if uid is None: return
        title,ok=QInputDialog.getText(self,'New timeline','Timeline name')
        if not ok or not title.strip(): return
        try:
            with self.db: tid=self.db.execute('INSERT INTO timelines(universe_id,title,uuid) VALUES(?,?,?)',(uid,title.strip(),uuid.uuid4().hex)).lastrowid
            self.load_timelines(); self.timeline.setCurrentIndex(self.timeline.findData(tid))
        except sqlite3.Error as e: QMessageBox.warning(self,'Timeline not created',str(e))
    def delete_timeline(self):
        tid=self.timeline.currentData()
        if tid and QMessageBox.question(self,'Delete timeline','Delete this timeline and its ordering? Encyclopedia entries will remain.')==QMessageBox.StandardButton.Yes:
            with self.db: self.db.execute('DELETE FROM timelines WHERE id=?',(tid,))
            self.load_timelines()
    def add(self):
        tid=self.timeline.currentData()
        if not tid: return
        entries={f"{r['title']} — {r['kind']} [#{r['id']}]":r['id'] for r in self.db.execute('SELECT id,title,kind FROM lore_entries WHERE universe_id=? AND id NOT IN (SELECT entry_id FROM timeline_events WHERE timeline_id=?) ORDER BY title',(self.universe.currentData(),tid))}
        if not entries: QMessageBox.information(self,'No eligible entries','Create an entry or assign it to this universe first.'); return
        choice,ok=QInputDialog.getItem(self,'Add event','Entry',list(entries),0,False)
        if ok:
            try: timeline_add(self.db,tid,entries[choice]); self.refresh()
            except (ValueError,sqlite3.Error) as e: QMessageBox.warning(self,'Cannot add event',str(e))
    def create(self):
        tid=self.timeline.currentData(); uid=self.universe.currentData()
        if not tid or not uid: return
        title,ok=QInputDialog.getText(self,'New historical event','Title')
        if ok and title.strip():
            with self.db:
                eid=self.db.execute("INSERT INTO lore_entries(kind,title,universe_id) VALUES('History',?,?)",(title.strip(),uid)).lastrowid
                pos=self.db.execute('SELECT coalesce(max(position),-1)+1 FROM timeline_events WHERE timeline_id=?',(tid,)).fetchone()[0]
                self.db.execute('INSERT INTO timeline_events(timeline_id,entry_id,position) VALUES(?,?,?)',(tid,eid,pos))
            self.refresh(); self.panel.reload_tree()
    def edit(self):
        r=self.selected()
        if r is None: return
        dlg=QDialog(self); dlg.setWindowTitle('Edit timeline event'); f=QFormLayout(dlg); era=QLineEdit(r['era']); date=QLineEdit(r['date_label']); prior=QComboBox(); prior.addItem('None',None)
        for x in self.rows:
            if x['id']!=r['id']: prior.addItem(x['title'],x['id'])
        prior.setCurrentIndex(max(0,prior.findData(r['prerequisite']))); f.addRow('Era',era); f.addRow('Date / relative date',date); f.addRow('Must follow',prior); b=QPushButton('Save'); b.clicked.connect(dlg.accept); f.addRow(b)
        if dlg.exec()==QDialog.DialogCode.Accepted:
            with self.db: self.db.execute('UPDATE timeline_events SET era=?,date_label=?,prerequisite=? WHERE id=?',(era.text(),date.text(),prior.currentData(),r['id']))
            self.refresh()
    def move(self,delta):
        r=self.selected()
        if r is None: return
        timeline_move(self.db,self.timeline.currentData(),r['id'],delta); self.refresh()
        for n,x in enumerate(self.rows):
            if x['id']==r['id']: self.table.selectRow(n); break
    def remove(self):
        r=self.selected()
        if r is not None:
            with self.db: self.db.execute('DELETE FROM timeline_events WHERE id=?',(r['id'],))
            self.refresh()
    def open_entry(self):
        r=self.selected()
        if r is not None: self.accept(); self.panel.navigate_to(r['entry_id'])


class RelationshipNode(QGraphicsRectItem):
    def __init__(self,dialog,eid,title,kind):
        super().__init__(-88,-28,176,56); self.dialog=dialog; self.eid=eid; self.edges=[]
        self.setBrush(QBrush(QColor('#303137'))); self.setPen(QPen(QColor('#d4af66'),1.5)); self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable|QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges|QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        caption=QGraphicsSimpleTextItem(title[:25]+('…' if len(title)>25 else ''),self); caption.setBrush(QBrush(QColor('#eeeeee'))); caption.setPos(-80,-18)
        sub=QGraphicsSimpleTextItem(kind,self); sub.setBrush(QBrush(QColor('#d4af66'))); sub.setPos(-80,3); self.setToolTip('<p>'+html.escape(title+' — '+kind)+'</p>')
    def itemChange(self,change,value):
        result=super().itemChange(change,value)
        if change==QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            for edge in self.edges: edge.update_geometry()
        return result
    def mouseDoubleClickEvent(self,event): self.dialog.accept(); self.dialog.panel.navigate_to(self.eid)


class RelationshipEdge:
    def __init__(self,scene,a,b,label):
        self.a=a; self.b=b; self.line=scene.addLine(0,0,0,0,QPen(QColor('#967d50'),1.6)); self.line.setZValue(-2)
        self.label=scene.addSimpleText(label[:48]); self.label.setBrush(QBrush(QColor('#d9c69b'))); self.label.setZValue(-1); self.label.setToolTip('<p>'+html.escape(label)+'</p>')
        a.edges.append(self); b.edges.append(self); self.update_geometry()
    def update_geometry(self):
        a=self.a.pos(); b=self.b.pos(); self.line.setLine(a.x(),a.y(),b.x(),b.y()); self.label.setPos((a.x()+b.x())/2-self.label.boundingRect().width()/2,(a.y()+b.y())/2-18)


class RelationshipView(QGraphicsView):
    def wheelEvent(self,event):
        s=1.15 if event.angleDelta().y()>0 else 1/1.15
        if .12<self.transform().m11()*s<5: self.scale(s,s)
        event.accept()


class RelationshipDialog(QDialog):
    def __init__(self,panel):
        super().__init__(panel); self.panel=panel; self.db=panel.db; self.setWindowTitle('Relationship explorer'); self.resize(1020,680)
        l=QVBoxLayout(self); row=QHBoxLayout(); l.addLayout(row); self.scope=QComboBox(); self.scope.addItem('Selected entry + direct connections','near'); self.scope.addItem('All linked entries','all')
        for r in self.db.execute("SELECT id,title FROM lore_entries WHERE kind='Universe' ORDER BY title"): self.scope.addItem(r['title'],r['id'])
        row.addWidget(self.scope,1); self.label=QComboBox(); self.label.addItem('All relationship types',None)
        for r in self.db.execute('SELECT DISTINCT label FROM lore_links WHERE label<>\'\' ORDER BY label'): self.label.addItem(r[0],r[0])
        self.label.addItem('Wiki reference','__wiki__'); row.addWidget(self.label)
        b=QPushButton('Fit graph'); b.clicked.connect(self.fit); row.addWidget(b)
        self.scene=QGraphicsScene(self); self.view=RelationshipView(self.scene); self.view.setRenderHint(QPainter.RenderHint.Antialiasing); self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag); l.addWidget(self.view,1); self.info=QLabel(); l.addWidget(self.info)
        self.scope.currentIndexChanged.connect(self.rebuild); self.label.currentIndexChanged.connect(self.rebuild); self.rebuild()
    def rebuild(self,*_):
        self.scene.clear(); scope=self.scope.currentData(); filt=self.label.currentData(); center=self.panel.entry_id
        rows={r['id']:r for r in self.db.execute('SELECT id,title,kind,universe_id FROM lore_entries')}; edges=[tuple(r) for r in self.db.execute('SELECT source_id,target_id,label FROM lore_links') if filt is None or r['label']==filt]
        if filt in (None,'__wiki__'): edges += [(r[0],r[1],'Wiki reference') for r in self.db.execute('SELECT source_id,target_id FROM lore_wiki_links')]
        if scope=='near': edges=[e for e in edges if center in e[:2]]; ids={center} if center in rows else set()
        elif scope=='all': ids=set()
        else:
            ids={i for i,r in rows.items() if i==scope or r['universe_id']==scope}; edges=[e for e in edges if e[0] in ids and e[1] in ids]
        ids.update(i for e in edges for i in e[:2]); ordered=sorted(ids,key=lambda i:(i!=center,rows[i]['title'].casefold(),i)); total=len(ordered); ordered=ordered[:150]; nodes={}
        count=len(ordered)
        for n,i in enumerate(ordered):
            r=rows[i]; node=RelationshipNode(self,i,r['title'],r['kind']); self.scene.addItem(node); cols=max(1,math.ceil(math.sqrt(count))); node.setPos((n%cols)*240,(n//cols)*120); nodes[i]=node
        self.edges=[RelationshipEdge(self.scene,nodes[a],nodes[b],label or 'Related') for a,b,label in edges if a in nodes and b in nodes]
        self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-120,-120,120,120)); self.info.setText(f'{count} / {total} entries · {len(self.edges)} links. Drag nodes; scroll to zoom; double-click to open. Layout resets when filters change.'+(' Display limited to 150 entries; narrow the scope.' if total>150 else '')); self.fit()
    def fit(self):
        if self.scene.items(): self.view.fitInView(self.scene.sceneRect(),Qt.AspectRatioMode.KeepAspectRatio)


class LorePanelV7(LorePanel):
    def __init__(self,window):
        super().__init__(window)
        self.body.setDocument(ArchiveLoreDocument(self.body))
        # QTextEdit's textChanged signal remains connected when its document changes.
        bar=self.layout().itemAt(0).layout(); tools=QPushButton('World tools ▾'); menu=QMenu(tools)
        for text,fn in [('Timelines…',self.timelines),('Relationship explorer…',self.relationships),('Template manager…',self.template_manager),('Universe dashboard / checks…',self.dashboard)]: menu.addAction(text,fn)
        tools.setMenu(menu); bar.addWidget(tools)
        overview=self.editor_tabs.widget(0); form=overview.layout().itemAt(0).layout(); self.visibility=QComboBox(); self.visibility.addItem('Private (default)','private'); self.visibility.addItem('Public candidate','public'); form.addRow('Publication visibility',self.visibility); self.visibility.currentIndexChanged.connect(self.mark_dirty)
        row=QHBoxLayout(); overview.layout().insertLayout(2,row)
        for text,fn in [('Insert wiki link…',self.insert_wiki),('Resolve [[links]]',lambda:self.resolve_wiki()),('Insert image…',self.insert_image),('Read preview…',self.preview)]:
            b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        row.addStretch()
        fields_layout=self.editor_tabs.widget(1).layout(); btn=QPushButton('Apply template…'); btn.clicked.connect(self.apply_template); fields_layout.addWidget(btn)
        rev=QWidget(); rl=QVBoxLayout(rev); self.editor_tabs.addTab(rev,'Revision history'); self.revisions=QListWidget(); rl.addWidget(self.revisions,1)
        row=QHBoxLayout(); rl.addLayout(row)
        for text,fn in [('Compare with current…',self.compare_revision),('Restore content…',self.restore_revision),('Refresh',self.refresh_revisions)]:
            b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        rl.addWidget(QLabel('History covers title, status, summary, appearance, prose, external links and custom fields. It does not restore relationships, images, tags, universe or entry type.'))
        if self.entry_id: self.load_entry(self.entry_id)
    def load_entry(self,eid):
        super().load_entry(eid)
        if not hasattr(self,'visibility') or self.entry_id is None: return
        self.loading=True
        try:
            r=self.db.execute('SELECT visibility FROM lore_identity WHERE entry_id=?',(eid,)).fetchone(); self.visibility.setCurrentIndex(1 if r and r[0]=='public' else 0); self.refresh_revisions()
        finally: self.loading=False
    def save(self):
        eid=self.entry_id
        if eid is None: return True
        self.resolve_wiki(notify=False)
        if not super().save(): return False
        if hasattr(self,'revisions'): self.refresh_revisions()
        return True
    def refresh_links(self):
        super().refresh_links()
        if self.entry_id is None: return
        for table,col,other,widget in [('lore_wiki_links','source_id','target_id',self.links),('lore_wiki_links','target_id','source_id',self.backlinks)]:
            for r in self.db.execute(f'SELECT e.id,e.title FROM {table} l JOIN lore_entries e ON e.id=l.{other} WHERE l.{col}=? ORDER BY e.title',(self.entry_id,)):
                item=QListWidgetItem(r['title']+' — wiki reference (edit in prose)'); item.setData(Qt.ItemDataRole.UserRole,r['id']); item.setData(int(Qt.ItemDataRole.UserRole)+1,'wiki'); widget.addItem(item)
    def remove_link(self):
        item=self.links.currentItem()
        if item and item.data(int(Qt.ItemDataRole.UserRole)+1)=='wiki': QMessageBox.information(self,'Wiki reference','Remove the linked text from the lore editor and save.'); return
        super().remove_link()
    def navigate_to(self,eid):
        if not self.confirm_leave(): return
        self.search.clear(); self.kind_filter.setCurrentIndex(0); self.load_entry(eid); self.reload_tree()
    def timelines(self):
        if self.confirm_leave(): TimelineDialog(self).exec(); self.refresh()
    def relationships(self):
        if self.confirm_leave(): RelationshipDialog(self).exec(); self.refresh()
    def template_manager(self):
        dlg=QDialog(self); dlg.setWindowTitle('Reusable field templates'); dlg.resize(520,470); l=QVBoxLayout(dlg); names=QComboBox(); l.addWidget(names); edit=QPlainTextEdit(); edit.setPlaceholderText('One field name per line'); l.addWidget(edit,1)
        def refresh():
            names.blockSignals(True); names.clear(); names.addItems([r[0] for r in self.db.execute('SELECT name FROM lore_templates ORDER BY name')]); names.blockSignals(False); load()
        def load(*_):
            r=self.db.execute('SELECT fields FROM lore_templates WHERE name=?',(names.currentText(),)).fetchone(); edit.setPlainText('\n'.join(json.loads(r[0])) if r else '')
        def save():
            if not names.currentText(): return
            fields=[]; seen=set()
            for name in edit.toPlainText().splitlines():
                name=name.strip()
                if name and name.casefold() not in seen: fields.append(name); seen.add(name.casefold())
            with self.db: self.db.execute('UPDATE lore_templates SET fields=? WHERE name=?',(json.dumps(fields),names.currentText()))
            QMessageBox.information(dlg,'Template saved','Existing entries are not changed.')
        def add():
            name,ok=QInputDialog.getText(dlg,'New template','Name')
            if ok and name.strip():
                with self.db: self.db.execute('INSERT OR IGNORE INTO lore_templates VALUES(?,?)',(name.strip(),'[]'))
                refresh(); names.setCurrentText(name.strip())
        def delete():
            if names.currentText() and QMessageBox.question(dlg,'Delete template','Delete the template? Existing fields will remain.')==QMessageBox.StandardButton.Yes:
                with self.db: self.db.execute('DELETE FROM lore_templates WHERE name=?',(names.currentText(),))
                refresh()
        names.currentIndexChanged.connect(load); row=QHBoxLayout(); l.addLayout(row)
        for text,fn in [('+ New',add),('Save template',save),('Delete',delete)]:
            b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        refresh(); dlg.exec()
    def apply_template(self):
        templates={r['name']:json.loads(r['fields']) for r in self.db.execute('SELECT * FROM lore_templates ORDER BY name')}
        if not templates: return
        keys=list(templates); choice,ok=QInputDialog.getItem(self,'Apply template','Add missing fields only',keys,keys.index(self.kind.currentText()) if self.kind.currentText() in keys else 0,False)
        if not ok: return
        existing={self.fields.item(n,0).text().casefold() for n in range(self.fields.rowCount()) if self.fields.item(n,0)}
        for name in templates[choice]:
            if name.casefold() in existing: continue
            n=self.fields.rowCount(); self.fields.insertRow(n); self.fields.setItem(n,0,QTableWidgetItem(name)); self.fields.setItem(n,1,QTableWidgetItem('')); existing.add(name.casefold())
        self.mark_dirty()
    def insert_wiki(self):
        rows={f"{r['title']} — {r['kind']} [#{r['id']}]":r for r in self.db.execute('SELECT e.id,e.title,e.kind,i.uuid FROM lore_entries e JOIN lore_identity i ON i.entry_id=e.id WHERE e.id<>? ORDER BY e.title',(self.entry_id,))}
        if not rows: return
        choice,ok=QInputDialog.getItem(self,'Insert wiki link','Entry',list(rows),0,False)
        if ok:
            r=rows[choice]; cur=self.body.textCursor(); self.write_anchor(cur,r['uuid'],r['title']); self.body.setTextCursor(cur); self.body.setFocus()
    def write_anchor(self,cur,uid,title):
        f=QTextCharFormat(); f.setAnchor(True); f.setAnchorHref('solarentry:'+uid); f.setFontUnderline(True); f.setForeground(QColor('#d4af66')); cur.insertText(title,f); cur.setCharFormat(QTextCharFormat())
    def resolve_wiki(self,notify=True):
        doc=self.body.document(); cursor=QTextCursor(doc); expr=QRegularExpression(r'\[\[([^\[\]\n]+)\]\]'); matches=[]; unresolved=[]
        while True:
            cursor=doc.find(expr,cursor)
            if cursor.isNull(): break
            text=cursor.selectedText(); r=resolve_wiki_title(self.db,text[2:-2],self.entry_id)
            if r: matches.append((cursor.selectionStart(),cursor.selectionEnd(),r['uuid'],r['title']))
            else: unresolved.append(text)
        for start,end,uid,title in reversed(matches):
            c=QTextCursor(doc); c.setPosition(start); c.setPosition(end,QTextCursor.MoveMode.KeepAnchor); self.write_anchor(c,uid,title)
        if matches: self.mark_dirty()
        if notify: QMessageBox.information(self,'Wiki references',f'{len(matches)} resolved. {len(unresolved)} unresolved or ambiguous.\n'+', '.join(unresolved[:20]))
    def insert_image(self):
        rows=lore_gallery(self.db,self.entry_id); candidates={f"{Path(r['path']).name if r['path'] else 'Missing'} [{r['hash'][:12]}]":r['hash'] for r in rows if thumb_path(r['hash']).is_file()}
        if not candidates: QMessageBox.information(self,'No images','First link or tag an image to this entry.'); return
        label,ok=QInputDialog.getItem(self,'Insert illustration','Associated image',list(candidates),0,False)
        if ok:
            digest=candidates[label]; im=QImage(str(thumb_path(digest))); fmt=QTextImageFormat(); fmt.setName('solarimage:'+digest); fmt.setWidth(im.width()); fmt.setHeight(im.height()); cur=self.body.textCursor(); cur.insertImage(fmt); self.body.setTextCursor(cur); self.mark_dirty()
    def preview(self):
        dlg=QDialog(self); dlg.setWindowTitle(self.title.text()+' — read preview'); dlg.resize(760,650); l=QVBoxLayout(dlg); browser=QTextBrowser(); browser.setDocument(ArchiveLoreDocument(browser)); browser.setOpenLinks(False); browser.setOpenExternalLinks(False); browser.setHtml(self.body.toHtml()); l.addWidget(browser)
        def follow(url):
            m=re.fullmatch(r'solarentry:([0-9a-f]{32})',url.toString())
            if not m: return
            r=self.db.execute('SELECT entry_id FROM lore_identity WHERE uuid=?',(m.group(1),)).fetchone()
            if r: dlg.accept(); self.navigate_to(r[0])
            else: QMessageBox.information(dlg,'Unavailable entry','This link points to an entry that no longer exists.')
        browser.anchorClicked.connect(follow); dlg.exec()
    def refresh_revisions(self):
        self.revisions.clear()
        for n,r in enumerate(self.db.execute('SELECT id,created,note FROM lore_revisions WHERE entry_id=? ORDER BY id DESC',(self.entry_id,))):
            item=QListWidgetItem(r['created']+' UTC — '+r['note']); item.setData(Qt.ItemDataRole.UserRole,r['id']); self.revisions.addItem(item)
    def revision_data(self):
        item=self.revisions.currentItem()
        if not item: return None
        r=self.db.execute('SELECT snapshot FROM lore_revisions WHERE id=? AND entry_id=?',(item.data(Qt.ItemDataRole.UserRole),self.entry_id)).fetchone(); return json.loads(r[0]) if r else None
    def compare_revision(self):
        data=self.revision_data()
        if not data: return
        now=snapshot_lore(self.db,self.entry_id)
        def lines(x):
            out=[]
            for k in REV_FIELDS:
                value=x[k]
                if k=='body_html': p=PlainHTML(); p.feed(value); value=p.text()
                out.extend((k+': '+value).splitlines())
            out.extend(f"{f['name']}: {f['value']}" for f in x['fields']); return out
        diff='\n'.join(difflib.unified_diff(lines(data),lines(now),fromfile='Selected revision',tofile='Current saved content',lineterm='')) or 'No plain-text differences. Formatting-only changes may not appear.'
        dlg=QDialog(self); dlg.setWindowTitle('Compare revisions'); dlg.resize(850,580); l=QVBoxLayout(dlg); text=QPlainTextEdit(diff); text.setReadOnly(True); l.addWidget(text); dlg.exec()
    def restore_revision(self):
        data=self.revision_data()
        if not data or not self.confirm_leave(): return
        if QMessageBox.question(self,'Restore content','Load this historical content into the editor? Save explicitly to commit it as a new revision.')!=QMessageBox.StandardButton.Yes: return
        self.title.setText(data['title']); self.status.setCurrentText(data['status']); self.summary.setText(data['summary']); self.appearance.setPlainText(data['appearance']); self.external.setPlainText(data['external']); self.body.setHtml(data['body_html']); self.fields.setRowCount(0)
        for f in data['fields']:
            n=self.fields.rowCount(); self.fields.insertRow(n); self.fields.setItem(n,0,QTableWidgetItem(f['name'])); self.fields.setItem(n,1,QTableWidgetItem(f['value']))
        self.mark_dirty(); self.editor_tabs.setCurrentIndex(0)
    def dashboard(self):
        if not self.confirm_leave(): return
        dlg=QDialog(self); dlg.setWindowTitle('Universe dashboard & structural checks'); dlg.resize(850,620); l=QVBoxLayout(dlg); scope=QComboBox(); scope.addItem('All universes / standalone entries',None)
        for r in self.db.execute("SELECT id,title FROM lore_entries WHERE kind='Universe' ORDER BY title"): scope.addItem(r['title'],r['id'])
        scope.setCurrentIndex(max(0,scope.findData(world_scope(self.db,self.entry_id)))); l.addWidget(scope); stats=QLabel(); stats.setWordWrap(True); l.addWidget(stats); issues=QListWidget(); l.addWidget(issues,1)
        def update(*_):
            uid=scope.currentData(); counts=self.db.execute('SELECT kind,count(*) FROM lore_entries WHERE ? IS NULL OR id=? OR universe_id=? GROUP BY kind ORDER BY kind',(uid,uid,uid)).fetchall(); status=self.db.execute('SELECT status,count(*) FROM lore_entries WHERE ? IS NULL OR id=? OR universe_id=? GROUP BY status ORDER BY status',(uid,uid,uid)).fetchall(); found=world_checks(self.db,uid); stats.setText(' · '.join(f'{n} {k}' for k,n in counts)+'\nCanon: '+', '.join(f'{k}: {n}' for k,n in status)+f'\n{len(found)} structural notices. These are not literary contradictions.'); issues.clear()
            for eid,msg in found:
                item=QListWidgetItem(msg); item.setData(Qt.ItemDataRole.UserRole,eid); issues.addItem(item)
        def follow(item):
            eid=item.data(Qt.ItemDataRole.UserRole)
            if eid: dlg.accept(); self.navigate_to(eid)
        scope.currentIndexChanged.connect(update); issues.itemDoubleClicked.connect(follow); update(); dlg.exec()


# v0.8 — Portable, data-only public compendiums.
# Imported worlds never enter the editable archive database or monitored roots.










def package_candidates(db,universe_id):
    rows=db.execute("""SELECT e.*,i.uuid,i.visibility FROM lore_entries e JOIN lore_identity i ON i.entry_id=e.id
       WHERE (e.id=? AND e.kind='Universe') OR (e.universe_id=? AND e.kind<>'Universe') ORDER BY e.kind,e.title""",(universe_id,universe_id)).fetchall()
    return [dict(r) for r in rows if r['visibility']=='public']


def package_assets(db,entries,check=None):
    """Return available associated/inline/cover images; no private metadata exported."""
    found={}
    for e in entries:
        if check: check()
        hashes={r['hash'] for r in lore_gallery(db,e['id']) if not r['hidden']}
        hashes.update(re.findall(r'solarimage:([0-9a-f]{64})',e['body_html']))
        if e['cover_hash']: hashes.add(e['cover_hash'])
        for h in sorted(hashes):
            if not world_hash(h): continue
            if db.execute('SELECT 1 FROM hidden_images WHERE hash=?',(h,)).fetchone(): continue
            r=db.execute('SELECT path FROM paths WHERE hash=? AND present=1 ORDER BY path LIMIT 1',(h,)).fetchone()
            if r:
                found.setdefault(h,{'label':Path(r[0]).name,'entries':[]})['entries'].append(e['title'])
    return found


def package_image(db,digest):
    """Re-encode still images with no source EXIF, prompts, filenames or metadata."""
    import io
    for r in db.execute('SELECT path FROM paths WHERE hash=? AND present=1 ORDER BY path',(digest,)):
        try:
            p=Path(r[0]);
            if p.stat().st_size>WORLD_ASSET_LIMIT: continue
            raw=p.read_bytes()
            if len(raw)>WORLD_ASSET_LIMIT or hashlib.sha256(raw).hexdigest()!=digest: continue
            with Image.open(io.BytesIO(raw)) as source:
                if source.width*source.height>WORLD_PIXELS: continue
                image=ImageOps.exif_transpose(source).convert('RGBA' if 'A' in source.getbands() or 'transparency' in source.info else 'RGB')
                # Copy pixels into a fresh image so Pillow does not carry source info.
                clean=Image.new(image.mode,image.size); clean.paste(image); out=io.BytesIO(); clean.save(out,format='PNG',compress_level=4)
                result=out.getvalue()
                if len(result)>WORLD_ASSET_LIMIT: continue
                return result,clean.width,clean.height
        except (OSError,ValueError,Image.DecompressionBombError): continue
    raise ValueError('An approved image is missing, changed, too large or unreadable: '+digest[:12]+'. Rescan or deselect it.')







def write_world_package(db,universe_id,destination,selected_ids,asset_ids,author,edition,include_timelines=False,include_external=False,presentation=None,progress=None,check=None):
    def report(stage,done,total,detail=""):
        if check: check()
        if progress: progress(stage,done,total,detail)
    report("Preparing export",0,0,"Checking selected public entries and approved artwork…")
    candidates=package_candidates(db,universe_id); selected=set(selected_ids)
    rows=[r for r in candidates if r['id'] in selected]; root=next((r for r in rows if r['id']==universe_id),None)
    if not root or selected!={r['id'] for r in rows}: raise ValueError('Select only public candidates from this universe, including its public Universe entry.')
    if not author.strip() or not edition.strip(): raise ValueError('Author and edition are required.')
    if len(rows)>5000: raise ValueError('Too many entries for one package.')
    available=package_assets(db,rows,check=check); assets=set(asset_ids)
    if not assets<=set(available): raise ValueError('Some approved images are no longer associated or available.')
    ids={r['id']:r['uuid'] for r in rows}; uids=set(ids.values()); entries=[]
    for n,r in enumerate(rows):
        report("Preparing lore",n,len(rows),r['title'])
        hlist=[x['hash'] for x in lore_gallery(db,r['id']) if x['hash'] in assets]
        for h in [r['cover_hash'],*sorted(re.findall(r'solarimage:([0-9a-f]{64})',r['body_html']))]:
            if h in assets and h not in hlist: hlist.append(h)
        entries.append({'id':r['uuid'],'kind':r['kind'],'title':r['title'],'status':r['status'],'summary':r['summary'],'appearance':r['appearance'],
            'body_html':public_html(r['body_html'],uids,assets),'external':r['external'] if include_external else '',
            'fields':[dict(f) for f in db.execute('SELECT name,value FROM lore_fields WHERE entry_id=? ORDER BY name',(r['id'],))],
            'images':hlist,'cover':r['cover_hash'] if r['cover_hash'] in assets else None})
    report("Preparing lore",len(rows),len(rows),"Collecting relationships and timelines…")
    links=[]
    for r in db.execute('SELECT source_id,target_id,label FROM lore_links'):
        if r[0] in ids and r[1] in ids: links.append({'source':ids[r[0]],'target':ids[r[1]],'label':r[2]})
    timelines=[]
    if include_timelines:
        for t in db.execute('SELECT * FROM timelines WHERE universe_id=? ORDER BY title',(universe_id,)):
            events=[r for r in timeline_rows(db,t['id']) if r['entry_id'] in ids]; event_ids={r['id']:ids[r['entry_id']] for r in events}
            if events: timelines.append({'id':t['uuid'],'title':t['title'],'events':[{'entry':ids[r['entry_id']],'era':r['era'],'date':r['date_label'],'prerequisite':event_ids.get(r['prerequisite'])} for r in events]})
    dest=Path(destination); tmp=dest.with_name(dest.name+'.'+uuid.uuid4().hex+'.tmp')
    manifest={'format':WORLD_FORMAT,'format_version':WORLD_VERSION,'universe':root['uuid'],'title':root['title'],'author':author.strip(),'edition':edition.strip(),'entries':entries,'relationships':links,'timelines':timelines,'assets':{}}
    if presentation is not None:
        manifest['presentation']=validate_presentation(presentation, uids, assets)
        if root['uuid'] in manifest['presentation']['spoilers']: raise ValueError('The universe introduction cannot be a spoiler entry.')
    total=0
    try:
        with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_STORED,allowZip64=True) as z:
            report("Encoding artwork",0,len(assets),"Preparing approved images…")
            for n,h in enumerate(sorted(assets)):
                report("Encoding artwork",n,len(assets),available[h]['label'])
                try: raw,w,height=package_image(db,h)
                except ValueError as exc: raise ValueError(available[h]['label']+': '+str(exc)) from exc
                total+=len(raw)
                if total>WORLD_TOTAL_LIMIT: raise ValueError('Package exceeds the 1 GiB uncompressed limit.')
                manifest['assets'][h]={'sha256':hashlib.sha256(raw).hexdigest(),'width':w,'height':height,'bytes':len(raw)}
                z.writestr('assets/'+h+'.png',raw)
                report("Encoding artwork",n+1,len(assets),available[h]['label'])
            report("Writing manifest",0,0,"Writing public lore and package metadata…")
            data=json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf-8')
            if len(data)>WORLD_MANIFEST_LIMIT or total+len(data)>WORLD_TOTAL_LIMIT: raise ValueError('Package exceeds format size limits.')
            z.writestr('manifest.json',data)
        report("Validating package",0,len(assets),"Checking package structure and artwork…")
        read_world_package(tmp,verify_images=True,progress=report,check=check)
        report("Finalizing",0,0,"Saving validated package…")
        os.replace(tmp,dest)
    finally:
        if tmp.exists(): tmp.unlink()
    return manifest






class ExportCancelled(Exception):
    pass


def default_world_export(title,edition):
    """Create a unique output name under the program directory; no silent overwrite."""
    EXPORTS.mkdir(parents=True,exist_ok=True)
    stem=safe_export_name(title)+' - Edition '+safe_export_name(edition)
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
    return EXPORTS/(stem[:140]+' - '+stamp+'-'+uuid.uuid4().hex[:8]+'.solarworld')


def export_log(message):
    """Best-effort diagnostics; logging failures must never block an export."""
    try:
        DATA.mkdir(parents=True,exist_ok=True)
        if (DATA/'export.log').exists() and (DATA/'export.log').stat().st_size>2*1024**2:
            os.replace(DATA/'export.log',DATA/'export.previous.log')
        with (DATA/'export.log').open('a',encoding='utf-8') as f:
            f.write(datetime.now().isoformat(timespec='seconds')+' '+str(message)+'\n')
    except OSError:
        pass


class WorldExportWorker(QThread):
    progress=Signal(str,int,int,str)
    outcome=Signal(str,str)
    def __init__(self,args,parent=None):
        super().__init__(parent); self.args=args
    def check(self):
        if self.isInterruptionRequested(): raise ExportCancelled('Export cancelled.')
    def run(self):
        db=None
        try:
            self.check()
            export_log('Worker started')
            # A separate read-only connection, with a consistent SQLite snapshot.
            db=sqlite3.connect(DB.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)
            db.row_factory=sqlite3.Row; db.execute('PRAGMA query_only=ON'); db.execute('BEGIN')
            write_world_package(db,*self.args,progress=self.progress.emit,check=self.check)
            export_log('Package written: '+str(self.args[1])); self.outcome.emit('success',str(self.args[1]))
        except ExportCancelled:
            export_log('Export cancelled'); self.outcome.emit('cancelled','No completed package was saved.')
        except Exception as exc:
            export_log(traceback.format_exc()); self.outcome.emit('error',f'{type(exc).__name__}: {exc}')
        finally:
            if db is not None: db.close()


class WorldExportProgress(QDialog):
    def __init__(self,parent,args,worker=None,operation='export',destination=None):
        super().__init__(parent); self.setWindowTitle('Exporting universe' if operation=='export' else 'Importing universe' if operation=='import' else 'Validating universe'); self.resize(650,290)
        self.setModal(True); self.start=time.monotonic(); self.phase_start=self.start; self.phase=''; self.completed_units=0; self.total=0; self.result_info=None; self.completed=False
        layout=QVBoxLayout(self)
        self.stage=QLabel('Starting '+operation+'…'); self.stage.setWordWrap(True); layout.addWidget(self.stage)
        self.detail=QLabel('Preparing data…'); self.detail.setTextFormat(Qt.TextFormat.PlainText); self.detail.setWordWrap(True); layout.addWidget(self.detail)
        self.bar=QProgressBar(); self.bar.setRange(0,0); layout.addWidget(self.bar)
        self.clock=QLabel('Elapsed: 0s'); self.clock.setWordWrap(True); layout.addWidget(self.clock)
        label=QLabel(('Destination: ' if operation!='open' else 'Package: ')+str(destination if destination is not None else args[1])); label.setTextFormat(Qt.TextFormat.PlainText); label.setWordWrap(True); label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); layout.addWidget(label)
        self.cancel=QPushButton('Cancel '+operation); self.cancel.clicked.connect(self.cancel_export); layout.addWidget(self.cancel)
        self.worker=worker if worker is not None else WorldExportWorker(args,self); self.worker.setParent(self); self.worker.progress.connect(self.on_progress); self.worker.outcome.connect(self.on_outcome); self.worker.finished.connect(self.on_finished)
        self.timer=QTimer(self); self.timer.setInterval(250); self.timer.timeout.connect(self.tick); self.timer.start()
    def begin(self):
        QTimer.singleShot(0,self.worker.start); self.exec(); self.worker.wait(); return self.result_info
    def on_progress(self,phase,done,total,detail):
        if phase!=self.phase: self.phase=phase; self.phase_start=time.monotonic(); export_log('Stage: '+phase)
        self.completed_units=done; self.total=total; self.stage.setText(phase); self.detail.setText(detail)
        self.bar.setRange(0,total if total>0 else 0)
        if total>0: self.bar.setValue(done); self.bar.setFormat('%v / %m (%p%)')
        self.tick()
    def tick(self):
        elapsed=int(time.monotonic()-self.start); text=f'Elapsed: {elapsed//60}m {elapsed%60:02d}s'
        if self.worker.isInterruptionRequested(): text+='  ·  Cancelling after current operation…'
        elif self.total>0 and 0<self.completed_units<self.total:
            remaining=max(0,int((time.monotonic()-self.phase_start)/self.completed_units*(self.total-self.completed_units)))
            text+=f'  ·  Estimated remaining in this stage: {remaining//60}m {remaining%60:02d}s'
        elif self.total>0 and self.completed_units==0: text+='  ·  Estimating stage duration…'
        else: text+='  ·  Total duration varies with artwork size and disk speed.'
        self.clock.setText(text)
    def cancel_export(self):
        if self.completed: return
        self.worker.requestInterruption(); self.cancel.setEnabled(False); self.tick()
    def reject(self):
        if not self.completed: self.cancel_export(); return
        super().reject()
    def closeEvent(self,event):
        if not self.completed: self.cancel_export(); event.ignore(); return
        super().closeEvent(event)
    def on_outcome(self,status,detail): self.result_info=(status,detail)
    def on_finished(self):
        self.completed=True; self.timer.stop(); self.accept()


class WorldReadWorker(QThread):
    progress=Signal(str,int,int,str)
    outcome=Signal(str,str)
    def __init__(self,path,library=None):
        super().__init__(); self.path=path; self.library=library; self.payload=None
    def check(self):
        if self.isInterruptionRequested(): raise ExportCancelled('Operation cancelled.')
    def run(self):
        try:
            self.check()
            if self.library is not None:
                self.payload=import_world_package(self.path,self.library,progress=self.progress.emit,check=self.check)
            else:
                self.payload=read_world_package(self.path,progress=self.progress.emit,check=self.check)
            self.outcome.emit('success','Validation complete.')
        except ExportCancelled:
            self.outcome.emit('cancelled','Operation cancelled.')
        except Exception as exc:
            diagnostic_log(DATA,traceback.format_exc()); self.outcome.emit('error',f'{type(exc).__name__}: {exc}')


class PublishWorldDialog(QDialog):
    def __init__(self,panel):
        super().__init__(panel); self.panel=panel; self.db=panel.db; self.presentation=None; self.setWindowTitle('Publish universe — .solarworld'); self.resize(960,700)
        l=QVBoxLayout(self); warning=QLabel('Only entries marked Public candidate and assigned to this universe can be selected. Review the actual prose, fields, relationships, and artwork for spoilers or personal information. Private text mentioned inside public entries is not automatically redacted. Clicking Export now creates a shareable file containing the selected public text and approved artwork; nothing is uploaded.'); warning.setWordWrap(True); l.addWidget(warning)
        form=QFormLayout(); l.addLayout(form); self.universe=QComboBox(); form.addRow('Universe',self.universe)
        for r in self.db.execute("SELECT e.id,e.title FROM lore_entries e JOIN lore_identity i ON i.entry_id=e.id WHERE e.kind='Universe' ORDER BY e.title COLLATE NOCASE"):
            self.universe.addItem(r['title'],r['id'])
        self.universe.setEnabled(self.universe.count()>0)
        self.make_public=QPushButton('Mark selected universe root as public candidate…'); self.make_public.clicked.connect(self.mark_public); form.addRow('',self.make_public)
        self.author=QLineEdit(); self.author.setPlaceholderText('Required: public author / pen name'); self.author.setMaxLength(1000); form.addRow('Author',self.author); self.edition=QLineEdit('1.0'); self.edition.setMaxLength(1000); form.addRow('Edition',self.edition)
        self.timeline=QCheckBox('Include timelines (review era names, titles and dates for spoilers)'); l.addWidget(self.timeline); self.external=QCheckBox('Include external URLs / text (check for private links)'); l.addWidget(self.external)
        split=QSplitter(Qt.Orientation.Horizontal); l.addWidget(split,1)
        left=QWidget(); ll=QVBoxLayout(left); ll.addWidget(QLabel('PUBLIC ENTRIES — uncheck any you wish to omit')); self.entries=QListWidget(); ll.addWidget(self.entries,1); self.entries.itemChanged.connect(self.refresh_assets); split.addWidget(left)
        right=QWidget(); rl=QVBoxLayout(right); rl.addWidget(QLabel('APPROVE ARTWORK — unchecked by default')); self.assets=QListWidget(); self.assets.setIconSize(QSize(85,65)); self.assets.itemChanged.connect(self.invalidate_presentation); rl.addWidget(self.assets,1); split.addWidget(right)
        buttons=QHBoxLayout(); rl.addLayout(buttons)
        for name,checked in [('Approve all',True),('Clear artwork',False)]:
            b=QPushButton(name); b.clicked.connect(lambda _,c=checked:self.check_assets(c)); buttons.addWidget(b)
        self.info=QLabel(''); self.info.setWordWrap(True); l.addWidget(self.info)
        self.export_status=QLabel('Ready. Export writes directly to the folder below. Optional presentation settings can be configured separately.'); self.export_status.setWordWrap(True); l.addWidget(self.export_status)
        destination=QLabel('Export destination: '+str(EXPORTS)); destination.setWordWrap(True); destination.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); l.addWidget(destination)
        row=QHBoxLayout(); l.addLayout(row); browse=QPushButton('Open exports folder'); browse.clicked.connect(self.open_exports); row.addWidget(browse); preview=QPushButton('Review selected entries…'); preview.clicked.connect(self.review); row.addWidget(preview); options=QPushButton('Presentation settings…'); options.clicked.connect(self.configure_presentation); row.addWidget(options); reader_preview=QPushButton('Preview as reader…'); reader_preview.clicked.connect(self.preview_reader); row.addWidget(reader_preview); row.addStretch(); row=QHBoxLayout(); l.addLayout(row); row.addStretch(); self.export=QPushButton('Export now (.solarworld)'); self.export.setObjectName('primary'); self.export.clicked.connect(self.publish); self.export.setAutoDefault(False); row.addWidget(self.export); b=QPushButton('Cancel'); b.clicked.connect(self.reject); row.addWidget(b)
        self.universe.currentIndexChanged.connect(self.switch_universe); self.universe.setCurrentIndex(max(0,self.universe.findData(world_scope(self.db,panel.entry_id)))); self.reload()
    def open_exports(self):
        try: EXPORTS.mkdir(parents=True,exist_ok=True)
        except OSError as exc: QMessageBox.warning(self,'Cannot open exports',str(exc)); return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(EXPORTS)))
    def switch_universe(self,*_):
        self.timeline.setChecked(False); self.external.setChecked(False); self.reload()
    def selected_entries(self):
        return [i.data(Qt.ItemDataRole.UserRole) for i in (self.entries.item(n) for n in range(self.entries.count())) if i.checkState()==Qt.CheckState.Checked]
    def selected_assets(self):
        return [i.data(Qt.ItemDataRole.UserRole) for i in (self.assets.item(n) for n in range(self.assets.count())) if i.checkState()==Qt.CheckState.Checked]
    def reload(self,*_):
        self.entries.blockSignals(True); self.entries.clear(); self.assets.clear(); uid=self.universe.currentData()
        for r in package_candidates(self.db,uid) if uid is not None else []:
            item=QListWidgetItem(r['title']+' — '+r['kind']); item.setData(Qt.ItemDataRole.UserRole,r['id']); item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable); item.setCheckState(Qt.CheckState.Checked)
            if r['id']==uid: item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            self.entries.addItem(item)
        self.entries.blockSignals(False); public=uid in self.selected_entries(); self.export.setEnabled(True); self.make_public.setEnabled(uid is not None and not public); self.refresh_assets()
    def refresh_assets(self,*_):
        self.invalidate_presentation()
        uid=self.universe.currentData(); approved=set(self.selected_assets()); ids=set(self.selected_entries()); self.assets.clear()
        rows=[r for r in package_candidates(self.db,uid) if r['id'] in ids] if uid is not None else []
        for h,a in package_assets(self.db,rows).items():
            item=QListWidgetItem(a['label']+' — '+', '.join(a['entries'])); item.setToolTip(', '.join(a['entries'])); item.setData(Qt.ItemDataRole.UserRole,h); item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable); item.setCheckState(Qt.CheckState.Checked if h in approved else Qt.CheckState.Unchecked)
            if thumb_path(h).is_file(): item.setIcon(QIcon(str(thumb_path(h))))
            self.assets.addItem(item)
        self.info.setText(f'{len(rows)} selected public entries · {self.assets.count()} available image candidates. Artwork must be explicitly approved. No original paths, image notes, prompts, revisions, or private entries are packaged.' if uid is not None else 'No Universe entries yet. Create one in Worldbuilding.')
        if uid is not None and uid not in self.selected_entries(): self.info.setText('Selected universe root is private. Mark it as a public candidate to enable publishing. Public child entries can be reviewed now; private entries remain excluded.')
    def mark_public(self):
        uid=self.universe.currentData()
        if uid is None: return
        if QMessageBox.question(self,'Mark root public candidate','Mark this universe root as a public candidate? This does not export it or change the visibility of any child entries. Review its contents before publishing.')!=QMessageBox.StandardButton.Yes: return
        with self.db: self.db.execute("UPDATE lore_identity SET visibility='public' WHERE entry_id=?",(uid,))
        self.reload()
    def check_assets(self,checked):
        for n in range(self.assets.count()): self.assets.item(n).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
    def review(self):
        selected=set(self.selected_entries()); rows=[r for r in package_candidates(self.db,self.universe.currentData()) if r['id'] in selected]; uids={r['uuid'] for r in rows}; chunks=[]
        for r in rows:
            p=PlainHTML(); p.feed(public_html(r['body_html'],uids,set())); fields='\n'.join(f"{f['name']}: {f['value']}" for f in self.db.execute('SELECT name,value FROM lore_fields WHERE entry_id=?',(r['id'],))); links='\n'.join(f"{f['title']}: {f['label']}" for f in self.db.execute('SELECT l.target_id,e.title,l.label FROM lore_links l JOIN lore_entries e ON e.id=l.target_id WHERE l.source_id=?',(r['id'],)) if f['target_id'] in selected); chunks.append('\n'.join([r['title']+' — '+r['kind'],r['status'],r['summary'],r['appearance'],p.text(),fields,links,r['external'] if self.external.isChecked() else '']))
        if self.timeline.isChecked():
            for t in self.db.execute('SELECT * FROM timelines WHERE universe_id=?',(self.universe.currentData(),)):
                ev=[r for r in timeline_rows(self.db,t['id']) if r['entry_id'] in selected]
                if ev: chunks.append(t['title']+'\n'+'\n'.join(f"{r['title']} — {r['era']} — {r['date_label']}" for r in ev))
        dlg=QDialog(self); dlg.setWindowTitle('Review public text'); dlg.resize(850,650); l=QVBoxLayout(dlg); text=QPlainTextEdit('\n\n'+'\n\n'.join(chunks)); text.setReadOnly(True); l.addWidget(text); dlg.exec()
    def invalidate_presentation(self,*_):
        if self.presentation is not None:
            self.presentation=None
            self.export_status.setText('Entry/artwork selection changed. Optional presentation settings reset; configure them again if needed.')
    def configure_presentation(self,*_):
        try:
            uid=self.universe.currentData(); selected=self.selected_entries(); images=self.selected_assets()
            if uid is None or uid not in selected:
                QMessageBox.warning(self,'Universe not ready','Select a universe and mark its root as a public candidate first.'); return
            metadata=PublicationPresentation(self,self.db,uid,selected,images)
            if self.presentation is not None:
                metadata.synopsis.setPlainText(self.presentation.get('synopsis','')); metadata.genre.setText(self.presentation.get('genre','')); metadata.website.setText(self.presentation.get('website',''))
                metadata.cover.setCurrentIndex(max(0,metadata.cover.findData(self.presentation.get('cover'))))
                metadata.theme.setCurrentIndex(max(0,metadata.theme.findData(self.presentation.get('theme','gold'))))
                for n in range(metadata.spoilers.count()):
                    item=metadata.spoilers.item(n); item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in self.presentation.get('spoilers',[]) else Qt.CheckState.Unchecked)
                guide=self.presentation.get('guide',[])
                for pos,key in enumerate(guide):
                    for n in range(metadata.guide.count()):
                        item=metadata.guide.item(n)
                        if item.data(Qt.ItemDataRole.UserRole)==key:
                            item.setCheckState(Qt.CheckState.Checked); metadata.guide.insertItem(pos,metadata.guide.takeItem(n)); break
            if metadata.exec()==QDialog.DialogCode.Accepted:
                self.presentation=metadata.result_data(); self.export_status.setText('Presentation settings saved for this export. Click Export now to write the package.')
        except Exception as exc:
            export_log(traceback.format_exc()); QMessageBox.critical(self,'Presentation settings failed',f'{type(exc).__name__}: {exc}')
    def preview_reader(self,*_):
        import tempfile
        try:
            uid=self.universe.currentData(); selected=self.selected_entries(); images=self.selected_assets()
            if uid is None or uid not in selected:
                QMessageBox.warning(self,'Universe not ready','Mark the universe root public and select the entries to preview.'); return
            with tempfile.TemporaryDirectory(prefix='solararchive-preview-') as tmp:
                path=Path(tmp)/'preview.solarworld'
                args=(uid,path,selected,images,self.author.text().strip() or 'Preview author',self.edition.text().strip() or 'Preview',self.timeline.isChecked(),self.external.isChecked(),self.presentation)
                dialog=WorldExportProgress(self,args); dialog.setWindowTitle('Preparing reader preview'); result=dialog.begin()
                if not result or result[0]!='success':
                    if not result or result[0]!='cancelled': QMessageBox.warning(self,'Preview failed',result[1] if result else 'No result returned.')
                    return
                manifest=read_world_package(path,verify_images=False)
                ExplorerReaderV10(self,path,manifest,preview=True).exec()
                self.export_status.setText('Reader preview closed. No publication was saved or imported.')
        except Exception as exc:
            export_log(traceback.format_exc()); QMessageBox.critical(self,'Preview failed',str(exc))
    def publish(self,*_):
        # The click is observable even if validation fails or worker setup raises.
        export_log('Export button clicked')
        self.export_status.setText('Export requested — checking selection…')
        try:
            self.perform_export()
        except Exception as exc:
            export_log(traceback.format_exc()); self.export_status.setText('Export failed: '+str(exc))
            QMessageBox.critical(self,'Export failed',f'{type(exc).__name__}: {exc}\n\nDiagnostic log: {DATA / "export.log"}')
        finally:
            self.export.setEnabled(True)
    def perform_export(self):
        uid=self.universe.currentData(); selected=self.selected_entries(); images=self.selected_assets()
        if uid is None:
            export_log('Blocked: no universe selected'); self.export_status.setText('Select a universe first.'); QMessageBox.warning(self,'No universe','Create or select a Universe entry first.'); return
        if not self.author.text().strip() or not self.edition.text().strip(): export_log('Blocked: missing author or edition'); self.export_status.setText('Enter a public author name and edition.'); QMessageBox.warning(self,'Missing metadata','Enter a public author name and edition.'); return
        if uid not in selected: export_log('Blocked: universe root is not a selected public entry'); self.export_status.setText('Selected universe root is private. Mark it public first.'); QMessageBox.warning(self,'Universe is private','Mark the selected universe root as a public candidate first.'); return
        presentation=self.presentation
        self.export.setEnabled(False)
        self.export_status.setText(f'Exporting {len(selected)} public entries and {len(images)} approved images…')
        try: path=default_world_export(self.universe.currentText(),self.edition.text())
        except OSError as exc: raise OSError('Cannot create exports folder: '+str(exc)) from exc
        args=(uid,path,selected,images,self.author.text(),self.edition.text(),self.timeline.isChecked(),self.external.isChecked(),presentation)
        export_log('Starting export to '+str(path))
        progress_dialog=WorldExportProgress(self,args)
        result=progress_dialog.begin()
        if not result: raise RuntimeError('The export worker finished without reporting a result.')
        status,detail=result
        if status=='cancelled': self.export_status.setText('Export cancelled.'); QMessageBox.information(self,'Export cancelled',detail); return
        if status!='success': self.export_status.setText('Export failed: '+detail); QMessageBox.critical(self,'Export failed',detail+'\n\nNo completed package was saved to:\n'+str(path)+'\n\nDiagnostic log: '+str(DATA/'export.log')); return
        if not path.is_file(): raise RuntimeError('Export reported success but the output file is missing.')
        self.export_status.setText('Exported successfully: '+str(path))
        msg=QMessageBox(self); msg.setWindowTitle('Package exported'); msg.setIcon(QMessageBox.Icon.Information)
        msg.setText('Universe exported successfully.'); msg.setInformativeText(str(path)+'\n\nSize: '+f'{path.stat().st_size/1024**2:.2f} MB'+'\nYour editable universe remains unchanged.')
        folder=msg.addButton('Open exports folder',QMessageBox.ButtonRole.ActionRole); copy=msg.addButton('Copy file path',QMessageBox.ButtonRole.ActionRole); msg.addButton(QMessageBox.StandardButton.Ok); msg.exec()
        if msg.clickedButton()==folder: QDesktopServices.openUrl(QUrl.fromLocalFile(str(EXPORTS)))
        elif msg.clickedButton()==copy: QApplication.clipboard().setText(str(path))
        self.accept()




class PackageDocument(QTextDocument):
    def __init__(self,path,manifest,parent=None):
        super().__init__(parent); self.path=path; self.manifest=manifest
    def loadResource(self,kind,url):
        match=re.fullmatch(r'solarimage:([0-9a-f]{64})',url.toString())
        if match and match.group(1) in self.manifest['assets']:
            try:
                raw=verified_asset_bytes(self.path,self.manifest,match.group(1))
                im=QImage.fromData(raw,'PNG'); return im.scaled(480,480,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation) if not im.isNull() else None
            except (OSError,ValueError,zipfile.BadZipFile,KeyError,Image.DecompressionBombError): return None
        return None


class WorldReader(QDialog):
    """Read-only viewer. No access to local lore database or external resources."""
    def __init__(self,parent,path,manifest):
        super().__init__(parent); self.path=path; self.m=manifest; self.entries={r['id']:r for r in manifest['entries']}; self.current=None; self.setWindowTitle(manifest['title']+' — read-only compendium'); self.resize(1100,760)
        l=QVBoxLayout(self); heading=QLabel(); heading.setTextFormat(Qt.TextFormat.PlainText); heading.setText(f"{manifest['title']}  ·  {manifest['author']}  ·  Edition {manifest['edition']}  ·  READ ONLY"); heading.setObjectName('brand'); heading.setWordWrap(True); l.addWidget(heading)
        top=QHBoxLayout(); l.addLayout(top); self.search=QLineEdit(); self.search.setPlaceholderText('Search titles, lore and fields…'); self.search.textChanged.connect(self.populate); top.addWidget(self.search,1); home=QPushButton('Universe home'); home.clicked.connect(lambda:self.open_entry(self.m['universe'])); top.addWidget(home); timeline=QPushButton('Timelines…'); timeline.setEnabled(bool(self.m['timelines'])); timeline.clicked.connect(self.timelines); top.addWidget(timeline)
        split=QSplitter(Qt.Orientation.Horizontal); l.addWidget(split,1); self.tree=QTreeWidget(); self.tree.setHeaderHidden(True); self.tree.itemClicked.connect(self.tree_click); split.addWidget(self.tree)
        right=QWidget(); rl=QVBoxLayout(right); self.browser=QTextBrowser(); self.doc=PackageDocument(path,manifest,self.browser); self.browser.setDocument(self.doc); self.browser.setOpenLinks(False); self.browser.setOpenExternalLinks(False); self.browser.anchorClicked.connect(self.follow); rl.addWidget(self.browser,1)
        self.gallery=QListWidget(); self.gallery.setViewMode(QListWidget.ViewMode.IconMode); self.gallery.setIconSize(QSize(120,90)); self.gallery.setGridSize(QSize(145,115)); self.gallery.setMaximumHeight(180); self.gallery.setMovement(QListWidget.Movement.Static); self.gallery.itemDoubleClicked.connect(self.open_image); rl.addWidget(self.gallery); self.gallery_info=QLabel(); rl.addWidget(self.gallery_info); more=QPushButton('More gallery images'); more.clicked.connect(self.more_images); rl.addWidget(more); self.more=more
        split.addWidget(right); split.setSizes([300,780]); self.populate(); self.open_entry(manifest['universe'])
    def populate(self,*_):
        query=self.search.text().strip().casefold(); self.tree.clear(); groups={}
        for e in sorted(self.entries.values(),key=lambda x:(x['kind'],x['title'].casefold())):
            if query and query not in ' '.join([e['title'],e['summary'],e['appearance'],e['body_html'],*[f['name']+' '+f['value'] for f in e['fields']]]).casefold(): continue
            if e['kind'] not in groups:
                group=QTreeWidgetItem([e['kind']]); self.tree.addTopLevelItem(group); groups[e['kind']]=group
            item=QTreeWidgetItem([e['title']]); item.setData(0,Qt.ItemDataRole.UserRole,e['id']); groups[e['kind']].addChild(item)
        self.tree.expandAll()
    def tree_click(self,item,*_):
        uid=item.data(0,Qt.ItemDataRole.UserRole)
        if uid: self.open_entry(uid)
    def follow(self,url):
        m=re.fullmatch(r'solarentry:([0-9a-f]{32})',url.toString())
        if m and m.group(1) in self.entries: self.open_entry(m.group(1))
    def open_entry(self,uid):
        if uid not in self.entries: return
        self.current=uid; e=self.entries[uid]; esc=html.escape
        def p(text): return esc(text).replace('\n','<br>')
        chunks=[f'<h1>{esc(e["title"])}</h1><p>{esc(e["kind"])} · {esc(e["status"])}</p>']
        if e['cover']: chunks.append(f'<img src="solarimage:{e["cover"]}" width="320" />')
        for k,label in [('summary','Summary'),('appearance','Appearance / key details')]:
            if e[k]: chunks.append(f'<h2>{label}</h2><p>{p(e[k])}</p>')
        chunks.append(e['body_html'])
        if e['fields']: chunks.append('<h2>Details</h2>'+''.join(f'<p><b>{esc(f["name"])}</b>: {p(f["value"])}</p>' for f in e['fields']))
        if e['external']: chunks.append('<h2>External references (text only)</h2><p>'+p(e['external'])+'</p>')
        related=[]
        for r in self.m['relationships']:
            if r['source']==uid or r['target']==uid:
                other=r['target'] if r['source']==uid else r['source']; related.append(f'<li><a href="solarentry:{other}">{esc(self.entries[other]["title"])}</a> — {esc(r["label"] or "related")}{" (incoming)" if r["target"]==uid else ""}</li>')
        for other in self.entries.values():
            if other['id']!=uid and uid in wiki_targets(other['body_html']): related.append(f'<li><a href="solarentry:{other["id"]}">{esc(other["title"])}</a> — referenced by</li>')
        if related: chunks.append('<h2>Related entries / backlinks</h2><ul>'+''.join(related)+'</ul>')
        self.browser.setHtml(''.join(chunks)); self.gallery.clear(); self.gallery_pos=0; self.more_images()
    def image_bytes(self,h):
        return verified_asset_bytes(self.path,self.m,h)
    def more_images(self):
        hashes=list(dict.fromkeys(self.entries[self.current]['images'])); stop=min(self.gallery_pos+60,len(hashes))
        for h in hashes[self.gallery_pos:stop]:
            item=QListWidgetItem(h[:12]); item.setData(Qt.ItemDataRole.UserRole,h)
            try:
                im=QImage.fromData(self.image_bytes(h)); item.setIcon(QIcon(QPixmap.fromImage(im.scaled(120,90,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))))
            except Exception: item.setText('Unavailable image')
            self.gallery.addItem(item)
        self.gallery_pos=stop; self.more.setEnabled(stop<len(hashes)); self.gallery_info.setText(f'{stop} / {len(hashes)} illustrations · double-click to view')
    def open_image(self,item):
        try:
            raw=self.image_bytes(item.data(Qt.ItemDataRole.UserRole)); im=QImage.fromData(raw)
            if im.isNull(): raise ValueError('Unable to decode image.')
            dlg=QDialog(self); dlg.setWindowTitle('Compendium illustration'); dlg.resize(1000,750); l=QVBoxLayout(dlg); scroll=QScrollArea(); scroll.setWidgetResizable(False); label=QLabel(); label.setPixmap(QPixmap.fromImage(im)); label.adjustSize(); scroll.setWidget(label); l.addWidget(scroll,1); dlg.exec()
        except Exception as exc: QMessageBox.warning(self,'Image unavailable',str(exc))
    def timelines(self):
        dlg=QDialog(self); dlg.setWindowTitle('Published timelines'); dlg.resize(700,520); l=QVBoxLayout(dlg); selector=QComboBox(); l.addWidget(selector); events=QListWidget(); l.addWidget(events,1)
        for t in self.m['timelines']: selector.addItem(t['title'],t['id'])
        def refresh(*_):
            events.clear(); t=next((x for x in self.m['timelines'] if x['id']==selector.currentData()),None)
            for ev in t['events'] if t else []:
                item=QListWidgetItem(' · '.join(x for x in [ev['era'],ev['date'],self.entries[ev['entry']]['title']] if x)); item.setData(Qt.ItemDataRole.UserRole,ev['entry']); events.addItem(item)
        def follow(item): dlg.accept(); self.open_entry(item.data(Qt.ItemDataRole.UserRole))
        selector.currentIndexChanged.connect(refresh); events.itemDoubleClicked.connect(follow); refresh(); dlg.exec()


class WorldLibrary(QWidget):
    def __init__(self,parent):
        super().__init__(parent); self.library=DATA/'compendiums'; self.library.mkdir(exist_ok=True); l=QVBoxLayout(self); top=QHBoxLayout(); l.addLayout(top); label=QLabel('UNIVERSE LIBRARY'); label.setObjectName('brand'); top.addWidget(label); top.addStretch()
        for name,fn in [('Import .solarworld…',self.import_file),('Open selected',self.open_selected),('Remove local copy…',self.remove_selected),('Refresh',self.refresh)]:
            b=QPushButton(name); b.clicked.connect(fn); top.addWidget(b)
        note=QLabel('Imported worlds are read-only and independent of your editable archive. Each edition is stored as a separate package. No accounts or external servers are used.'); note.setWordWrap(True); l.addWidget(note); self.list=QListWidget(); self.list.itemDoubleClicked.connect(lambda _:self.open_selected()); l.addWidget(self.list,1); self.refresh()
    def refresh(self):
        self.list.clear()
        for path in sorted(self.library.glob('*.solarworld')):
            try:
                m=read_world_package(path,verify_images=False); text=f"{m['title']} — {m['author']} | Edition {m['edition']} | {len(m['entries'])} entries · {len(m['assets'])} illustrations"
            except Exception: text='Unreadable package — '+path.name
            item=QListWidgetItem(text); item.setData(Qt.ItemDataRole.UserRole,str(path)); self.list.addItem(item)
    def open_exports(self):
        try: EXPORTS.mkdir(parents=True,exist_ok=True)
        except OSError as exc: QMessageBox.warning(self,'Cannot open exports',str(exc)); return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(EXPORTS)))
    def import_file(self):
        path,_=QFileDialog.getOpenFileName(self,'Import a universe',str(EXPORTS if EXPORTS.is_dir() else BASE),'SolarArchive worlds (*.solarworld)')
        if not path: return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try: dest,m,new=import_world_package(path,self.library)
        except Exception as exc: QMessageBox.warning(self,'Import rejected',str(exc)); return
        finally: QApplication.restoreOverrideCursor()
        self.refresh()
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole)==str(dest): self.list.setCurrentRow(i); break
        message=QMessageBox(self); message.setWindowTitle('Universe library'); message.setTextFormat(Qt.TextFormat.PlainText); message.setText(m['title']+(' imported successfully.' if new else ' is already in your library.')); message.exec()
    def selected(self):
        item=self.list.currentItem(); return Path(item.data(Qt.ItemDataRole.UserRole)) if item else None
    def open_selected(self):
        p=self.selected()
        if p is None: return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try: m=read_world_package(p,verify_images=True)
        except Exception as exc: QMessageBox.warning(self,'Cannot open package',str(exc)); return
        finally: QApplication.restoreOverrideCursor()
        WorldReader(self,p,m).exec()
    def remove_selected(self):
        p=self.selected()
        if p is None: return
        if QMessageBox.question(self,'Remove local copy','Remove this imported compendium from your library? This deletes only the copy managed by SolarArchive, not the original package or any editable lore.')!=QMessageBox.StandardButton.Yes: return
        try: p.unlink(); self.refresh()
        except OSError as exc: QMessageBox.warning(self,'Removal failed',str(exc))


# v0.9 — presentation and reader state, separate from creator data.
class PublicationPresentation(QDialog):
    def __init__(self,parent,db,uid,selected,assets):
        super().__init__(parent); self.setWindowTitle('Publication presentation'); self.resize(720,650)
        l=QVBoxLayout(self); note=QLabel('Optional public metadata. Only approved artwork and selected public entries are available. Review all text and the reading order before continuing.'); note.setWordWrap(True); l.addWidget(note)
        root=db.execute('SELECT summary,cover_hash FROM lore_entries WHERE id=?',(uid,)).fetchone()
        form=QFormLayout(); l.addLayout(form); self.synopsis=QPlainTextEdit(root['summary']); self.synopsis.setMaximumHeight(110); form.addRow('Public synopsis',self.synopsis); self.genre=QLineEdit(); form.addRow('Genre',self.genre); self.website=QLineEdit(); form.addRow('Website (public text)',self.website); self.cover=QComboBox(); self.cover.addItem('Use universe entry cover if approved',None)
        candidates=package_assets(db,[r for r in package_candidates(db,uid) if r['id'] in selected])
        for h in assets: self.cover.addItem(QIcon(str(thumb_path(h))),candidates.get(h,{}).get('label',h[:12]),h)
        form.addRow('Landing page cover',self.cover)
        self.theme=QComboBox()
        for key,colors in READER_THEMES.items(): self.theme.addItem(colors[0],key)
        form.addRow('Reader theme',self.theme)
        tabs=QTabWidget(); l.addWidget(tabs,1); guide_page=QWidget(); gl=QVBoxLayout(guide_page)
        gl.addWidget(QLabel('Check entries, then arrange them in reading order.')); self.guide=QListWidget(); gl.addWidget(self.guide,1); tabs.addTab(guide_page,'Recommended reading')
        spoiler_page=QWidget(); sl=QVBoxLayout(spoiler_page); note=QLabel('Checked entries are hidden until a reader chooses to reveal spoilers. This is not secrecy: all included text and artwork are in the file, and older readers ignore these flags. Review unmarked prose, artwork and timeline titles yourself.'); note.setWordWrap(True); sl.addWidget(note); self.spoilers=QListWidget(); sl.addWidget(self.spoilers,1); tabs.addTab(spoiler_page,'Spoiler entries')
        for r in package_candidates(db,uid):
            if r['id'] not in selected or r['id']==uid: continue
            i=QListWidgetItem(r['title']+' — '+r['kind']); i.setData(Qt.ItemDataRole.UserRole,r['uuid']); i.setCheckState(Qt.CheckState.Unchecked); self.guide.addItem(i)
            copy=QListWidgetItem(i); self.spoilers.addItem(copy)
        row=QHBoxLayout(); l.addLayout(row)
        for text,fn in [('Earlier',lambda:self.move_guide(-1)),('Later',lambda:self.move_guide(1)),('Save presentation settings',self.confirm),('Cancel',self.reject)]:
            b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
    def move_guide(self,delta):
        n=self.guide.currentRow(); target=n+delta
        if n>=0 and 0<=target<self.guide.count(): self.guide.insertItem(target,self.guide.takeItem(n)); self.guide.setCurrentRow(target)
    def result_data(self):
        return {'synopsis':self.synopsis.toPlainText(),'genre':self.genre.text(),'website':self.website.text(),'cover':self.cover.currentData(),'theme':self.theme.currentData(),'spoilers':[self.spoilers.item(n).data(Qt.ItemDataRole.UserRole) for n in range(self.spoilers.count()) if self.spoilers.item(n).checkState()==Qt.CheckState.Checked],'guide':[self.guide.item(n).data(Qt.ItemDataRole.UserRole) for n in range(self.guide.count()) if self.guide.item(n).checkState()==Qt.CheckState.Checked]}
    def confirm(self):
        d=self.result_data()
        if len(d['synopsis'])>16000 or len(d['genre'])>300 or len(d['website'])>2000: QMessageBox.warning(self,'Text too long','Synopsis: 16,000 characters; genre: 300; website: 2,000.'); return
        self.accept()


def reader_state_path(path):
    # Key by immutable package bytes, not title or author claims. The imported name is its digest.
    key=Path(path).stem
    if not world_hash(key): key=fingerprint(Path(path))
    return DATA/'reader_state'/(key+'.json')


def load_reader_state(path,entries):
    valid=set(entries)
    try:
        raw=json.loads(reader_state_path(path).read_text(encoding='utf-8'))
        if not isinstance(raw,dict): raw={}
    except (OSError,ValueError): raw={}
    def ids(key):
        values=raw.get(key,[])
        return list(dict.fromkeys(x for x in values if isinstance(x,str) and x in valid)) if isinstance(values,list) else []
    last=raw.get('last'); return {'visited':ids('visited'),'bookmarks':ids('bookmarks'),'recent':ids('recent')[:200],'last':last if isinstance(last,str) and last in valid else None,'updated':raw.get('updated',0) if type(raw.get('updated')) in (float,int) and 0<=raw.get('updated',0)<=1e12 else 0}


def save_reader_state(path,state):
    dest=reader_state_path(path); dest.parent.mkdir(parents=True,exist_ok=True); temp=dest.with_name(dest.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        temp.write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8'); os.replace(temp,dest)
    finally:
        if temp.exists(): temp.unlink()


def package_thumb(path,manifest,h,w=140,height=170):
    if h not in manifest['assets']: return QIcon()
    try:
        raw=verified_asset_bytes(path,manifest,h); im=QImage.fromData(raw,'PNG')
        if im.isNull(): return QIcon()
        return QIcon(QPixmap.fromImage(im.scaled(w,height,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)))
    except (OSError,ValueError,zipfile.BadZipFile,KeyError,Image.DecompressionBombError): return QIcon()


class PublishedGraph(QDialog):
    def __init__(self,reader):
        super().__init__(reader); self.panel=reader; self.setWindowTitle('Published relationships'); self.resize(980,650); self.reader=reader
        l=QVBoxLayout(self); bar=QHBoxLayout(); l.addLayout(bar); self.scope=QComboBox(); self.scope.addItem('All connected entries','all'); self.scope.addItem('Current entry and neighbors','near'); self.scope.setEnabled(bool(reader.current)); bar.addWidget(self.scope,1); self.label=QComboBox(); self.label.addItem('All relationships',None)
        self.all_edges=[(r['source'],r['target'],r['label'] or 'Related') for r in reader.m['relationships']]
        self.all_edges+= [(e['id'],target,'Wiki reference') for e in reader.entries.values() for target in wiki_targets(e['body_html']) if target in reader.entries and target!=e['id']]
        self.all_edges=list(dict.fromkeys(self.all_edges))
        for label in sorted({e[2] for e in self.all_edges}): self.label.addItem(label,label)
        bar.addWidget(self.label); fit=QPushButton('Fit'); fit.clicked.connect(self.fit); bar.addWidget(fit)
        self.scene=QGraphicsScene(self); self.view=RelationshipView(self.scene); self.view.setRenderHint(QPainter.RenderHint.Antialiasing); self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag); l.addWidget(self.view,1); self.info=QLabel(); l.addWidget(self.info); self.scope.currentIndexChanged.connect(self.rebuild); self.label.currentIndexChanged.connect(self.rebuild); self.rebuild()
    def rebuild(self,*_):
        self.scene.clear(); self.edges=[]; center=self.reader.current; near=self.scope.currentData()=='near'; label=self.label.currentData(); edges=[e for e in self.all_edges if (label is None or e[2]==label) and (not near or center in e[:2])]; ids={x for e in edges for x in e[:2]};
        if near and center in self.reader.entries: ids.add(center)
        ordered=sorted(ids,key=lambda x:(x!=center,self.reader.entries[x]['title'].casefold(),x)); total=len(ordered); ordered=ordered[:150]; cols=max(1,math.ceil(math.sqrt(len(ordered)))); nodes={}
        for i,uid in enumerate(ordered):
            e=self.reader.entries[uid]; node=RelationshipNode(self,uid,e['title'],e['kind']); self.scene.addItem(node); node.setPos((i%cols)*240,(i//cols)*120); nodes[uid]=node
        self.edges=[RelationshipEdge(self.scene,nodes[a],nodes[b],label) for a,b,label in edges if a in nodes and b in nodes]; self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-100,-100,100,100)); self.info.setText(f'{len(nodes)} / {total} entries · {len(self.edges)} links. Drag nodes; wheel zoom; double-click to read.'); self.fit()
    def fit(self):
        if self.scene.items(): self.view.fitInView(self.scene.sceneRect(),Qt.AspectRatioMode.KeepAspectRatio)


class ExplorerReader(WorldReader):
    """Presentation-focused, read-only reader. Only reader-state JSON is written."""
    def __init__(self,parent,path,manifest):
        QDialog.__init__(self,parent); self.path=Path(path); self.m=manifest; self.entries={e['id']:e for e in manifest['entries']}; self.presentation=presentation_for(manifest); self.state=load_reader_state(path,self.entries); self.current=None; self.route_history=[]; self.route_index=-1; self.route=None; self.directory_items=[]; self.dir_offset=0; self.setWindowTitle(manifest['title']+' — SolarArchive Explorer'); self.resize(1180,800)
        l=QVBoxLayout(self); top=QHBoxLayout(); l.addLayout(top)
        self.heading=QLabel(manifest['title']); self.heading.setTextFormat(Qt.TextFormat.PlainText); self.heading.setObjectName('brand'); top.addWidget(self.heading,1); self.progress=QLabel(); top.addWidget(self.progress); close=QPushButton('Back to library'); close.clicked.connect(self.accept); top.addWidget(close)
        tools=QHBoxLayout(); l.addLayout(tools)
        def button(text,fn):
            b=QPushButton(text); b.clicked.connect(fn); tools.addWidget(b); return b
        self.back=button('←',lambda:self.history_move(-1)); self.forward=button('→',lambda:self.history_move(1)); button('Home',lambda:self.navigate('home')); button('Random',self.random_entry); self.bookmark=button('Bookmark',self.toggle_bookmark); button('Bookmarks',lambda:self.navigate('bookmarks')); button('Recent',lambda:self.navigate('recent')); button('Unread',lambda:self.navigate('unread')); button('Timelines',self.timelines).setEnabled(bool(manifest['timelines'])); button('Connections',lambda:PublishedGraph(self).exec()); button('Gallery',lambda:self.navigate('gallery')); tools.addStretch()
        self.crumb=QLabel(); self.crumb.setTextFormat(Qt.TextFormat.PlainText); l.addWidget(self.crumb)
        split=QSplitter(Qt.Orientation.Horizontal); l.addWidget(split,1); left=QWidget(); ll=QVBoxLayout(left); self.search=QLineEdit(); self.search.setPlaceholderText('Search all published lore…'); ll.addWidget(self.search); self.tree=QTreeWidget(); self.tree.setHeaderHidden(True); self.tree.itemClicked.connect(self.tree_click); ll.addWidget(self.tree,1); split.addWidget(left)
        right=QWidget(); rl=QVBoxLayout(right); self.pages=QStackedWidget(); rl.addWidget(self.pages,1)
        article=QWidget(); al=QVBoxLayout(article); al.setContentsMargins(0,0,0,0); self.browser=QTextBrowser(); self.doc=PackageDocument(self.path,manifest,self.browser); self.browser.setDocument(self.doc); self.browser.setOpenLinks(False); self.browser.setOpenExternalLinks(False); self.browser.anchorClicked.connect(self.follow); self.doc.setDefaultStyleSheet('h1,h2,h3 {color:#d4af66;} a {color:#e3c47e;} p {line-height:145%;}'); al.addWidget(self.browser,1)
        self.gallery=QListWidget(); self.gallery.setViewMode(QListWidget.ViewMode.IconMode); self.gallery.setIconSize(QSize(120,90)); self.gallery.setGridSize(QSize(145,115)); self.gallery.setMaximumHeight(160); self.gallery.setMovement(QListWidget.Movement.Static); self.gallery.itemDoubleClicked.connect(self.open_image); al.addWidget(self.gallery); self.gallery_info=QLabel(); al.addWidget(self.gallery_info); self.more=QPushButton('More gallery images'); self.more.clicked.connect(self.more_images); al.addWidget(self.more); self.pages.addWidget(article)
        directory=QWidget(); dl=QVBoxLayout(directory); self.dir_title=QLabel(); self.dir_title.setTextFormat(Qt.TextFormat.PlainText); self.dir_title.setObjectName('brand'); dl.addWidget(self.dir_title); self.directory=QListWidget(); self.directory.setViewMode(QListWidget.ViewMode.IconMode); self.directory.setResizeMode(QListWidget.ResizeMode.Adjust); self.directory.setMovement(QListWidget.Movement.Static); self.directory.setIconSize(QSize(150,175)); self.directory.setGridSize(QSize(185,225)); self.directory.setWordWrap(True); self.directory.itemActivated.connect(self.directory_open); dl.addWidget(self.directory,1); self.dir_more=QPushButton('Load more'); self.dir_more.clicked.connect(self.fill_directory); dl.addWidget(self.dir_more); self.pages.addWidget(directory); split.addWidget(right); split.setSizes([260,850]); self.search.textChanged.connect(self.populate); self.populate(); self.navigate('home')
        self.shortcuts=[]
        for key,fn in [('Alt+Left',lambda:self.history_move(-1)),('Alt+Right',lambda:self.history_move(1)),('Ctrl+L',self.search.setFocus)]:
            short=QShortcut(QKeySequence(key),self); short.activated.connect(fn); self.shortcuts.append(short)
    def persist(self):
        self.state['updated']=time.time()
        try: save_reader_state(self.path,self.state)
        except OSError as exc: self.progress.setToolTip('<p>'+html.escape('Reader progress could not be saved: '+str(exc))+'</p>')
    def refresh_progress(self):
        total=len(self.entries); visited=len(self.state['visited']); self.progress.setText(f'{visited}/{total} explored ({round(100*visited/max(1,total))}%)'); self.bookmark.setEnabled(self.current is not None); self.bookmark.setText('Remove bookmark' if self.current in self.state['bookmarks'] else 'Bookmark'); self.back.setEnabled(self.route_index>0); self.forward.setEnabled(self.route_index<len(self.route_history)-1)
    def populate(self,*_):
        query=self.search.text().strip().casefold(); self.tree.clear(); groups={}; seen=set(self.state['visited']); saved=set(self.state['bookmarks'])
        for e in sorted(self.entries.values(),key=lambda x:(x['kind'],x['title'].casefold())):
            if query and query not in ' '.join([e['title'],e['summary'],e['appearance'],e['body_html'],*[f['name']+' '+f['value'] for f in e['fields']]]).casefold(): continue
            if e['kind'] not in groups:
                group=QTreeWidgetItem([e['kind']]); group.setData(0,Qt.ItemDataRole.UserRole,('directory',e['kind'])); self.tree.addTopLevelItem(group); groups[e['kind']]=group
            marker=('★ ' if e['id'] in saved else '')+('• ' if e['id'] not in seen else ''); item=QTreeWidgetItem([marker+e['title']]); item.setData(0,Qt.ItemDataRole.UserRole,('entry',e['id'])); groups[e['kind']].addChild(item)
        self.tree.expandAll()
    def tree_click(self,item,*_):
        route=item.data(0,Qt.ItemDataRole.UserRole)
        if route: self.navigate(*route)
    def navigate_to(self,uid): self.open_entry(uid)
    def open_entry(self,uid):
        if uid in self.entries: self.navigate('entry',uid)
    def navigate(self,kind,arg=None):
        route=(kind,arg)
        if route!=self.route:
            self.route_history=self.route_history[:self.route_index+1]+[route]; self.route_index=len(self.route_history)-1
        self.render_route(route)
    def history_move(self,delta):
        pos=self.route_index+delta
        if 0<=pos<len(self.route_history): self.route_index=pos; self.render_route(self.route_history[pos])
    def follow(self,url):
        text=url.toString(); match=re.fullmatch(r'solarentry:([0-9a-f]{32})',text)
        if match: self.open_entry(match.group(1)); return
        match=re.fullmatch(r'solarpage:(home|guide|gallery|unread|recent|bookmarks|random|continue|directory-[0-9]+)',text)
        if not match: return
        key=match.group(1)
        if key=='random': self.random_entry()
        elif key=='continue': self.open_entry(self.state['last'] or self.m['universe'])
        elif key.startswith('directory-'):
            kinds=sorted({e['kind'] for e in self.entries.values()}); index=int(key.split('-')[1]);
            if index<len(kinds): self.navigate('directory',kinds[index])
        else: self.navigate(key)
    def article_visibility(self,visible):
        self.gallery.setVisible(visible); self.gallery_info.setVisible(visible); self.more.setVisible(visible)
    def render_route(self,route):
        self.route=route; kind,arg=route; self.current=arg if kind=='entry' else None; self.crumb.setText(self.m['title']+' / '+(self.entries[arg]['kind']+' / '+self.entries[arg]['title'] if kind=='entry' else arg if kind=='directory' else kind.title()))
        if kind=='entry':
            if arg not in self.state['visited']: self.state['visited'].append(arg)
            self.state['recent']=[arg]+[x for x in self.state['recent'] if x!=arg][:199]; self.state['last']=arg; self.persist(); self.pages.setCurrentIndex(0); self.article_visibility(True); super().open_entry(arg); self.browser.verticalScrollBar().setValue(0); self.populate()
        elif kind=='home': self.pages.setCurrentIndex(0); self.article_visibility(False); self.show_home()
        else: self.show_directory(kind,arg)
        self.refresh_progress()
    def show_home(self):
        esc=html.escape; p=self.presentation; kinds=sorted({e['kind'] for e in self.entries.values()}); root=self.m['universe']; chunks=[f'<h1>{esc(self.m["title"])}</h1><p>By {esc(self.m["author"])} · Edition {esc(self.m["edition"])}'+(' · '+esc(p['genre']) if p['genre'] else '')+'</p>']
        if p['cover']: chunks.append(f'<img src="solarimage:{p["cover"]}" width="320" />')
        if p['synopsis']: chunks.append('<p>'+esc(p['synopsis']).replace('\n','<br>')+'</p>')
        if p['website']: chunks.append('<p>Author website: '+esc(p['website'])+'</p>')
        chunks.append(f'<p><a href="solarentry:{root}">Read universe introduction</a> · <a href="solarpage:continue">Continue exploring</a> · <a href="solarpage:random">Random entry</a></p>')
        if p['guide']: chunks.append(f'<h2>Recommended reading</h2><p><a href="solarpage:guide">Follow the author’s reading path</a> — {sum(x in self.state["visited"] for x in p["guide"])}/{len(p["guide"])} explored</p>')
        chunks.append('<h2>Explore the universe</h2><ul>')
        for i,k in enumerate(kinds): chunks.append(f'<li><a href="solarpage:directory-{i}">{esc(k)}</a> — {sum(e["kind"]==k for e in self.entries.values())} entries</li>')
        chunks.append('</ul><p><a href="solarpage:gallery">Illustration gallery</a> · <a href="solarpage:unread">Unread entries</a> · <a href="solarpage:bookmarks">Bookmarks</a></p>'); self.browser.setHtml(''.join(chunks)); self.browser.verticalScrollBar().setValue(0)
    def show_directory(self,kind,arg):
        self.pages.setCurrentIndex(1); self.directory.clear(); self.dir_offset=0; self.directory_items=[]; seen=set(self.state['visited']); ids=sorted(self.entries,key=lambda x:self.entries[x]['title'].casefold())
        if kind=='gallery': self.directory_items=[('image',h) for h in self.m['assets']]
        else:
            if kind=='directory': ids=[x for x in ids if self.entries[x]['kind']==arg]
            elif kind=='bookmarks': ids=self.state['bookmarks'][:]
            elif kind=='recent': ids=self.state['recent'][:]
            elif kind=='unread': ids=[x for x in ids if x not in seen]
            elif kind=='guide': ids=self.presentation['guide'][:]
            self.directory_items=[('entry',uid) for uid in ids]
        self.dir_title.setText((arg if kind=='directory' else 'Recommended reading' if kind=='guide' else kind.title())+f' · {len(self.directory_items)} items'); self.fill_directory()
    def fill_directory(self):
        stop=min(self.dir_offset+60,len(self.directory_items)); seen=set(self.state['visited']); bookmarks=set(self.state['bookmarks'])
        for kind,uid in self.directory_items[self.dir_offset:stop]:
            if kind=='image': title='Illustration '+uid[:8]; cover=uid
            else:
                e=self.entries[uid]; title=('★ ' if uid in bookmarks else '')+e['title']+('\nExplored' if uid in seen else '\nUnread'); cover=e['cover'] or (e['images'][0] if e['images'] else None)
            item=QListWidgetItem(title); item.setData(Qt.ItemDataRole.UserRole,(kind,uid)); item.setToolTip('<p>'+html.escape(self.entries[uid]['summary'][:1000] if kind=='entry' else title)+'</p>'); item.setIcon(package_thumb(self.path,self.m,cover,150,175) if cover else self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)); self.directory.addItem(item)
        self.dir_offset=stop; self.dir_more.setText(f'Load more · {stop}/{len(self.directory_items)}'); self.dir_more.setEnabled(stop<len(self.directory_items))
    def directory_open(self,item):
        kind,uid=item.data(Qt.ItemDataRole.UserRole)
        if kind=='entry': self.open_entry(uid)
        else:
            proxy=QListWidgetItem(); proxy.setData(Qt.ItemDataRole.UserRole,uid); self.open_image(proxy)
    def toggle_bookmark(self):
        if self.current not in self.entries: return
        if self.current in self.state['bookmarks']: self.state['bookmarks'].remove(self.current)
        else: self.state['bookmarks'].append(self.current)
        self.persist(); self.populate(); self.refresh_progress()
    def random_entry(self):
        pool=[uid for uid in self.entries if uid!=self.current and uid!=self.m['universe']] or list(self.entries); self.open_entry(random.choice(pool))


# v0.10: public presentation, reader-only spoiler filtering and edition state.






class ExplorerReaderV10(ExplorerReader):
    """Native landing page, themed articles, and reversible local spoiler filtering."""
    def __init__(self,parent,path,manifest,preview=False):
        self.full_manifest=manifest; self.preview_mode=preview; self.revealed=False; self.ready=False
        self.full_state={'visited':[],'bookmarks':[],'recent':[],'last':None,'updated':0} if preview else load_reader_state(path,[e['id'] for e in manifest['entries']])
        super().__init__(parent,path,visible_world(manifest))
        self.state=self.visible_state(); self.ready=True; self.resize(1320,860)
        self.setWindowTitle(manifest['title']+(' — Reader preview' if preview else ' — SolarArchive Explorer'))
        root=self.layout(); top=root.itemAt(0).layout(); self.progress_bar=QProgressBar(); self.progress_bar.setTextVisible(False); self.progress_bar.setFixedWidth(110); self.progress_bar.setFixedHeight(6); top.insertWidget(2,self.progress_bar)
        toolbar=root.itemAt(1).layout(); self.spoiler_button=QPushButton('Reveal spoilers'); self.spoiler_button.clicked.connect(self.toggle_spoilers); toolbar.insertWidget(max(0,toolbar.count()-1),self.spoiler_button)
        self.spoiler_button.setVisible(bool(presentation_for(manifest)['spoilers']))
        self.font_size=QComboBox(); self.font_size.addItems(['Small text','Standard text','Large text','Extra large']); self.font_size.setCurrentIndex(1); self.font_size.currentIndexChanged.connect(self.apply_typography); toolbar.insertWidget(max(0,toolbar.count()-1),self.font_size)
        self.timeline_button=next((toolbar.itemAt(i).widget() for i in range(toolbar.count()) if isinstance(toolbar.itemAt(i).widget(),QPushButton) and toolbar.itemAt(i).widget().text()=='Timelines'),None)
        self.home_scroll=QScrollArea(); self.home_scroll.setWidgetResizable(True); self.home_scroll.setFrameShape(QFrame.Shape.NoFrame); self.pages.addWidget(self.home_scroll)
        self.directory.setIconSize(QSize(180,200)); self.directory.setGridSize(QSize(220,260)); self.directory.setSpacing(8)
        self.browser.setFrameShape(QFrame.Shape.NoFrame); self.browser.setContentsMargins(12,4,12,4)
        self.gallery.setMaximumHeight(200); self.gallery.setIconSize(QSize(150,120)); self.gallery.setGridSize(QSize(170,145))
        self.tree.setIndentation(16); self.tree.setAnimated(True)
        self.theme_data=READER_THEMES[self.presentation['theme']]; self.apply_theme(); self.apply_typography(); self.populate(); self.render_route(('home',None))
    def visible_state(self):
        ids=set(self.entries); raw=self.full_state
        return dict(raw,**{k:[x for x in raw.get(k,[]) if x in ids] for k in ('visited','bookmarks','recent')},last=raw.get('last') if raw.get('last') in ids else None)
    def persist(self):
        if not self.ready: return
        visible=set(self.entries); state=self.state; full=self.full_state
        for k in ('visited','bookmarks','recent'):
            full[k]=list(dict.fromkeys(state[k]+[x for x in full[k] if x not in visible]))
        full['recent']=full['recent'][:200]
        if state['last'] is not None: full['last']=state['last']
        full['updated']=time.time(); state['updated']=full['updated']
        if self.preview_mode: return
        try: save_reader_state(self.path,full)
        except OSError as exc: self.progress.setToolTip('<p>'+html.escape('Reader progress could not be saved: '+str(exc))+'</p>')
    def apply_theme(self):
        _,bg,panel,fg,muted,accent,border=self.theme_data
        self.setStyleSheet(f'''QDialog, QWidget {{background-color:{bg};color:{fg};font-size:13px;}}
            QLabel {{background:transparent;}} QLabel#brand {{color:{accent};font-size:23px;font-weight:600;}}
            QPushButton,QComboBox {{background:{panel};color:{fg};border:1px solid {border};border-radius:7px;padding:7px 11px;}}
            QPushButton:hover,QComboBox:hover {{border-color:{accent};}} QPushButton:disabled {{color:{muted};}}
            QPushButton#readerPrimary {{background:{accent};color:{bg};font-weight:bold;border:0;padding:11px 16px;}}
            QTreeWidget,QListWidget,QLineEdit {{background:{panel};color:{fg};border:1px solid {border};border-radius:7px;padding:5px;}}
            QTreeWidget::item,QListWidget::item {{padding:5px;}} QTreeWidget::item:selected,QListWidget::item:selected {{background:{border};color:{fg};}}
            QTextBrowser {{background:{bg};color:{fg};border:0;padding:14px;selection-background-color:{border};}}
            QFrame#readerCard {{background:{panel};border:1px solid {border};border-radius:12px;}}
            QLabel#heroTitle {{font-size:38px;font-weight:600;color:{accent};}} QLabel#readerSection {{font-size:22px;font-weight:600;color:{accent};}} QLabel#readerMuted {{color:{muted};}}
            QProgressBar {{background:{border};border:0;border-radius:3px;}} QProgressBar::chunk {{background:{accent};border-radius:3px;}}''')
        self.doc.setDefaultStyleSheet(f'body {{color:{fg};}} h1 {{color:{accent};font-size:28pt; margin-top:18px;margin-bottom:14px;}} h2 {{color:{accent};font-size:19pt;margin-top:26px;margin-bottom:8px;}} h3 {{color:{accent};font-size:15pt;}} a {{color:{accent};text-decoration:underline;}} p,li {{line-height:150%;margin-bottom:12px;}} blockquote {{color:{muted};}}')
        self.doc.setDocumentMargin(22)
    def apply_typography(self,*_):
        if not self.ready: return
        size=[11,14,17,20][self.font_size.currentIndex()]; font=QFont('Georgia'); font.setPointSize(size); self.doc.setDefaultFont(font)
        if self.current in self.entries: self.render_article(self.current)
    def render_article(self,uid):
        self.current=uid; e=self.entries[uid]; esc=html.escape; _,bg,panel,fg,muted,accent,border=self.theme_data
        def text(value): return esc(value).replace('\n','<br>')
        chunks=[f'<p style="color:{muted};font-size:11pt;">{esc(e["kind"].upper())} · {esc(e["status"])}</p><h1>{esc(e["title"])}</h1>']
        if e['cover']:
            chunks.append(f'<p align="center"><img src="solarimage:{e["cover"]}" width="320" /></p>')
        if e['summary']: chunks.append(f'<p style="color:{fg};"><b>{text(e["summary"])}</b></p>')
        if e['appearance']: chunks.append('<h2>Appearance &amp; key details</h2><p>'+text(e['appearance'])+'</p>')
        if e['body_html']: chunks.append('<hr>'+e['body_html'])
        if e['fields']:
            chunks.append(f'<h2>At a glance</h2><table width="100%" cellspacing="0" cellpadding="10" border="0" bgcolor="{panel}">')
            for f in e['fields']: chunks.append(f'<tr><td width="30%" style="color:{accent};"><b>{esc(f["name"])}</b></td><td>{text(f["value"])}</td></tr>')
            chunks.append('</table>')
        if e['external']: chunks.append('<h2>Further reading</h2><p>'+text(e['external'])+'</p>')
        related=[]
        for r in self.m['relationships']:
            if uid in (r['source'],r['target']):
                other=r['target'] if r['source']==uid else r['source']; related.append((other,r['label'] or 'Related'))
        for other in self.entries.values():
            if other['id']!=uid and uid in wiki_targets(other['body_html']): related.append((other['id'],'Referenced by'))
        if related:
            chunks.append('<h2>Continue discovering</h2>')
            for other,label in dict.fromkeys(related): chunks.append(f'<p><a href="solarentry:{other}"><b>{esc(self.entries[other]["title"])}</b></a> — {esc(label)}</p>')
        self.browser.setHtml(''.join(chunks)); self.gallery.clear(); self.gallery_pos=0; self.more_images()
        has=bool(e['images']); self.gallery.setVisible(has); self.gallery_info.setVisible(has); self.more.setVisible(has and self.more.isEnabled())
    def refresh_progress(self):
        super().refresh_progress()
        if not self.ready: return
        n=len(self.state['visited']); total=len(self.entries); self.progress_bar.setRange(0,max(1,total)); self.progress_bar.setValue(n)
        hidden=len(self.full_manifest['entries'])-total
        if hidden: self.progress.setToolTip(f'{hidden} spoiler entries hidden; progress counts visible entries.')
        if self.timeline_button is not None: self.timeline_button.setEnabled(bool(self.m['timelines']))
    def populate(self,*_):
        # Counts and expansion state in the navigation tree.
        previous={self.tree.topLevelItem(i).data(0,Qt.ItemDataRole.UserRole)[1]:self.tree.topLevelItem(i).isExpanded() for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).data(0,Qt.ItemDataRole.UserRole)}
        super().populate()
        for i in range(self.tree.topLevelItemCount()):
            group=self.tree.topLevelItem(i); name=group.data(0,Qt.ItemDataRole.UserRole)[1]; group.setText(0,f'{name} ({group.childCount()})'); group.setExpanded(True if self.search.text().strip() else previous.get(name,True))
            for n in range(group.childCount()):
                item=group.child(n)
                if item.data(0,Qt.ItemDataRole.UserRole)==('entry',self.current): self.tree.setCurrentItem(item)
    def render_route(self,route):
        if not self.ready or route[0]!='entry': return super().render_route(route)
        uid=route[1]
        if uid not in self.entries: return
        self.route=route; self.current=uid; e=self.entries[uid]; self.crumb.setText(self.m['title']+' / '+e['kind']+' / '+e['title'])
        if uid not in self.state['visited']: self.state['visited'].append(uid)
        self.state['recent']=[uid]+[x for x in self.state['recent'] if x!=uid][:199]; self.state['last']=uid; self.persist(); self.pages.setCurrentIndex(0); self.render_article(uid); self.browser.verticalScrollBar().setValue(0); self.populate(); self.refresh_progress()
    def show_home(self):
        if not self.ready: return super().show_home()
        self.pages.setCurrentWidget(self.home_scroll); previous=self.home_scroll.takeWidget()
        if previous is not None: previous.deleteLater()
        canvas=QWidget(); layout=QVBoxLayout(canvas); layout.setContentsMargins(28,22,28,28); layout.setSpacing(16); self.home_scroll.setWidget(canvas)
        p=self.presentation; root=self.m['universe']; _,bg,panel,fg,muted,accent,border=self.theme_data
        def label(text,name='',wrap=True):
            a=QLabel(); a.setTextFormat(Qt.TextFormat.PlainText); a.setText(text); a.setWordWrap(wrap); a.setObjectName(name); return a
        def button(text,fn,primary=False):
            b=QPushButton(text); b.clicked.connect(fn)
            if primary: b.setObjectName('readerPrimary')
            return b
        if self.preview_mode: layout.addWidget(label('PREVIEW ONLY • Nothing is published or saved to reader history.','readerMuted'))
        hero=QFrame(); hero.setObjectName('readerCard'); hl=QHBoxLayout(hero); hl.setContentsMargins(24,24,24,24); hl.setSpacing(22)
        if p['cover']:
            try:
                im=QImage.fromData(self.image_bytes(p['cover']),'PNG'); art=QLabel(); art.setAlignment(Qt.AlignmentFlag.AlignCenter); art.setPixmap(QPixmap.fromImage(im.scaled(350,310,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))); hl.addWidget(art)
            except Exception: pass
        info=QVBoxLayout(); hl.addLayout(info,1); info.addWidget(label('A SOLARARCHIVE COMPENDIUM','readerMuted')); info.addWidget(label(self.m['title'],'heroTitle')); info.addWidget(label(f"By {self.m['author']}  •  Edition {self.m['edition']}"+('  •  '+p['genre'] if p['genre'] else ''),'readerMuted'))
        if p['synopsis']: synopsis=label(p['synopsis']); synopsis.setStyleSheet('font-size:16px;'); info.addWidget(synopsis)
        if p['website']: info.addWidget(label(p['website'],'readerMuted'))
        info.addStretch(); actions=QHBoxLayout(); info.addLayout(actions); actions.addWidget(button('Continue exploring' if self.state['last'] else 'Begin exploring',lambda:self.open_entry(self.state['last'] or root),True)); actions.addWidget(button('Introduction',lambda:self.open_entry(root))); actions.addWidget(button('Surprise me',self.random_entry)); layout.addWidget(hero)
        if p['guide']:
            guide=QFrame(); guide.setObjectName('readerCard'); gl=QVBoxLayout(guide); gl.setContentsMargins(18,15,18,15); gl.addWidget(label('Recommended reading','readerSection')); count=sum(uid in self.state['visited'] for uid in p['guide']); gl.addWidget(label(f'{count} of {len(p["guide"])} available entries explored','readerMuted')); gl.addWidget(button('Follow the reading path',lambda:self.navigate('guide'))); layout.addWidget(guide)
        layout.addWidget(label('Explore the universe','readerSection')); grid=QGridLayout(); grid.setSpacing(14); layout.addLayout(grid); kinds=sorted({e['kind'] for e in self.entries.values()}); cols=2
        for i,kind in enumerate(kinds):
            group=[e for e in self.entries.values() if e['kind']==kind]; card=QFrame(); card.setObjectName('readerCard'); cl=QHBoxLayout(card); cl.setContentsMargins(15,15,15,15); h=next((e['cover'] or e['images'][0] for e in group if e['cover'] or e['images']),None)
            if h:
                art=QLabel(); art.setPixmap(package_thumb(self.path,self.m,h,100,115).pixmap(QSize(100,115))); art.setAlignment(Qt.AlignmentFlag.AlignCenter); cl.addWidget(art)
            text=QVBoxLayout(); cl.addLayout(text,1); text.addWidget(label(kind,'readerSection')); text.addWidget(label(f'{len(group)} entries · {sum(e["id"] in self.state["visited"] for e in group)} explored','readerMuted')); text.addWidget(button('Browse '+kind.lower(),lambda _,k=kind:self.navigate('directory',k))); grid.addWidget(card,i//cols,i%cols)
        more=QHBoxLayout(); layout.addLayout(more)
        for t,k in [('Illustration gallery','gallery'),('Unread entries','unread'),('Bookmarks','bookmarks')]: more.addWidget(button(t,lambda _,k=k:self.navigate(k)))
        hidden=len(self.full_manifest['entries'])-len(self.entries)
        if hidden: layout.addWidget(label(f'{hidden} spoiler-marked entries are hidden. Use Reveal spoilers when you are ready.','readerMuted'))
        layout.addStretch(); self.home_scroll.verticalScrollBar().setValue(0)
    def toggle_spoilers(self):
        if not self.revealed and QMessageBox.question(self,'Reveal spoilers?','Show all author-marked spoiler entries and their associated artwork and connections for this session? This can reveal major plot developments.')!=QMessageBox.StandardButton.Yes: return
        self.persist(); self.revealed=not self.revealed; self.m=visible_world(self.full_manifest,self.revealed); self.entries={e['id']:e for e in self.m['entries']}; self.presentation=presentation_for(self.m); self.doc.manifest=self.m; self.doc.clear(); self.state=self.visible_state(); self.spoiler_button.setText('Hide spoilers' if self.revealed else 'Reveal spoilers'); self.route_history=[]; self.route_index=-1; self.route=None; self.current=None; self.search.clear(); self.populate(); self.navigate('home')


class ExplorerLibrary(WorldLibrary):
    def __init__(self,parent):
        QWidget.__init__(self,parent); self.library=DATA/'compendiums'; self.library.mkdir(exist_ok=True); self.records=[]; self.icon_cache={}; l=QVBoxLayout(self); row=QHBoxLayout(); l.addLayout(row); heading=QLabel('YOUR UNIVERSE LIBRARY'); heading.setObjectName('brand'); row.addWidget(heading); row.addStretch()
        for text,fn in [('Import .solarworld…',self.import_file),('Open exports folder',self.open_exports),('Explore selected',self.open_selected),('Remove local copy…',self.remove_selected),('Transfer progress…',self.transfer_progress),('Refresh',self.refresh)]:
            b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        tools=QHBoxLayout(); l.addLayout(tools); self.search=QLineEdit(); self.search.setPlaceholderText('Search title, author, genre…'); tools.addWidget(self.search,1); self.sort=QComboBox(); self.sort.addItems(['Title','Author','Recently explored','Recently imported']); tools.addWidget(self.sort); self.search.textChanged.connect(self.display); self.sort.currentIndexChanged.connect(self.display)
        self.list=QListWidget(); self.list.setViewMode(QListWidget.ViewMode.IconMode); self.list.setResizeMode(QListWidget.ResizeMode.Adjust); self.list.setMovement(QListWidget.Movement.Static); self.list.setIconSize(QSize(170,210)); self.list.setGridSize(QSize(220,280)); self.list.setWordWrap(True); self.list.itemDoubleClicked.connect(lambda _:self.open_selected()); l.addWidget(self.list,1); self.info=QLabel(); l.addWidget(self.info); self.refresh()
    def import_file(self):
        path,_=QFileDialog.getOpenFileName(self,'Import a universe',str(EXPORTS if EXPORTS.is_dir() else BASE),'SolarArchive worlds (*.solarworld)')
        if not path: return
        self.import_path(path)
    def import_path(self,path,open_after=False):
        worker=WorldReadWorker(path,self.library)
        dialog=WorldExportProgress(self,(),worker=worker,operation='import',destination=self.library)
        result=dialog.begin()
        if not result or result[0]!='success':
            if result and result[0]=='error': QMessageBox.warning(self,'Import rejected',result[1])
            return
        dest,m,new=worker.payload; self.refresh()
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole)==str(dest): self.list.setCurrentRow(i); break
        if open_after:
            self.search.clear()
            for i in range(self.list.count()):
                if self.list.item(i).data(Qt.ItemDataRole.UserRole)==str(dest):
                    self.list.setCurrentRow(i); self.open_selected(); break
        else:
            message=QMessageBox(self); message.setWindowTitle('Universe library'); message.setTextFormat(Qt.TextFormat.PlainText); message.setText(m['title']+(' imported successfully.' if new else ' is already in your library.')); message.exec()

    def refresh(self):
        self.records=[]; self.icon_cache={}
        for path in sorted(self.library.glob('*.solarworld')):
            try:
                m=read_world_package(path,verify_images=False); state=load_reader_state(path,[e['id'] for e in m['entries']]); self.records.append((path,m,state,path.stat().st_mtime))
            except Exception: self.records.append((path,None,{},0))
        self.display()
    def display(self,*_):
        current=self.selected(); self.list.clear(); query=self.search.text().casefold().strip(); mode=self.sort.currentIndex()
        def key(r):
            path,m,state,mtime=r; m=m or {}; return (m.get('title',path.name).casefold(),) if mode==0 else (m.get('author','').casefold(),m.get('title','').casefold()) if mode==1 else (-state.get('updated',0),) if mode==2 else (-mtime,)
        for path,m,state,mtime in sorted(self.records,key=key):
            p=presentation_for(m) if m else {}; text=f"{m['title']}\n{m['author']} · Edition {m['edition']}\n{len(state['visited'])}/{len(m['entries'])} explored" if m else 'Unreadable package\n'+path.name
            if query and query not in (text+' '+p.get('genre','')).casefold(): continue
            item=QListWidgetItem(text); item.setData(Qt.ItemDataRole.UserRole,str(path)); item.setToolTip('<p>'+html.escape(p.get('synopsis','')[:1000])+'</p>'); cover=p.get('cover')
            if cover and path not in self.icon_cache: self.icon_cache[path]=package_thumb(path,m,cover,170,210)
            item.setIcon(self.icon_cache.get(path,self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon))); self.list.addItem(item)
            if current==path: self.list.setCurrentItem(item)
        self.info.setText(f'{self.list.count()} of {len(self.records)} imported compendiums · Read-only · Offline. Double-click a cover to explore.')
    def transfer_progress(self,*_):
        target=self.selected()
        if target is None: return
        current=next((m for p,m,_,_ in self.records if p==target),None)
        if not current: return
        choices=[(p,m) for p,m,_,_ in self.records if p!=target and m and same_world(m,current)]
        if not choices: QMessageBox.information(self,'No matching editions','Import another edition with the same universe ID and author first.'); return
        labels=[f"Edition {m['edition']} — {p.stem[:10]}" for p,m in choices]
        label,ok=QInputDialog.getItem(self,'Transfer reader progress','Copy bookmarks and explored entries FROM:',labels,0,False)
        if not ok: return
        source,old=choices[labels.index(label)]
        if QMessageBox.question(self,'Transfer progress',f"Merge matching entry IDs from edition {old['edition']} into edition {current['edition']}? Both packages remain unchanged. Matching author names and IDs do not authenticate a publisher.")!=QMessageBox.StandardButton.Yes: return
        try:
            state=merge_edition_state(current,load_reader_state(target,[e['id'] for e in current['entries']]),load_reader_state(source,[e['id'] for e in old['entries']]))
            save_reader_state(target,state); self.refresh(); QMessageBox.information(self,'Progress transferred',f"{len(state['visited'])} explored entries · {len(state['bookmarks'])} bookmarks in target edition.")
        except Exception as exc: QMessageBox.warning(self,'Transfer failed',str(exc))
    def open_selected(self):
        p=self.selected()
        if p is None: return
        worker=WorldReadWorker(p); dialog=WorldExportProgress(self,(),worker=worker,operation='open',destination=p)
        result=dialog.begin()
        if not result or result[0]!='success':
            if result and result[0]=='error': QMessageBox.warning(self,'Cannot open package',result[1])
            return
        ExplorerReaderV10(self,p,worker.payload).exec(); self.refresh()


class LorePanelV8(LorePanelV7):
    def __init__(self,window):
        super().__init__(window); btn=QPushButton('Publish universe…'); btn.clicked.connect(self.publish_world); self.layout().itemAt(0).layout().addWidget(btn)
    def publish_world(self):
        if self.confirm_leave():
            if self.entry_id is not None: self.load_entry(self.entry_id)
            PublishWorldDialog(self).exec()
            self.refresh()


class Window(QMainWindow):
    folder_event=Signal(str)
    def __init__(self):
        super().__init__()
        self.backup_error=None
        try: backup_database()
        except (OSError,sqlite3.Error) as exc: self.backup_error=str(exc)
        self.db = connect()
        self.worker = None
        self.observer=None; self.watch_roots=set(); self.pending_roots=set(); self.folder_filter=None; self.closing=False
        self.debounce=QTimer(self); self.debounce.setSingleShot(True); self.debounce.setInterval(1800); self.debounce.timeout.connect(self.flush_watch)
        self.folder_event.connect(self.queue_watch,Qt.ConnectionType.QueuedConnection)
        self.maintenance=QTimer(self); self.maintenance.setInterval(30000); self.maintenance.timeout.connect(self.maintain_watch)
        self.backup_timer=QTimer(self); self.backup_timer.setInterval(3600000); self.backup_timer.timeout.connect(self.daily_backup)
        self.settings = QSettings(str(DATA / "interface.ini"), QSettings.Format.IniFormat)
        self.rows = []
        self.page = 0
        self.total = 0
        self.filters={}; self.match_mode='all'; self.history=[]; self.history_index=-1; self.restoring=False; self.copied_tags=[]; self.current_query=None
        self.setWindowTitle('SolarArchive '+VERSION)
        self.resize(1350, 820)
        self.setMinimumSize(850, 540)
        central = QWidget(); self.setCentralWidget(central)
        layout = QVBoxLayout(central); layout.setContentsMargins(15,12,15,10); layout.setSpacing(10)
        top = QHBoxLayout()
        brand = QLabel('SolarArchive'); brand.setObjectName('brand'); top.addWidget(brand)
        top.addStretch()
        manage=QPushButton('Tags'); manage.clicked.connect(self.manage_tags); top.addWidget(manage)
        self.folder_tools=QPushButton('Folders'); self.folder_tools.clicked.connect(self.folder_tools_menu); top.addWidget(self.folder_tools)
        self.backup_btn=QPushButton('Backup'); self.backup_btn.clicked.connect(self.manual_backup); top.addWidget(self.backup_btn)
        self.add_folder = QPushButton('+ Add folder'); self.add_folder.setObjectName('primary'); self.add_folder.clicked.connect(self.choose_folder); top.addWidget(self.add_folder)
        self.rescan = QPushButton('Rescan folders'); self.rescan.clicked.connect(lambda: self.start_scan()); top.addWidget(self.rescan)
        layout.addLayout(top)
        bar = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText('Search tags: character:example -published   |   file:portrait'); self.search.returnPressed.connect(self.reset_page); bar.addWidget(self.search, 1)
        go = QPushButton('Search'); go.clicked.connect(self.reset_page); bar.addWidget(go)
        clear = QPushButton('Clear'); clear.clicked.connect(self.clear_search); bar.addWidget(clear)
        self.sort = QComboBox(); self.sort.addItems([name for name,_ in SORTS]); self.sort.setCurrentIndex(self.pref_int('sort',0,0,len(SORTS)-1)); bar.addWidget(self.sort)
        layout.addLayout(bar)
        discovery=QHBoxLayout(); layout.addLayout(discovery)
        self.back_search=QPushButton('←'); self.back_search.setToolTip('Previous search'); self.back_search.clicked.connect(lambda: self.history_move(-1)); discovery.addWidget(self.back_search)
        self.forward_search=QPushButton('→'); self.forward_search.setToolTip('Next search'); self.forward_search.clicked.connect(lambda: self.history_move(1)); discovery.addWidget(self.forward_search)
        self.match=QComboBox(); self.match.addItem('Match all','all'); self.match.addItem('Match any','any'); self.match.currentIndexChanged.connect(self.mode_search); discovery.addWidget(self.match)
        self.builder_btn=QPushButton('Build search…'); self.builder_btn.clicked.connect(self.search_builder); discovery.addWidget(self.builder_btn)
        self.filter_btn=QPushButton('Filters…'); self.filter_btn.clicked.connect(self.edit_filters); discovery.addWidget(self.filter_btn)
        self.saved_btn=QPushButton('Saved searches…'); self.saved_btn.clicked.connect(self.saved_menu); discovery.addWidget(self.saved_btn)
        random_btn=QPushButton('Random image'); random_btn.clicked.connect(self.random_image); discovery.addWidget(random_btn); discovery.addStretch()
        self.search_summary=QLabel(); self.search_summary.setWordWrap(True); layout.addWidget(self.search_summary)
        split = QSplitter(Qt.Orientation.Horizontal); self.split=split; layout.addWidget(split,1)
        left = QWidget(); ll=QVBoxLayout(left); ll.setContentsMargins(0,0,6,0)
        ll.addWidget(self.heading('LIBRARY'))
        self.smart=QComboBox()
        for label,key in [('All images','all'),('Recently added · 7 days','recent'),('Untagged','untagged'),('Unidentified characters','unidentified'),('Favorites','favorites'),('Canonical references','canonical'),('Missing originals','missing'),('Hidden images','hidden')]: self.smart.addItem(label,key)
        ll.addWidget(self.smart)
        ll.addWidget(self.heading('INDEXED FOLDERS'))
        self.roots=QTreeWidget(); self.roots.setHeaderHidden(True); self.roots.setMaximumHeight(210); self.roots.setIndentation(12); ll.addWidget(self.roots)
        self.remove_folder=QPushButton('Remove indexed folder…'); self.remove_folder.clicked.connect(self.remove_indexed_folder); self.remove_folder.setEnabled(False); ll.addWidget(self.remove_folder)
        self.roots.itemSelectionChanged.connect(self.folder_selected)
        self.roots.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); self.roots.customContextMenuRequested.connect(self.folder_menu)
        self.favorites = QCheckBox('Favorites only'); self.favorites.toggled.connect(self.reset_page); ll.addWidget(self.favorites)
        self.missing = QCheckBox('Include missing images'); self.missing.toggled.connect(self.reset_page); ll.addWidget(self.missing)
        self.show_hidden=QCheckBox('Show hidden images'); self.show_hidden.toggled.connect(self.reset_page); ll.addWidget(self.show_hidden)
        ll.addWidget(self.heading('ALL TAGS · double-click to search'))
        self.tag_list=QTreeWidget(); self.tag_list.setHeaderHidden(True); self.tag_list.setRootIsDecorated(True); self.tag_list.setIndentation(14); self.tag_list.setUniformRowHeights(True)
        self.tag_list.itemDoubleClicked.connect(self.find_tag); ll.addWidget(self.tag_list,1)
        self.tag_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); self.tag_list.customContextMenuRequested.connect(self.tag_menu)
        self.tag_filter=QLineEdit(); self.tag_filter.setPlaceholderText('Filter tag names…'); ll.insertWidget(ll.indexOf(self.tag_list),self.tag_filter)
        self.tag_filter.textChanged.connect(self.refresh_tags)
        self.hide_unused=QCheckBox('Hide unused tags'); ll.insertWidget(ll.indexOf(self.tag_list),self.hide_unused); self.hide_unused.toggled.connect(self.refresh_tags)
        self.tag_sort=QComboBox(); self.tag_sort.addItems(['Alphabetical','Most used','Recently assigned']); ll.insertWidget(ll.indexOf(self.tag_list),self.tag_sort); self.tag_sort.currentIndexChanged.connect(self.refresh_tags)
        self.context_counts=QCheckBox('Counts within current search'); ll.insertWidget(ll.indexOf(self.tag_list),self.context_counts); self.context_counts.toggled.connect(self.refresh_tags)
        self.tag_tree_seen=set(); self.tag_tree_expanded=set()
        note = QLabel('Original images stay in their folders. Only tags and thumbnails are stored here.'); note.setWordWrap(True); ll.addWidget(note)
        split.addWidget(left)
        center=QWidget(); cl=QVBoxLayout(center); cl.setContentsMargins(4,0,4,0)
        self.gallery = QListWidget(); self.gallery.setViewMode(QListWidget.ViewMode.IconMode); self.gallery.setResizeMode(QListWidget.ResizeMode.Adjust); self.gallery.setMovement(QListWidget.Movement.Static); self.gallery.setIconSize(QSize(170,130)); self.gallery.setGridSize(QSize(190,165)); self.gallery.setSpacing(4); self.gallery.setWordWrap(False); self.gallery.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection); self.gallery.itemSelectionChanged.connect(self.update_details); self.gallery.itemDoubleClicked.connect(lambda _: self.open_viewer())
        tools=QHBoxLayout(); cl.addLayout(tools)
        tools.addWidget(QLabel('View:')); self.view_mode=QComboBox(); self.view_mode.addItems(['Grid','Masonry','Details']); self.view_mode.setCurrentIndex(self.pref_int('view',0,0,2)); tools.addWidget(self.view_mode)
        tools.addStretch(); tools.addWidget(QLabel('Thumbnail size')); self.thumb_slider=QSlider(Qt.Orientation.Horizontal); self.thumb_slider.setRange(90,320); self.thumb_slider.setValue(self.pref_int('thumb',170,90,320)); self.thumb_slider.setFixedWidth(130); tools.addWidget(self.thumb_slider)
        self.thumb_label=QLabel(str(self.thumb_slider.value())+' px'); tools.addWidget(self.thumb_label)
        self.stack=QStackedWidget(); self.stack.addWidget(self.gallery); self.masonry=MasonryGallery(self); self.stack.addWidget(self.masonry); cl.addWidget(self.stack,1)
        self.gallery.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); self.gallery.customContextMenuRequested.connect(self.gallery_menu)
        self.delete_shortcut=QShortcut(QKeySequence('Delete'),self.gallery); self.delete_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut); self.delete_shortcut.activated.connect(self.recycle_selected)
        self.viewer_shortcut=QShortcut(QKeySequence('Return'),self.gallery); self.viewer_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut); self.viewer_shortcut.activated.connect(self.open_viewer)
        pager=QHBoxLayout(); self.prev=QPushButton('Previous'); self.prev.clicked.connect(lambda: self.change_page(-1)); pager.addWidget(self.prev); self.count=QLabel(); self.count.setAlignment(Qt.AlignmentFlag.AlignCenter); pager.addWidget(self.count,1); self.next=QPushButton('Next'); self.next.clicked.connect(lambda: self.change_page(1)); pager.addWidget(self.next); cl.addLayout(pager); split.addWidget(center)
        right=QWidget(); rl=QVBoxLayout(right); rl.setContentsMargins(6,0,0,0); rl.setSpacing(6)
        rl.addWidget(self.heading('IMAGE TAGGING & DETAILS'))
        self.selection_summary=QLabel('Select an image'); self.selection_summary.setWordWrap(False); self.selection_summary.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed); rl.addWidget(self.selection_summary)
        self.detail_tabs=QTabWidget(); rl.addWidget(self.detail_tabs,1)
        # Tag assignment is the primary task: give it the entire available page.
        categories=QWidget(); cats=QVBoxLayout(categories); cats.setContentsMargins(3,6,3,3); cats.setSpacing(6)
        self.category_scroll=QScrollArea(); self.category_scroll.setWidgetResizable(True); cats.addWidget(self.category_scroll,1)
        self.category_panel=QWidget(); self.category_layout=QVBoxLayout(self.category_panel); self.category_layout.setContentsMargins(4,4,4,4); self.category_scroll.setWidget(self.category_panel)
        self.detail_tabs.addTab(categories,'Categories')
        # Keep existing preview and file actions available without squeezing tags.
        detail_scroll=QScrollArea(); detail_scroll.setWidgetResizable(True)
        details=QWidget(); dl=QVBoxLayout(details); dl.setContentsMargins(6,6,6,6)
        self.preview=QLabel('Select an image'); self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter); self.preview.setMinimumHeight(190); self.preview.setMaximumHeight(230); self.preview.setStyleSheet('background:#222326;border-radius:5px;'); dl.addWidget(self.preview)
        self.info=QLabel(); self.info.setWordWrap(True); self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); dl.addWidget(self.info)
        self.view_btn=QPushButton('View image'); self.view_btn.clicked.connect(self.open_viewer); dl.addWidget(self.view_btn)
        self.open_btn=QPushButton('Open original'); self.open_btn.clicked.connect(self.open_original); dl.addWidget(self.open_btn)
        self.copy_btn=QPushButton('Copy image'); self.copy_btn.clicked.connect(self.copy_image); dl.addWidget(self.copy_btn)
        self.remove_image_btn=QPushButton('Remove images…'); self.remove_image_btn.clicked.connect(self.remove_image_menu); dl.addWidget(self.remove_image_btn)
        self.suggest_btn=QPushButton('Filename suggestions…'); self.suggest_btn.clicked.connect(self.show_suggestions); dl.addWidget(self.suggest_btn)
        dl.addStretch(); detail_scroll.setWidget(details); self.detail_tabs.addTab(detail_scroll,'Details')
        advanced=QWidget(); al=QVBoxLayout(advanced); al.setContentsMargins(3,6,3,3)
        self.current_tags=QListWidget(); self.current_tags.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection); al.addWidget(self.current_tags,1)
        self.tag_entry=QLineEdit(); self.tag_entry.setPlaceholderText('character:example, forest'); self.tag_entry.returnPressed.connect(self.add_tags); al.addWidget(self.tag_entry)
        buttons=QHBoxLayout(); self.tag_add=QPushButton('Add tags'); self.tag_add.clicked.connect(self.add_tags); buttons.addWidget(self.tag_add); self.tag_remove=QPushButton('Remove selected'); self.tag_remove.clicked.connect(self.remove_tags); buttons.addWidget(self.tag_remove); al.addLayout(buttons)
        self.detail_tabs.addTab(advanced,'Advanced tags')
        # Common status actions stay visible on all three pages.
        quick=QHBoxLayout(); self.favorite_btn=QPushButton('Favorite'); self.favorite_btn.setToolTip('Toggle favorite for selected images'); self.favorite_btn.clicked.connect(lambda: self.toggle_tag('favorite')); quick.addWidget(self.favorite_btn)
        self.canon_btn=QPushButton('Canonical'); self.canon_btn.setToolTip('Toggle canonical reference for selected images'); self.canon_btn.clicked.connect(lambda: self.toggle_tag('canonical_reference')); quick.addWidget(self.canon_btn); rl.addLayout(quick)
        split.addWidget(right); split.setSizes([220,780,350]); split.setStretchFactor(1,1)
        self.setStatusBar(QStatusBar()); self.statusBar().showMessage('Add a folder to index your existing artwork.')
        self.progress=QProgressBar(); self.progress.setRange(0,0); self.progress.setFixedWidth(110); self.progress.hide(); self.statusBar().addPermanentWidget(self.progress)
        self.cancel_scan=QPushButton('Cancel scan'); self.cancel_scan.clicked.connect(self.cancel_indexing); self.cancel_scan.hide(); self.statusBar().addPermanentWidget(self.cancel_scan)
        geometry=self.settings.value('geometry'); splitter=self.settings.value('splitter')
        if isinstance(geometry,QByteArray): self.restoreGeometry(geometry)
        if isinstance(splitter,QByteArray): split.restoreState(splitter)
        self.view_mode.currentIndexChanged.connect(self.apply_view)
        self.thumb_slider.valueChanged.connect(self.resize_thumbnails)
        self.sort.currentIndexChanged.connect(self.reset_page)
        self.smart.currentIndexChanged.connect(self.reset_page)
        self.apply_view(); self.refresh_roots(); self.refresh_tags()
        try: state=json.loads(self.settings.value('last_search','{}')); self.apply_search_state(state) if state else self.refresh_gallery()
        except (ValueError,TypeError,KeyError): self.refresh_gallery()
        self.record_history()
        self.discovery_shortcuts=[]
        for key,fn in [('Alt+Left',lambda:self.history_move(-1)),('Alt+Right',lambda:self.history_move(1)),('Ctrl+L',self.search.setFocus),('Ctrl+Shift+F',self.edit_filters)]:
            shortcut=QShortcut(QKeySequence(key),self); shortcut.activated.connect(fn); self.discovery_shortcuts.append(shortcut)
        archive=self.takeCentralWidget(); self.tabs=QTabWidget(); self.setCentralWidget(self.tabs); self.tabs.addTab(archive,'Archive')
        self.lore=LorePanelV8(self); self.tabs.addTab(self.lore,'Worldbuilding'); self.world_library=ExplorerLibrary(self); self.tabs.addTab(self.world_library,'Universe Library'); self.tabs.currentChanged.connect(self.tab_changed)
        self.mode=QComboBox(); self.mode.addItem('Creator Mode','creator'); self.mode.addItem('Explorer Mode','explorer'); self.tabs.setCornerWidget(self.mode,Qt.Corner.TopRightCorner)
        self.mode.currentIndexChanged.connect(self.change_mode)
        if self.settings.value('operating_mode','creator')=='explorer': self.mode.setCurrentIndex(1)
        self.install_help_menu()
        self.restart_watch(); self.maintenance.start(); self.backup_timer.start()
        if self.backup_error: QMessageBox.warning(self,'Startup backup failed',self.backup_error)
        QTimer.singleShot(300,self.startup_scan)

    def startup_scan(self):
        if self.closing: return
        if QApplication.activeModalWidget() is not None:
            QTimer.singleShot(500,self.startup_scan); return
        self.start_scan()

    def install_help_menu(self):
        menu=self.menuBar().addMenu('Help')
        for title,fn in [('Getting started',self.getting_started),('Archive diagnostics…',self.show_diagnostics),('Open exports folder',self.world_library.open_exports),('Open data folder',lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA)))),('About SolarArchive',lambda:QMessageBox.information(self,'SolarArchive','SolarArchive '+VERSION+' — Windows release candidate.\nBuild worlds. Share worlds. Explore worlds.\nOffline; no AI or account required.'))]:
            menu.addAction(title,fn)
        if not self.settings.value('onboarding_v011',False,type=bool):
            QTimer.singleShot(0,self.getting_started)

    def getting_started(self):
        dlg=QDialog(self); dlg.setWindowTitle('Getting started with SolarArchive'); dlg.resize(650,420); layout=QVBoxLayout(dlg)
        title=QLabel('Build worlds. Share worlds. Explore worlds.'); title.setObjectName('brand'); layout.addWidget(title)
        for heading,body in [('Creator Mode','Index folders containing your artwork. SolarArchive references your originals without moving them. Categorize images in Archive and write lore in Worldbuilding.'),('Publish','Assign entries to a universe and mark them Public candidate. Select artwork, review the public content, then export a .solarworld package to the exports folder.'),('Explorer Mode','Import a .solarworld package into Universe Library. Browse read-only lore, illustrations, timelines and relationships. Bookmarks and progress are stored locally.'),('Keep your work safe','The archive_data folder contains your metadata; back up your artwork separately. Help > Archive diagnostics can check the database and display local paths.')]:
            h=QLabel(heading); h.setObjectName('heading'); layout.addWidget(h); label=QLabel(body); label.setWordWrap(True); layout.addWidget(label)
        layout.addStretch(); b=QPushButton('Get started'); b.clicked.connect(dlg.accept); layout.addWidget(b); dlg.exec(); self.settings.setValue('onboarding_v011',True); self.settings.sync()

    def show_diagnostics(self):
        dlg=QDialog(self); dlg.setWindowTitle('Archive diagnostics'); dlg.resize(760,560); layout=QVBoxLayout(dlg)
        note=QLabel('Local diagnostic report. It includes installation paths but not lore, prompts or image contents. Review before sharing.'); note.setWordWrap(True); layout.addWidget(note)
        report=QPlainTextEdit(); report.setReadOnly(True); layout.addWidget(report,1)
        def refresh(): report.setPlainText(health_report(BASE,DATA,DB,EXPORTS,Observer is not None))
        row=QHBoxLayout(); layout.addLayout(row)
        for text,fn in [('Run checks',refresh),('Copy report',lambda:QApplication.clipboard().setText(report.toPlainText())),('Open logs',lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA)))),('Close',dlg.accept)]:
            b=QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        refresh(); dlg.exec()

    def change_mode(self,*_):
        explorer=self.mode.currentData()=='explorer'
        if explorer and not self.lore.confirm_leave():
            self.mode.blockSignals(True); self.mode.setCurrentIndex(0); self.mode.blockSignals(False); return
        if explorer:
            if self.lore.entry_id is not None: self.lore.load_entry(self.lore.entry_id)
            self.tabs.setCurrentIndex(2)
            self.tabs.setTabVisible(0,False); self.tabs.setTabVisible(1,False)
        else:
            self.tabs.setTabVisible(0,True); self.tabs.setTabVisible(1,True); self.tabs.setCurrentIndex(0)
        self.settings.setValue('operating_mode','explorer' if explorer else 'creator'); self.settings.sync()

    def tab_changed(self,index):
        if index!=1 and self.lore.dirty:
            if not self.lore.confirm_leave():
                self.tabs.blockSignals(True); self.tabs.setCurrentIndex(1); self.tabs.blockSignals(False); return
            if self.lore.entry_id: self.lore.load_entry(self.lore.entry_id)
        for shortcut in self.discovery_shortcuts: shortcut.setEnabled(index==0)
        if index==1: self.lore.refresh()
        if index==2: self.world_library.refresh()

    def edit_image_notes(self,digest=None):
        if not isinstance(digest,str):
            ids=self.selected(); digest=ids[0] if len(ids)==1 else None
        if not digest: return
        r=self.db.execute('SELECT notes,prompt FROM image_notes WHERE hash=?',(digest,)).fetchone()
        dlg=QDialog(self); dlg.setWindowTitle('Image notes and generation prompt'); dlg.resize(650,480); layout=QVBoxLayout(dlg)
        layout.addWidget(QLabel('Design notes')); notes=QPlainTextEdit(r['notes'] if r else ''); layout.addWidget(notes,1)
        layout.addWidget(QLabel('Generation prompt')); prompt=QPlainTextEdit(r['prompt'] if r else ''); layout.addWidget(prompt,1)
        row=QHBoxLayout(); layout.addLayout(row); row.addStretch(); save=QPushButton('Save'); save.clicked.connect(dlg.accept); row.addWidget(save); cancel=QPushButton('Cancel'); cancel.clicked.connect(dlg.reject); row.addWidget(cancel)
        if dlg.exec()==QDialog.DialogCode.Accepted:
            with self.db: self.db.execute('INSERT INTO image_notes VALUES(?,?,?) ON CONFLICT(hash) DO UPDATE SET notes=excluded.notes,prompt=excluded.prompt',(digest,notes.toPlainText(),prompt.toPlainText()))
            self.statusBar().showMessage('Image notes saved.',4000)

    def link_selection_to_lore(self):
        ids=self.selected()
        if not ids: return
        sync_lore_profiles(self.db)
        entries={f"{r['kind']} / {r['title']} [#{r['id']}]":r['id'] for r in self.db.execute('SELECT id,kind,title FROM lore_entries ORDER BY title COLLATE NOCASE')}
        if not entries: QMessageBox.information(self,'No entries','Create a worldbuilding entry first.'); return
        label,ok=QInputDialog.getItem(self,'Link selected images','Select an entry or collection',list(entries),0,False)
        if ok:
            link_lore_images(self.db,entries[label],ids); self.statusBar().showMessage(f'Linked {len(ids)} images to {label}.',5000)

    def pref_int(self,key,default,low,high):
        try: return max(low,min(high,int(self.settings.value(key,default))))
        except (ValueError,TypeError): return default

    def active_scroll(self):
        return self.masonry.verticalScrollBar() if self.view_mode.currentIndex()==1 else self.gallery.verticalScrollBar()

    def apply_view(self,*_):
        mode=self.view_mode.currentIndex(); self.stack.setCurrentIndex(1 if mode==1 else 0)
        self.gallery.setViewMode(QListWidget.ViewMode.ListMode if mode==2 else QListWidget.ViewMode.IconMode)
        self.gallery.setFlow(QListWidget.Flow.TopToBottom if mode==2 else QListWidget.Flow.LeftToRight)
        self.gallery.setWrapping(mode!=2); self.gallery.setMovement(QListWidget.Movement.Static); self.gallery.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.resize_thumbnails()
        if mode==1: self.masonry.rebuild(self.rows,self.thumb_slider.value())
        self.update_details()

    def resize_thumbnails(self,*_):
        n=self.thumb_slider.value(); self.thumb_label.setText(str(n)+' px'); details=self.view_mode.currentIndex()==2
        if details:
            side=max(42,n//3); self.gallery.setIconSize(QSize(side,side)); self.gallery.setGridSize(QSize()); self.gallery.setSpacing(2)
        else:
            self.gallery.setIconSize(QSize(n,max(70,round(n*.78)))); self.gallery.setGridSize(QSize(n+20,round(n*.78)+35)); self.gallery.setSpacing(4)
        for i,row in enumerate(self.rows):
            item=self.gallery.item(i)
            if item:
                item.setText(self.row_text(row,details)); item.setSizeHint(QSize())
        if self.view_mode.currentIndex()==1:
            self.masonry.size=n; self.masonry.reflow()

    def row_text(self,r,details=False):
        name=Path(r['path']).name if r['path'] else r['hash'][:12]
        if not r['available']: name='[Missing] '+name
        if r['hidden']: name='[Hidden] '+name
        if details: name+=f"    ·    {r['width']} × {r['height']}    ·    Modified {date_label(r['modified'])}    ·    Created {date_label(r['created'])}"
        return name

    def open_viewer(self):
        ids=self.selected()
        if len(ids)!=1: return
        try: where,params=self.discovery_query()
        except ValueError: return
        rows=gallery_rows(self.db,where,params,self.sort.currentIndex())
        index=next((i for i,r in enumerate(rows) if r['hash']==ids[0]),None)
        if index is None: return
        viewer=ImageViewer(self,rows,index); viewer.exec()
        # Follow the viewer back to the same image and page, without changing tags.
        digest=rows[viewer.index]['hash']; self.page=viewer.index//PAGE_SIZE; self.refresh_gallery()
        for i in range(self.gallery.count()):
            item=self.gallery.item(i)
            if item.data(Qt.ItemDataRole.UserRole)==digest:
                self.gallery.setCurrentItem(item); item.setSelected(True)
                if self.view_mode.currentIndex()==1: self.masonry.ensureWidgetVisible(self.masonry.tiles[i])
                else: self.gallery.scrollToItem(item)
                break


    def heading(self, text):
        label=QLabel(text); label.setObjectName('heading'); return label

    def refresh_roots(self):
        role=Qt.ItemDataRole.UserRole; selected=self.folder_filter
        expanded=set()
        def remember(item):
            if item.isExpanded(): expanded.add(item.data(0,role))
            for i in range(item.childCount()): remember(item.child(i))
        for i in range(self.roots.topLevelItemCount()): remember(self.roots.topLevelItem(i))
        self.roots.blockSignals(True); self.roots.clear()
        all_item=QTreeWidgetItem(['All indexed folders']); self.roots.addTopLevelItem(all_item); selected_item=all_item
        roots=[r['path'] for r in self.db.execute('SELECT path FROM roots ORDER BY path')]
        dirs={os.path.dirname(r['path']) for r in self.db.execute('SELECT path FROM paths WHERE present=1')}
        dirs.update(r['path'] for r in self.db.execute('SELECT path FROM folder_preferences'))
        for root in roots:
            item=QTreeWidgetItem([root]); item.setData(0,role,root); item.setData(0,int(role)+1,True); item.setToolTip(0,root); self.roots.addTopLevelItem(item)
            if selected==root: selected_item=item
            nodes={root:item}
            for directory in sorted(dirs):
                if not is_under(directory,root) or directory==root: continue
                parent=root
                for part in Path(os.path.relpath(directory,root)).parts:
                    path=normpath(os.path.join(parent,part))
                    if path not in nodes:
                        child=QTreeWidgetItem([part]); child.setData(0,role,path); child.setData(0,int(role)+1,False); child.setToolTip(0,path); nodes[parent].addChild(child); nodes[path]=child
                    parent=path
                if selected==directory: selected_item=nodes[directory]
            for path,node in nodes.items(): node.setExpanded(path in expanded or (path==root and not expanded))
        self.roots.setCurrentItem(selected_item); self.folder_filter=selected if selected and selected_item is all_item else selected_item.data(0,role); self.roots.blockSignals(False); self.update_folder_actions()

    def folder_selected(self):
        item=self.roots.currentItem(); self.folder_filter=item.data(0,Qt.ItemDataRole.UserRole) if item else None
        self.update_folder_actions(); self.reset_page()

    def selected_folder(self):
        item=self.roots.currentItem(); return item.data(0,Qt.ItemDataRole.UserRole) if item else None

    def selected_is_root(self):
        item=self.roots.currentItem(); return bool(item and item.data(0,int(Qt.ItemDataRole.UserRole)+1))

    def update_folder_actions(self):
        self.remove_folder.setEnabled(self.worker is None and self.selected_is_root())
        self.folder_tools.setEnabled(self.worker is None)

    def folder_tools_menu(self):
        menu=QMenu(self); menu.addAction('Settings for selected folder…',self.folder_settings).setEnabled(bool(self.selected_folder()))
        menu.addAction('Configure another subfolder…',self.choose_rule_folder)
        menu.addAction('Filename suggestion rules…',self.filename_settings)
        menu.addAction('Rescan selected folder',self.rescan_selected).setEnabled(bool(self.selected_folder()))
        menu.addAction('Relocate indexed folder…',self.relocate_selected).setEnabled(self.selected_is_root())
        menu.addAction('Remove indexed folder…',self.remove_indexed_folder).setEnabled(self.selected_is_root()); menu.exec(self.folder_tools.mapToGlobal(self.folder_tools.rect().bottomLeft()))

    def folder_menu(self,pos):
        item=self.roots.itemAt(pos)
        if item is None or self.worker is not None: return
        self.roots.setCurrentItem(item)
        if not self.selected_folder(): return
        menu=QMenu(self); menu.addAction('Folder settings…',self.folder_settings); menu.addAction('Rescan this folder',self.rescan_selected)
        if self.selected_is_root():
            menu.addAction('Relocate indexed folder…',self.relocate_selected); menu.addAction('Remove indexed folder…',self.remove_indexed_folder)
        menu.exec(self.roots.viewport().mapToGlobal(pos))

    def filename_settings(self):
        FilenameRuleDialog(self.db,self).exec(); self.update_details()

    def show_suggestions(self):
        ids=self.selected()
        if len(ids)!=1: return
        path=self.original_path(ids[0]); suggestions=filename_suggestions(self.db,path) if path else []
        assigned={r['tag'] for r in self.db.execute('SELECT tag FROM tags WHERE hash=?',(ids[0],))}
        suggestions=[t for t in suggestions if t not in assigned]
        if not suggestions: QMessageBox.information(self,'Filename suggestions','No new matching tags for this filename.'); return
        dialog=QDialog(self); dialog.setWindowTitle('Review filename suggestions'); lay=QVBoxLayout(dialog); lay.addWidget(QLabel('Select suggestions to apply. Nothing is assigned until you confirm.')); checks=[]
        for tag in suggestions:
            cb=QCheckBox(tag); cb.setChecked(False); lay.addWidget(cb); checks.append((cb,tag))
        button=QPushButton('Apply selected'); button.clicked.connect(dialog.accept); lay.addWidget(button); cancel=QPushButton('Cancel'); cancel.clicked.connect(dialog.reject); lay.addWidget(cancel)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            try: assign_tags(self.db,ids,[t for c,t in checks if c.isChecked()])
            except ValueError as exc: QMessageBox.warning(self,'Tag conflict',str(exc)); return
            self.after_tag_change(ids)

    def folder_settings(self):
        path=self.selected_folder()
        if path and self.worker is None: self.edit_folder_settings(path)

    def choose_rule_folder(self):
        path=QFileDialog.getExistingDirectory(self,'Choose a subfolder of an indexed folder',self.selected_folder() or '')
        if not path: return
        path=normpath(path)
        if not any(is_under(path,r['path']) for r in self.db.execute('SELECT path FROM roots')):
            QMessageBox.warning(self,'Not indexed','Choose a directory inside an indexed folder.'); return
        self.edit_folder_settings(path)

    def edit_folder_settings(self,path):
        is_root=bool(self.db.execute('SELECT 1 FROM roots WHERE path=?',(path,)).fetchone())
        if FolderRuleDialog(self.db,path,is_root,self).exec()==QDialog.DialogCode.Accepted:
            self.refresh_roots(); self.restart_watch(); self.statusBar().showMessage('Folder settings saved. New images will inherit applicable defaults.',6000)

    def remove_indexed_folder(self):
        root=self.selected_folder()
        if not root or not self.selected_is_root() or self.worker is not None: return
        answer=QMessageBox.question(self,'Remove indexed folder?',f'Stop indexing this folder?\n\n{root}\n\nNo originals or image tags will be deleted. Folder-specific rules outside remaining roots will be removed.',QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
        if answer!=QMessageBox.StandardButton.Yes: return
        n=unregister_root(self.db,root); self.folder_filter=None; self.refresh_roots(); self.restart_watch(); self.refresh_tags(); self.reset_page()
        self.statusBar().showMessage(f'Folder removed. {n} path(s) inactive; image metadata kept.',8000)

    def relocate_selected(self):
        old=self.selected_folder()
        if not old or not self.selected_is_root() or self.worker is not None: return
        new=QFileDialog.getExistingDirectory(self,'Locate the moved folder')
        if not new: return
        try: relocate_root(self.db,old,new)
        except (ValueError,sqlite3.Error) as exc: QMessageBox.warning(self,'Cannot relocate',str(exc)); return
        self.folder_filter=normpath(new); self.refresh_roots(); self.restart_watch(); self.start_scan([normpath(new)])

    def choose_folder(self):
        path=QFileDialog.getExistingDirectory(self,'Choose an existing image folder')
        if not path: return
        path=normpath(path)
        if is_under(path,DATA): QMessageBox.warning(self,'Archive data','Choose an original image folder, not the archive cache.'); return
        self.db.execute('INSERT OR IGNORE INTO roots VALUES(?)',(path,)); self.db.commit(); self.refresh_roots(); self.restart_watch(); self.start_scan([path])

    def rescan_selected(self):
        path=self.selected_folder()
        if path: self.start_scan([path])

    def enabled_watch_roots(self):
        return {r['path'] for r in self.db.execute('SELECT r.path FROM roots r LEFT JOIN folder_preferences f ON f.path=r.path WHERE coalesce(f.watch,1)=1')}

    def stop_watch(self):
        if self.observer:
            self.observer.stop(); self.observer.join(timeout=2); self.observer=None
        self.watch_roots=set()

    def restart_watch(self):
        self.stop_watch(); enabled=self.enabled_watch_roots(); self.pending_roots.intersection_update(enabled)
        if Observer is None: self.statusBar().showMessage('Watchdog unavailable; use manual rescans.'); return
        observer=Observer()
        try:
            for root in sorted(enabled):
                if not os.path.isdir(root): continue
                try: observer.schedule(FolderEvents(root,self.folder_event.emit),root,recursive=True); self.watch_roots.add(root)
                except OSError: pass
            if self.watch_roots: observer.start(); self.observer=observer
        except (OSError,RuntimeError) as exc:
            observer.stop(); self.watch_roots.clear(); self.statusBar().showMessage('Folder monitoring unavailable: '+str(exc),10000)

    def maintain_watch(self):
        if self.closing or Observer is None: return
        available={p for p in self.enabled_watch_roots() if os.path.isdir(p)}
        if available!=self.watch_roots or (self.observer and not self.observer.is_alive()):
            changed=available.symmetric_difference(self.watch_roots); self.restart_watch(); self.pending_roots.update(changed & self.enabled_watch_roots()); self.flush_watch()

    def queue_watch(self,root):
        if self.closing or root not in self.enabled_watch_roots(): return
        self.pending_roots.add(root); self.debounce.start()

    def flush_watch(self):
        if self.worker is not None or self.closing or not self.pending_roots: return
        if QApplication.activeModalWidget() is not None: self.debounce.start(); return
        roots=sorted(self.pending_roots & self.enabled_watch_roots()); self.pending_roots.clear()
        if roots: self.start_scan(roots)

    def daily_backup(self):
        if self.worker is not None: return
        try: backup_database()
        except (OSError,sqlite3.Error) as exc: self.statusBar().showMessage('Backup failed: '+str(exc),10000)

    def manual_backup(self):
        try:
            path=backup_database(True); QMessageBox.information(self,'Backup saved',str(path))
        except (OSError,sqlite3.Error) as exc: QMessageBox.warning(self,'Backup failed',str(exc))

    def start_scan(self,roots=None):
        if self.worker is not None or self.closing: return
        if roots is None: roots=[r['path'] for r in self.db.execute('SELECT path FROM roots')]
        if not roots: self.statusBar().showMessage('Add a folder first.'); return
        self.worker=Scanner(roots); self.worker.progress.connect(self.statusBar().showMessage); self.worker.result.connect(self.scan_result); self.worker.failure.connect(self.scan_failure); self.worker.finished.connect(self.scan_finished)
        self.add_folder.setEnabled(False); self.rescan.setEnabled(False); self.update_folder_actions(); self.remove_image_btn.setEnabled(False); self.progress.show(); self.cancel_scan.show(); self.statusBar().showMessage('Scanning folders…'); self.worker.start()

    def cancel_indexing(self):
        if self.worker: self.worker.requestInterruption(); self.pending_roots.clear(); self.statusBar().showMessage('Stopping scan…')

    def refresh_after_scan(self):
        ids=set(self.selected()); scroll=self.active_scroll().value(); self.refresh_roots(); self.refresh_tags(); self.refresh_gallery()
        self.gallery.blockSignals(True)
        for i in range(self.gallery.count()):
            item=self.gallery.item(i); item.setSelected(item.data(Qt.ItemDataRole.UserRole) in ids)
        self.gallery.blockSignals(False); self.update_details(); self.active_scroll().setValue(scroll)

    def scan_result(self,count,errors):
        cancelled=self.worker and self.worker.isInterruptionRequested()
        self.statusBar().showMessage(f'{"Scan stopped" if cancelled else "Scan complete"}: {count:,} files processed · {errors:,} skipped/unavailable.'); self.refresh_after_scan()

    def scan_failure(self,error):
        self.statusBar().showMessage('Scan error: '+error,15000); self.refresh_after_scan()

    def scan_finished(self):
        if self.worker: self.worker.deleteLater()
        self.worker=None; self.add_folder.setEnabled(True); self.rescan.setEnabled(True); self.update_folder_actions(); self.progress.hide(); self.cancel_scan.hide(); self.remove_image_btn.setEnabled(bool(self.selected())); self.debounce.start(); self.daily_backup()

    def discovery_query(self):
        return organization_query(self.search.text(),self.missing.isChecked(),self.favorites.isChecked(),self.show_hidden.isChecked(),self.db,self.folder_filter,self.smart.currentData(),self.match_mode,self.filters)

    def search_state(self):
        return dict(text=self.search.text(),mode=self.match_mode,filters=dict(self.filters),folder=self.folder_filter,smart=self.smart.currentData(),missing=self.missing.isChecked(),favorites=self.favorites.isChecked(),hidden=self.show_hidden.isChecked(),sort=self.sort.currentIndex())

    def apply_search_state(self,state):
        self.restoring=True
        try:
            self.search.setText(state.get('text','')); self.match_mode=state.get('mode','all'); self.match.setCurrentIndex(1 if self.match_mode=='any' else 0)
            self.filters=state.get('filters',{}); self.folder_filter=state.get('folder')
            self.smart.setCurrentIndex(max(0,self.smart.findData(state.get('smart','all')))); self.missing.setChecked(state.get('missing',False)); self.favorites.setChecked(state.get('favorites',False)); self.show_hidden.setChecked(state.get('hidden',False)); self.sort.setCurrentIndex(max(0,min(len(SORTS)-1,state.get('sort',0))))
            self.refresh_roots(); self.page=0; self.refresh_gallery()
        finally: self.restoring=False
        self.record_history()

    def record_history(self):
        if self.restoring: return
        state=self.search_state()
        if self.history_index<0 or self.history[self.history_index]!=state:
            self.history=self.history[:self.history_index+1]+[state]; self.history=self.history[-100:]; self.history_index=len(self.history)-1
        self.back_search.setEnabled(self.history_index>0); self.forward_search.setEnabled(self.history_index<len(self.history)-1)

    def history_move(self,delta):
        index=self.history_index+delta
        if 0<=index<len(self.history):
            self.history_index=index; self.apply_search_state(self.history[index])

    def mode_search(self,*_):
        self.match_mode=self.match.currentData(); self.reset_page()

    def update_search_summary(self):
        f=self.filters; pieces=[]
        if f.get('orientation'): pieces.append(f['orientation'].title())
        for dim in ('width','height'):
            if f.get(dim): pieces.append(f'Min {dim}: {f[dim]} px')
        if f.get('format'): pieces.append(f['format'].upper())
        if f.get('category'): pieces.append('Missing '+f['category'])
        if self.folder_filter: pieces.append(self.folder_filter+(' (not in folder tree; Clear resets)' if not self.selected_folder() else ''))
        self.search_summary.setText(' · '.join(pieces)); self.search_summary.setVisible(bool(pieces))
        self.filter_btn.setText('Filters… ('+str(sum(bool(v) for v in f.values()))+')' if any(f.values()) else 'Filters…')

    def edit_filters(self):
        dlg=QDialog(self); dlg.setWindowTitle('Image filters'); lay=QVBoxLayout(dlg); f=self.filters
        def combo(label,items,value):
            lay.addWidget(QLabel(label)); c=QComboBox(); lay.addWidget(c)
            for name,key in items: c.addItem(name,key)
            c.setCurrentIndex(max(0,c.findData(value))); return c
        orientation=combo('Orientation',[(x.title(),x) for x in ('','landscape','portrait','square')],f.get('orientation','')); orientation.setItemText(0,'Any')
        fmt=combo('File format',[('Any','')]+[(x.upper(),x) for x in ('png','jpeg','webp','gif','bmp','tiff','avif')],f.get('format',''))
        category=combo('Missing category',[('Any / no constraint','')]+[(r['label'],r['key']) for r in self.db.execute('SELECT * FROM tag_categories ORDER BY label')],f.get('category',''))
        dims=[]
        for dim in ('width','height'):
            lay.addWidget(QLabel('Minimum '+dim+' (pixels; 0 = any)')); spin=QSpinBox(); spin.setRange(0,100000); spin.setValue(f.get(dim,0)); lay.addWidget(spin); dims.append(spin)
        row=QHBoxLayout(); lay.addLayout(row); clear=QPushButton('Clear filters'); clear.clicked.connect(lambda: (orientation.setCurrentIndex(0),fmt.setCurrentIndex(0),category.setCurrentIndex(0),dims[0].setValue(0),dims[1].setValue(0))); row.addWidget(clear)
        apply=QPushButton('Apply'); apply.clicked.connect(dlg.accept); row.addWidget(apply); cancel=QPushButton('Cancel'); cancel.clicked.connect(dlg.reject); row.addWidget(cancel)
        if dlg.exec():
            self.filters=dict(orientation=orientation.currentData(),format=fmt.currentData(),category=category.currentData(),width=dims[0].value(),height=dims[1].value()); self.reset_page()

    def change_search_tag(self,tag,exclude=False):
        try: tokens=shlex.split(self.search.text())
        except ValueError as exc:
            QMessageBox.warning(self,'Invalid search',str(exc)); return
        tokens=[t for t in tokens if resolve_tag(self.db,normalize_tag(t.removeprefix('-')))!=tag]
        tokens.append(('-' if exclude else '')+tag); self.search.setText(shlex.join(tokens)); self.reset_page()

    def tag_menu(self,pos):
        item=self.tag_list.itemAt(pos); tag=item.data(0,Qt.ItemDataRole.UserRole) if item else None
        if not tag: return
        menu=QMenu(self); menu.addAction('Include in search',lambda: self.change_search_tag(tag)); menu.addAction('Exclude from search',lambda: self.change_search_tag(tag,True))
        related=menu.addMenu('Related tags (shared images)')
        rows=self.db.execute('SELECT b.tag,count(*) n FROM tags a JOIN tags b ON a.hash=b.hash WHERE a.tag=? AND b.tag<>? GROUP BY b.tag ORDER BY n DESC,b.tag LIMIT 15',(tag,tag)).fetchall()
        if not rows: related.addAction('No related tags').setEnabled(False)
        for r in rows: related.addAction(f"{r['tag']} ({r['n']})",lambda checked=False,t=r['tag']: self.change_search_tag(t))
        menu.exec(self.tag_list.viewport().mapToGlobal(pos))

    def search_builder(self):
        dlg=QDialog(self); dlg.setWindowTitle('Build search'); dlg.resize(690,550); lay=QVBoxLayout(dlg)
        text=QLineEdit(self.search.text()); lay.addWidget(QLabel('Search expression (click + or − to add tags; edit directly to remove)')); lay.addWidget(text)
        find=QLineEdit(); find.setPlaceholderText('Find tags…'); lay.addWidget(find)
        mode=QComboBox(); mode.addItem('Match all included terms','all'); mode.addItem('Match any included term','any'); mode.setCurrentIndex(1 if self.match_mode=='any' else 0); lay.addWidget(mode)
        available=QListWidget(); lay.addWidget(available,1); catalog=tag_catalog(self.db)
        def populate(*_):
            needle=find.text().casefold(); available.clear()
            for r in catalog:
                if needle in (r['label']+' '+r['tag']).casefold():
                    item=QListWidgetItem(f"{r['label']}  [{r['category'] or 'Other'}]  ({r['n']})"); item.setData(Qt.ItemDataRole.UserRole,r['tag']); available.addItem(item)
        def add(exclude):
            item=available.currentItem()
            if not item: return
            tag=item.data(Qt.ItemDataRole.UserRole)
            try: tokens=shlex.split(text.text())
            except ValueError: return
            tokens=[t for t in tokens if resolve_tag(self.db,normalize_tag(t.removeprefix('-')))!=tag]
            if exclude is not None: tokens.append(('-' if exclude else '')+tag)
            text.setText(shlex.join(tokens))
        find.textChanged.connect(populate); populate(); available.itemDoubleClicked.connect(lambda _:add(False))
        row=QHBoxLayout(); lay.addLayout(row)
        for label,callback in [('+ Include',lambda:add(False)),('− Exclude',lambda:add(True)),('Remove term',lambda:add(None)),('Clear',text.clear)]:
            b=QPushButton(label); b.clicked.connect(callback); row.addWidget(b)
        apply=QPushButton('Apply search'); apply.clicked.connect(dlg.accept); lay.addWidget(apply)
        if dlg.exec():
            self.search.setText(text.text()); self.match_mode=mode.currentData(); self.match.blockSignals(True); self.match.setCurrentIndex(mode.currentIndex()); self.match.blockSignals(False); self.reset_page()

    def saved_menu(self):
        menu=QMenu(self); menu.addAction('Save current search…',self.save_current_search); menu.addSeparator()
        for r in self.db.execute('SELECT name,state FROM saved_searches ORDER BY name COLLATE NOCASE'):
            sub=menu.addMenu(r['name']); sub.addAction('Open',lambda checked=False,s=r['state']: self.apply_search_state(json.loads(s))); sub.addAction('Delete…',lambda checked=False,n=r['name']: self.delete_saved(n))
        menu.exec(self.saved_btn.mapToGlobal(self.saved_btn.rect().bottomLeft()))

    def save_current_search(self):
        try: self.discovery_query()
        except ValueError as exc: QMessageBox.warning(self,'Invalid search',str(exc)); return
        name,ok=QInputDialog.getText(self,'Save search','Collection name:')
        if not ok or not name.strip(): return
        if self.db.execute('SELECT 1 FROM saved_searches WHERE name=?',(name.strip(),)).fetchone():
            if QMessageBox.question(self,'Replace saved search?',name)!=QMessageBox.StandardButton.Yes: return
        save_search(self.db,name,self.search_state())

    def delete_saved(self,name):
        if QMessageBox.question(self,'Delete saved search?',name)==QMessageBox.StandardButton.Yes:
            with self.db: self.db.execute('DELETE FROM saved_searches WHERE name=?',(name,))

    def random_image(self):
        try: where,params=self.discovery_query()
        except ValueError: return
        total=self.db.execute('SELECT count(*) FROM images i'+where,params).fetchone()[0]
        if not total: return
        index=random.randrange(total); self.page=index//PAGE_SIZE; self.refresh_gallery()
        item=self.gallery.item(index%PAGE_SIZE)
        if item:
            self.gallery.clearSelection(); self.gallery.setCurrentItem(item); item.setSelected(True)
            if self.view_mode.currentIndex()==1: self.masonry.ensureWidgetVisible(self.masonry.tiles[index%PAGE_SIZE])
            else: self.gallery.scrollToItem(item)
            self.open_viewer()

    def copy_tags(self):
        ids=self.selected()
        if len(ids)==1:
            self.copied_tags=[r['tag'] for r in self.db.execute('SELECT tag FROM tags WHERE hash=?',(ids[0],))]; self.statusBar().showMessage(f'Copied {len(self.copied_tags)} tags internally.',5000)

    def paste_tags(self):
        ids=self.selected()
        if not ids or not self.copied_tags: return
        valid={resolve_tag(self.db,t) for t in self.copied_tags if self.db.execute('SELECT 1 FROM tags WHERE tag=? UNION SELECT 1 FROM tag_options WHERE tag=?',(t,t)).fetchone() or resolve_tag(self.db,t)!=t}
        if not valid: return
        if QMessageBox.question(self,'Paste tags?',f'Add {len(valid)} tags to {len(ids)} images? Single-choice categories in the copied tags will replace their current values.')!=QMessageBox.StandardButton.Yes: return
        try: assign_tags(self.db,ids,valid); self.after_tag_change(ids)
        except ValueError as exc: QMessageBox.warning(self,'Tag conflict',str(exc))

    def clear_search(self):
        self.apply_search_state(dict(text='',mode='all',filters={},folder=None,smart='all',missing=False,favorites=False,hidden=False,sort=self.sort.currentIndex()))

    def reset_page(self, *_):
        if self.restoring: return
        self.page=0; self.refresh_gallery()

    def change_page(self, delta):
        self.page=max(0,self.page+delta); self.refresh_gallery()

    def refresh_gallery(self):
        try: where, params=self.discovery_query()
        except ValueError as exc:
            self.statusBar().showMessage('Search error: '+str(exc)); return
        self.current_query=(where,params)
        self.total=self.db.execute('SELECT count(*) FROM images i'+where,params).fetchone()[0]
        self.page=min(self.page,max(0,(self.total-1)//PAGE_SIZE))
        rows=gallery_rows(self.db,where,params,self.sort.currentIndex(),PAGE_SIZE,self.page*PAGE_SIZE)
        self.rows=rows
        self.gallery.blockSignals(True); self.gallery.clear()
        for r in rows:
            name=self.row_text(r,self.view_mode.currentIndex()==2)
            item=QListWidgetItem(QIcon(str(thumb_path(r['hash']))),name); item.setData(Qt.ItemDataRole.UserRole,r['hash']); item.setToolTip(r['path'] or name); self.gallery.addItem(item)
        self.gallery.blockSignals(False)
        self.resize_thumbnails()
        if self.view_mode.currentIndex()==1: self.masonry.rebuild(rows,self.thumb_slider.value())
        self.active_scroll().setValue(0)
        self.count.setText(f'{self.page*PAGE_SIZE+1:,}–{self.page*PAGE_SIZE+len(rows):,} of {self.total:,}' if self.total else 'No images found')
        self.prev.setEnabled(self.page>0); self.next.setEnabled((self.page+1)*PAGE_SIZE<self.total); self.update_details()
        self.update_search_summary(); self.record_history()
        if self.context_counts.isChecked(): self.refresh_tags()

    def refresh_tags(self,*_):
        role=Qt.ItemDataRole.UserRole
        for n in range(self.tag_list.topLevelItemCount()):
            item=self.tag_list.topLevelItem(n); key=item.data(0,int(role)+1)
            self.tag_tree_seen.add(key)
            if item.isExpanded(): self.tag_tree_expanded.add(key)
            else: self.tag_tree_expanded.discard(key)
        old_scroll=self.tag_list.verticalScrollBar().value()
        self.tag_list.clear(); names=[]; headers={}
        cats=self.db.execute("SELECT * FROM tag_categories ORDER BY CASE key WHEN 'universe' THEN 0 WHEN 'type' THEN 1 ELSE 2 END,label COLLATE NOCASE").fetchall()
        def header(key,label):
            item=QTreeWidgetItem([label.upper()]); item.setData(0,int(role)+1,key)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            font=item.font(0); font.setBold(True); item.setFont(0,font)
            self.tag_list.addTopLevelItem(item); headers[key]=item; return item
        for cat in cats: header(cat['key'],cat['label'])
        rows=tag_catalog(self.db); names=[r['tag'] for r in rows]
        counts={}
        if self.context_counts.isChecked() and self.current_query:
            where,params=self.current_query
            counts={r['tag']:r['n'] for r in self.db.execute('SELECT t.tag,count(*) n FROM tags t JOIN (SELECT i.hash FROM images i'+where+') q ON q.hash=t.hash GROUP BY t.tag',params)}
        recent={r['tag']:r['touched'] for r in self.db.execute('SELECT * FROM recent_tags')}
        if self.tag_sort.currentIndex()==1: rows=sorted(rows,key=lambda r:(-r['n'],r['label'].casefold()))
        elif self.tag_sort.currentIndex()==2: rows=sorted(rows,key=lambda r:recent.get(r['tag'],''),reverse=True)
        needle=self.tag_filter.text().strip().casefold()
        for r in rows:
            n=counts.get(r['tag'],0) if self.context_counts.isChecked() else r['n']
            if self.hide_unused.isChecked() and not r['n']: continue
            if needle and needle not in r['label'].casefold() and needle not in r['tag'].casefold(): continue
            key=r['category'] or '__uncategorized__'
            parent=headers.get(key)
            if parent is None: parent=header(key,'Uncategorized')
            item=QTreeWidgetItem([f"{r['label']} ({n})"]); item.setData(0,role,r['tag']); item.setToolTip(0,r['tag']); parent.addChild(item)
        for key,item in headers.items():
            item.setHidden(item.childCount()==0 and bool(needle or self.hide_unused.isChecked())); item.setExpanded(bool(needle) or key in self.tag_tree_expanded or (key not in self.tag_tree_seen and key in ('universe','type')))
        self.tag_list.verticalScrollBar().setValue(old_scroll)
        completer=QCompleter(names,self.tag_entry); completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive); self.tag_entry.setCompleter(completer); self.completer=completer

    def find_tag(self,item,column=0):
        tag=item.data(0,Qt.ItemDataRole.UserRole)
        if tag: self.search.setText(tag); self.reset_page()

    def selected(self):
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.gallery.selectedItems()]

    def update_details(self):
        if self.view_mode.currentIndex()==1: self.masonry.sync()
        ids=self.selected(); self.current_tags.clear(); self.preview.clear(); self.info.clear(); self.render_categories(ids)
        for button in [self.tag_add,self.tag_remove,self.favorite_btn,self.canon_btn]: button.setEnabled(bool(ids))
        self.remove_image_btn.setEnabled(bool(ids) and self.worker is None); self.tag_entry.setEnabled(bool(ids)); self.open_btn.setEnabled(len(ids)==1); self.copy_btn.setEnabled(len(ids)==1); self.view_btn.setEnabled(len(ids)==1); self.suggest_btn.setEnabled(len(ids)==1)
        if not ids:
            self.selection_summary.setText('Select an image'); self.selection_summary.setToolTip(''); self.preview.setText('Select an image'); return
        if len(ids)==1:
            digest=ids[0]; r=self.db.execute('SELECT * FROM images WHERE hash=?',(digest,)).fetchone(); path=self.original_path(digest)
            self.selection_summary.setText(Path(path).name if path else 'Original unavailable'); self.selection_summary.setToolTip(path or 'Original unavailable')
            pix=QPixmap(str(thumb_path(digest))); self.preview.setPixmap(pix.scaled(260,210,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
            self.info.setText(f"{r['width']} × {r['height']}\n{path or 'Original unavailable'}")
        else: self.selection_summary.setText(f'{len(ids)} images selected'); self.selection_summary.setToolTip('Bulk tagging'); self.preview.setText(f'{len(ids)} images selected'); self.info.setText('Add or remove tags in bulk. The list shows the union of selected tags.')
        marks=','.join('?' for _ in ids)
        for r in self.db.execute(f'SELECT tag,count(*) n FROM tags WHERE hash IN ({marks}) GROUP BY tag ORDER BY tag',ids):
            item=QListWidgetItem(r['tag']+(f" ({r['n']}/{len(ids)})" if r['n']<len(ids) else '')); item.setData(Qt.ItemDataRole.UserRole,r['tag']); self.current_tags.addItem(item)

    def manage_tags(self):
        ids=self.selected(); dialog=TagManager(self.db,self); dialog.exec(); self.after_tag_change(ids)

    def render_categories(self,ids):
        while self.category_layout.count():
            item=self.category_layout.takeAt(0)
            if item.widget(): item.widget().deleteLater()
        if not ids:
            self.category_layout.addWidget(QLabel('Select images to assign tags.')); self.category_layout.addStretch(); return
        marks=','.join('?' for _ in ids)
        counts={r['tag']:r['n'] for r in self.db.execute(f'SELECT tag,count(*) n FROM tags WHERE hash IN ({marks}) GROUP BY tag',ids)}
        for cat in self.db.execute("SELECT * FROM tag_categories ORDER BY CASE key WHEN 'universe' THEN 0 WHEN 'type' THEN 1 ELSE 2 END,label COLLATE NOCASE").fetchall():
            key=cat['key']; opts=category_options(self.db,key)
            group=QGroupBox(cat['label'].upper()); lay=QVBoxLayout(group); lay.setSpacing(4)
            if not opts:
                lay.addWidget(QLabel('Add options in Tags.'))
            elif cat['mode']=='single':
                combo=QComboBox(); combo.addItem('— None —',None)
                active=[r['tag'] for r in opts if counts.get(r['tag'],0)>0]
                for r in opts: combo.addItem(r['label'],r['tag'])
                if len(active)==1 and counts[active[0]]==len(ids): combo.setCurrentIndex(combo.findData(active[0]))
                elif active:
                    combo.insertItem(0,'— Mixed / multiple —','__mixed__'); combo.setCurrentIndex(0)
                combo.activated.connect(lambda idx,c=combo,k=key: self.pick_category(k,c.itemData(idx)))
                lay.addWidget(combo)
            else:
                for r in opts:
                    cb=QCheckBox(r['label']); cb.setToolTip(r['tag']); n=counts.get(r['tag'],0)
                    if 0<n<len(ids): cb.setTristate(True); cb.setCheckState(Qt.CheckState.PartiallyChecked)
                    else: cb.setChecked(n==len(ids))
                    cb.clicked.connect(lambda checked,t=r['tag']: self.pick_option(t,checked)); lay.addWidget(cb)
            self.category_layout.addWidget(group)
        self.category_layout.addStretch()

    def pick_category(self,key,tag):
        if tag=='__mixed__': return
        ids=self.selected()
        if ids: set_category(self.db,ids,key,tag); self.after_tag_change(ids)

    def pick_option(self,tag,checked):
        ids=self.selected()
        if ids: set_option(self.db,ids,tag,checked); self.after_tag_change(ids)

    def original_path(self,digest):
        for r in self.db.execute('SELECT path FROM paths WHERE hash=? AND present=1 ORDER BY path',(digest,)):
            if os.path.isfile(r['path']): return r['path']
        return None

    def gallery_menu(self, pos):
        item=self.gallery.itemAt(pos)
        if item is None: return
        if not item.isSelected():
            self.gallery.clearSelection(); self.gallery.setCurrentItem(item); item.setSelected(True)
        self.image_actions_menu(self.gallery.viewport().mapToGlobal(pos))

    def remove_image_menu(self):
        self.image_actions_menu(self.remove_image_btn.mapToGlobal(self.remove_image_btn.rect().bottomLeft()))

    def image_actions_menu(self, pos):
        if not self.selected() or self.worker is not None: return
        menu=QMenu(self)
        if len(self.selected())==1:
            menu.addAction('View image',self.open_viewer); menu.addAction('Open original',self.open_original); menu.addAction('Copy image',self.copy_image); menu.addSeparator()
        if len(self.selected())==1: menu.addAction('Copy tags',self.copy_tags); menu.addAction('Image notes / prompt…',self.edit_image_notes)
        menu.addAction('Link images to worldbuilding entry…',self.link_selection_to_lore)
        if self.copied_tags: menu.addAction('Paste tags…',self.paste_tags)
        menu.addSeparator()
        menu.addAction('Hide from archive (keep original)',self.hide_selected)
        menu.addAction('Unhide / restore to archive',self.unhide_selected)
        menu.addSeparator()
        menu.addAction('Send original file(s) to Recycle Bin',self.recycle_selected)
        menu.exec(pos)

    def hide_selected(self):
        ids=self.selected()
        if not ids or self.worker is not None: return
        with self.db:
            self.db.executemany('INSERT OR IGNORE INTO hidden_images VALUES(?)',[(i,) for i in ids])
        self.refresh_gallery(); self.statusBar().showMessage(f'Hidden {len(ids)} image(s). Original files and tags kept.',7000)

    def unhide_selected(self):
        ids=self.selected()
        if not ids or self.worker is not None: return
        with self.db:
            self.db.executemany('DELETE FROM hidden_images WHERE hash=?',[(i,) for i in ids])
        self.refresh_gallery(); self.statusBar().showMessage('Selected images unhidden.',7000)

    def recycle_selected(self):
        ids=self.selected()
        if not ids or self.worker is not None: return
        targets=[]; failures=[]
        for digest in ids:
            # Exactly the path shown in the gallery, never an arbitrary duplicate.
            row=self.db.execute('SELECT path,present FROM paths WHERE hash=? ORDER BY present DESC,path LIMIT 1',(digest,)).fetchone()
            if not row or not row['present'] or not os.path.isfile(row['path']):
                failures.append('Original missing: '+(row['path'] if row else digest)); continue
            targets.append((digest,row['path']))
        if not targets:
            QMessageBox.information(self,'No files to recycle','No selected original files are available. Rescan folders if needed.'); return
        box=QMessageBox(self); box.setIcon(QMessageBox.Icon.Warning); box.setWindowTitle('Send originals to Recycle Bin?')
        box.setText(f'Move {len(targets)} original file(s) to the Recycle Bin?')
        box.setInformativeText('This removes files from their actual folders. Tags are kept, and identical copies elsewhere are not touched. No permanent-delete fallback is used.'+(f' {len(failures)} unavailable image(s) will be skipped.' if failures else ''))
        box.setDetailedText('\n'.join(p for _,p in targets))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel); box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if box.exec()!=QMessageBox.StandardButton.Yes: return
        done=0
        for digest,path in targets:
            try:
                if not os.path.isfile(path) or fingerprint(path)!=digest:
                    raise OSError('File missing or changed since indexing; rescan first.')
                f=QFile(path)
                if not f.moveToTrash(): raise OSError(f.errorString())
                with self.db:
                    self.db.execute('UPDATE paths SET present=0 WHERE path=? AND hash=?',(path,digest))
                done+=1
            except (OSError,RuntimeError) as exc:
                failures.append(f'{path}: {exc}')
        self.refresh_gallery()
        self.statusBar().showMessage(f'Recycled {done} file(s). {len(failures)} skipped/failed.',10000)
        if failures:
            box=QMessageBox(self); box.setIcon(QMessageBox.Icon.Warning); box.setWindowTitle('Some files were not recycled'); box.setText(f'{done} recycled, {len(failures)} skipped or failed.'); box.setDetailedText('\n'.join(failures)); box.exec()

    def open_original(self):
        ids=self.selected()
        if len(ids)!=1: return
        path=self.original_path(ids[0])
        if path: QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else: QMessageBox.information(self,'Missing file','Rescan folders to reconnect a moved image.')

    def copy_image(self):
        ids=self.selected()
        if len(ids)!=1: return
        path=self.original_path(ids[0]); im=QImage(path) if path else QImage()
        if im.isNull(): QMessageBox.warning(self,'Copy failed','The original is unavailable or cannot be decoded by Qt.'); return
        QApplication.clipboard().setImage(im); self.statusBar().showMessage('Full-resolution image copied to clipboard.',5000)

    def add_tags(self):
        ids=self.selected(); tags={normalize_tag(t) for t in self.tag_entry.text().split(',') if t.strip()}
        if not ids or not tags: return
        try: assign_tags(self.db,ids,tags)
        except ValueError as exc: QMessageBox.warning(self,'Tag conflict',str(exc)); return
        self.tag_entry.clear(); self.after_tag_change(ids)

    def remove_tags(self):
        ids=self.selected(); tags=[i.data(Qt.ItemDataRole.UserRole) for i in self.current_tags.selectedItems()]
        self.db.executemany('DELETE FROM tags WHERE hash=? AND tag=?',[(i,t) for i in ids for t in tags]); self.db.commit(); self.after_tag_change(ids)

    def toggle_tag(self,tag):
        ids=self.selected()
        if not ids: return
        all_have=all(self.db.execute('SELECT 1 FROM tags WHERE hash=? AND tag=?',(i,tag)).fetchone() for i in ids)
        sql='DELETE FROM tags WHERE hash=? AND tag=?' if all_have else 'INSERT OR IGNORE INTO tags VALUES(?,?)'
        self.db.executemany(sql,[(i,tag) for i in ids]); self.db.commit(); self.after_tag_change(ids)

    def after_tag_change(self,ids):
        scroll=self.category_scroll.verticalScrollBar().value()
        gallery_scroll=self.active_scroll().value()
        self.refresh_tags(); self.refresh_gallery(); wanted=set(ids)
        self.gallery.blockSignals(True)
        for n in range(self.gallery.count()):
            item=self.gallery.item(n); item.setSelected(item.data(Qt.ItemDataRole.UserRole) in wanted)
        self.gallery.blockSignals(False); self.update_details()
        self.active_scroll().setValue(gallery_scroll)
        QTimer.singleShot(0,lambda: self.category_scroll.verticalScrollBar().setValue(scroll))

    def closeEvent(self,event):
        if self.worker is not None and self.worker.isRunning():
            self.worker.requestInterruption(); self.statusBar().showMessage('Stopping scan; close again after it finishes.'); event.ignore(); return
        if hasattr(self,'lore') and not self.lore.confirm_leave(): event.ignore(); return
        self.closing=True; self.debounce.stop(); self.maintenance.stop(); self.backup_timer.stop(); self.stop_watch()
        self.settings.setValue('last_search',json.dumps(self.search_state())); self.settings.setValue('geometry',self.saveGeometry()); self.settings.setValue('splitter',self.split.saveState())
        self.settings.setValue('view',self.view_mode.currentIndex()); self.settings.setValue('thumb',self.thumb_slider.value()); self.settings.setValue('sort',self.sort.currentIndex()); self.settings.sync()
        self.db.close(); super().closeEvent(event)


def main():
    app=QApplication(sys.argv[:1]); app.setStyle('Fusion'); app.setStyleSheet(STYLE)
    app.setApplicationName('SolarArchive'); app.setApplicationVersion(VERSION); app.setWindowIcon(QIcon(str(asset_path('solararchive.ico'))))
    def report_exception(kind,exc,tb):
        log_dir=DATA if DATA.exists() else HOME
        diagnostic_log(log_dir,'Unhandled callback: '+''.join(traceback.format_exception(kind,exc,tb)))
        if sys.stderr is not None: sys.__excepthook__(kind,exc,tb)
        QMessageBox.critical(None,'SolarArchive error',f'{kind.__name__}: {exc}\n\nDiagnostic log: {log_dir / "diagnostics.log"}')
    sys.excepthook=report_exception
    try:
        HOME.mkdir(parents=True,exist_ok=True)
        # Keep the installed instance lock outside the data folder so first-run migration can be atomic.
        lock_path=HOME/'installed-instance.lock' if INSTALLED else DATA/'instance.lock'
        lock_path.parent.mkdir(parents=True,exist_ok=True)
        lock=QLockFile(str(lock_path))
        if not lock.tryLock(100):
            QMessageBox.warning(None,'SolarArchive is already open','Close the other SolarArchive instance before opening this archive or opening a compendium from Explorer.'); return 1
        try:
            if INSTALLED and not DATA.exists():
                answer=QMessageBox.question(None,'Existing SolarArchive archive?', 'Do you want to copy an existing SolarArchive project into this installation? Choose No for a new, empty archive.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.No)
                if answer==QMessageBox.StandardButton.Cancel: return 0
                if answer==QMessageBox.StandardButton.Yes:
                    old=QFileDialog.getExistingDirectory(None,'Select old SolarArchive project folder',str(Path.home()))
                    if not old: return 0
                    old=Path(old)
                    if not (old/'archive_data'/'archive.sqlite3').is_file(): raise ValueError('Select the project folder containing archive_data/ archive.sqlite3.')
                    legacy_lock=QLockFile(str(old/'archive_data'/'instance.lock'))
                    if not legacy_lock.tryLock(100): raise RuntimeError('Close the old SolarArchive before migrating its archive.')
                    try:
                        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                        migrate_archive(old,DATA)
                    finally:
                        QApplication.restoreOverrideCursor(); legacy_lock.unlock()
                    QMessageBox.information(None,'Archive copied','Your archive was copied to '+str(DATA)+'. Your old project and original artwork remain untouched. Previous exports remain in the old exports folder.')
            DATA.mkdir(parents=True,exist_ok=True); EXPORTS.mkdir(parents=True,exist_ok=True)
            preflight_backup(DATA,DB)
            diagnostic_log(DATA,'Starting SolarArchive '+VERSION)
            window=Window()
            if not INSTALLED and (BASE/'personal-legacy-aliases.json').is_file() and not window.db.execute("SELECT 1 FROM archive_settings WHERE key='legacy_aliases_v1'").fetchone():
                preserve_legacy_aliases(window.db,BASE/'personal-legacy-aliases.json')
                with window.db: window.db.execute("INSERT INTO archive_settings VALUES('legacy_aliases_v1','1')")
            window.show()
            args=sys.argv[1:]
            if len(args)==1 and Path(args[0]).suffix.lower()=='.solarworld':
                def open_requested():
                    if QApplication.activeModalWidget() is not None:
                        QTimer.singleShot(300,open_requested); return
                    window.mode.setCurrentIndex(1); window.tabs.setCurrentIndex(2)
                    window.world_library.import_path(args[0],open_after=True)
                QTimer.singleShot(500,open_requested)
            code=app.exec(); diagnostic_log(DATA,'Application closed'); return code
        finally: lock.unlock()
    except Exception as exc:
        report_exception(type(exc),exc,exc.__traceback__); return 1


if __name__=='__main__':
    sys.exit(main())
