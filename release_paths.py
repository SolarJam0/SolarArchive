# SPDX-License-Identifier: GPL-3.0-only
"""Distribution paths and safe, opt-in migration of a closed legacy archive."""
from __future__ import annotations
import json, os, shutil, sqlite3, stat, sys, tempfile
from contextlib import closing
from pathlib import Path


def locations(program, frozen=False, env=None):
    program=Path(program).resolve(); env=os.environ if env is None else env
    installed=bool(frozen and (program/'installed.mode').is_file())
    if installed:
        home=Path(env.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')/'SolarArchive'
    else:
        home=program
    return home, home/'archive_data', home/'exports', installed


def asset_path(name):
    # PyInstaller onedir assets reside in the runtime bundle, not the user data directory.
    return Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))/'assets'/name


def _plain(path):
    info=path.lstat()
    return not path.is_symlink() and not bool(getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024))


def _copy_tree(source,dest):
    if not _plain(source): raise ValueError(f'Linked directories are not supported during migration: {source}')
    dest.mkdir()
    for p in source.iterdir():
        if p.name=='instance.lock' or p.name.endswith(('.tmp','-wal','-shm','-journal')): continue
        if not _plain(p): raise ValueError(f'Linked files are not supported during migration: {p}')
        if p.is_dir(): _copy_tree(p,dest/p.name)
        elif p.is_file(): shutil.copy2(p,dest/p.name)
        else: raise ValueError(f'Unsupported archive file: {p}')


def preserve_legacy_aliases(db, file):
    """Personal migration companion is never included in public executable bundles."""
    file=Path(file)
    if not file.is_file(): return
    data=json.loads(file.read_text(encoding='utf-8'))
    if not isinstance(data,dict): raise ValueError('Invalid legacy alias mapping')
    with db:
        for key, entries in data.items():
            if not isinstance(key,str) or not isinstance(entries,list): continue
            for entry in entries:
                if not isinstance(entry,list) or len(entry)<2 or not all(isinstance(v,str) for v in entry): continue
                label,*aliases=entry
                for alias in aliases:
                    target=key+':'+alias
                    if db.execute('SELECT 1 FROM tag_options WHERE tag=?',(target,)).fetchone(): break
                else: continue
                for alias in aliases:
                    old=key+':'+alias
                    if old!=target and not db.execute('SELECT 1 FROM tag_options WHERE tag=?',(old,)).fetchone():
                        db.execute('INSERT OR IGNORE INTO tag_aliases(alias,tag) VALUES(?,?)',(old,target))


def migrate_archive(source_project, target_data):
    """Caller must lock the source and destination. Copy only; never overwrite either archive."""
    source_project=Path(source_project).resolve(); source=source_project/'archive_data'; target=Path(target_data).resolve()
    if source.resolve()==target or source.resolve() in target.parents or target in source.resolve().parents: raise ValueError('Choose a separate existing archive.')
    if not (source/'archive.sqlite3').is_file(): raise ValueError('Select the old SolarArchive project folder containing archive_data/ archive.sqlite3.')
    if target.exists(): raise FileExistsError('Destination archive already exists. Migration will not overwrite it.')
    if not _plain(source) or not _plain(source/'archive.sqlite3'): raise ValueError('Linked archive folders or databases are not supported.')
    target.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.migration-',dir=target.parent))
    try:
        for p in source.iterdir():
            if p.name in ('archive.sqlite3','instance.lock') or p.name.endswith(('.tmp','-wal','-shm','-journal')): continue
            if not _plain(p): raise ValueError(f'Linked files are not supported during migration: {p}')
            if p.is_dir(): _copy_tree(p,stage/p.name)
            elif p.is_file(): shutil.copy2(p,stage/p.name)
            else: raise ValueError(f'Unsupported archive file: {p}')
        with closing(sqlite3.connect((source/'archive.sqlite3').as_uri()+'?mode=ro',uri=True,timeout=15)) as old, closing(sqlite3.connect(stage/'archive.sqlite3')) as new:
            old.backup(new)
            if new.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]: raise sqlite3.DatabaseError('Migrated database failed integrity verification.')
            if new.execute('PRAGMA foreign_key_check').fetchone() is not None: raise sqlite3.DatabaseError('Migrated database has invalid references.')
            if new.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tag_aliases'").fetchone():
                preserve_legacy_aliases(new,source_project/'personal-legacy-aliases.json')
            new.execute('PRAGMA journal_mode=DELETE')
        if target.exists(): raise FileExistsError('Destination created during migration; no files overwritten.')
        stage.rename(target)
    finally:
        if stage.exists(): shutil.rmtree(stage)
    return target
