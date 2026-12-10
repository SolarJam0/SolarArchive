# SPDX-License-Identifier: GPL-3.0-only
"""Safety helpers for exports. Never modify the archive or indexed originals."""
from __future__ import annotations
import os
import stat
import tempfile
from pathlib import Path


def safe_export_destination(db, destination, data=None):
    """Reject private archive files and indexed image destinations, including aliases."""
    path = Path(destination).absolute()
    resolved = path.resolve()
    if path.is_symlink() or (path.exists() and getattr(path.lstat(), 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 1024)):
        raise ValueError('Choose an export destination that is not a linked file.')
    # Also protect the actual open database even when callers use custom archive paths.
    protected = [Path(data).resolve()] if data is not None else []
    for _, name, filename in db.execute('PRAGMA database_list'):
        if name == 'main' and filename:
            protected.append(Path(filename).resolve().parent)
    if any(resolved == folder or folder in resolved.parents for folder in protected):
        raise ValueError('Exports must be saved outside the private archive data folder.')
    # An atomic replacement cannot truncate an original through a hard link, but
    # reject known paths and existing hard-link aliases nonetheless.
    if path.exists():
        if not path.is_file():
            raise ValueError('Choose a regular file for the export destination.')
        for (original,) in db.execute('SELECT path FROM paths'):
            p = Path(original)
            if p.resolve() == resolved:
                raise ValueError('An export cannot replace an indexed original image.')
            try:
                same = path.samefile(p)
            except OSError:
                same = False
            if same:
                raise ValueError('An export cannot replace an indexed original image.')
    return path


def atomic_text_export(db, destination, content, data=None):
    """Write a complete UTF-8 file before replacing the selected destination."""
    dest = safe_export_destination(db, destination, data)
    fd, name = tempfile.mkstemp(prefix='.solararchive-export-', suffix='.tmp', dir=dest.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        safe_export_destination(db, dest, data)
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)
