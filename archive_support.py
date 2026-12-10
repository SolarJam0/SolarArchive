# SPDX-License-Identifier: GPL-3.0-only
"""Local maintenance utilities. No network access or Qt dependency."""
from __future__ import annotations
import os
import platform
import sqlite3
import sys
import shutil
import threading
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from importlib.metadata import version, PackageNotFoundError

VERSION = '1.0.0-rc3'
_log_lock = threading.Lock()


def diagnostic_log(data, message):
    """Bound local log size; failure to log does not block normal operations."""
    try:
        with _log_lock:
            data = Path(data); data.mkdir(parents=True, exist_ok=True)
            log = data / 'diagnostics.log'
            if log.exists() and log.stat().st_size > 2*1024**2:
                os.replace(log, data / 'diagnostics.previous.log')
            with log.open('a', encoding='utf-8') as f:
                f.write(datetime.now().isoformat(timespec='seconds')+' '+str(message)+'\n')
    except OSError:
        pass


def preflight_backup(data, db):
    """Make one verified, independent upgrade snapshot before opening creator DB."""
    data, db = Path(data), Path(db)
    if not db.is_file():
        return None
    folder = data/'upgrade_backups'; folder.mkdir(parents=True, exist_ok=True)
    dest = folder/f'before-{VERSION}.sqlite3'
    if dest.exists():
        # A previous upgrade snapshot is intentionally never overwritten.
        with closing(sqlite3.connect(dest.resolve().as_uri()+'?mode=ro', uri=True)) as check:
            if check.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise sqlite3.DatabaseError('Existing upgrade backup failed verification. Back up archive_data manually before proceeding.')
        return dest
    temp = dest.with_name(dest.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True, timeout=20)) as source, closing(sqlite3.connect(temp)) as target:
            source.backup(target)
            if target.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise sqlite3.DatabaseError('Upgrade snapshot failed verification. Original database not modified.')
        os.replace(temp, dest)
        return dest
    finally:
        if temp.exists(): temp.unlink()


def health_report(base, data, db, exports, monitoring):
    base, data, db, exports = map(Path, (base, data, db, exports))
    lines = [f'SolarArchive {VERSION} — local diagnostics', datetime.now().isoformat(timespec='seconds'), '', f'OS: {platform.system()} {platform.release()}', f'Python: {platform.python_version()}', f'SQLite: {sqlite3.sqlite_version}', f'Folder monitoring available: {bool(monitoring)}']
    for package in ('PySide6-Essentials','Pillow','watchdog'):
        try: v = version(package)
        except PackageNotFoundError: v = 'not installed'
        lines.append(f'{package}: {v}')
    lines += ['',f'Program: {base}',f'Data: {data}',f'Exports: {exports}',f'Free disk space: {shutil.disk_usage(data).free/1024**3:.2f} GiB',f'Exports folder exists: {exports.is_dir()}']
    try:
        with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as conn:
            conn.execute('PRAGMA query_only=ON')
            integrity = conn.execute('PRAGMA quick_check').fetchall()
            lines += ['', 'Database quick check: '+('PASS' if integrity==[('ok',)] else 'FAILED'), 'Foreign key check: '+('PASS' if conn.execute('PRAGMA foreign_key_check').fetchone() is None else 'FAILED')]
            for table in ('images','paths','tags','roots','lore_entries'):
                lines.append(f'{table}: {conn.execute("SELECT count(*) FROM "+table).fetchone()[0]:,}')
            lines.append(f'Missing indexed paths: {conn.execute("SELECT count(*) FROM paths WHERE present=0").fetchone()[0]:,}')
    except (OSError,sqlite3.Error) as exc: lines.append('Database checks failed: '+str(exc))
    lines += ['',f'Local packages: {sum(1 for _ in (data/"compendiums").glob("*.solarworld"))}',f'Database snapshots: {sum(1 for _ in (data/"backups").glob("*.sqlite3"))}',f'Upgrade snapshots: {sum(1 for _ in (data/"upgrade_backups").glob("*.sqlite3"))}',f'Diagnostic log: {data/"diagnostics.log"}',f'Export log: {data/"export.log"}', '', 'Paths may contain personal information. Review before sharing. No report is uploaded.']
    return '\n'.join(lines)
