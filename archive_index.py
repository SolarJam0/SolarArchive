# SPDX-License-Identifier: GPL-3.0-only
"""Reference-based indexing, thumbnail generation and folder preferences (no Qt)."""
from __future__ import annotations
import os
from pathlib import Path
from PIL import Image, ImageOps
from archive_search import normpath, is_under
from solarworld import fingerprint

EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff', '.avif'}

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


def thumb_path(cache, digest):
    return cache / (digest + '.jpg')


def inspect_image(cache, path, digest):
    with Image.open(path) as source:
        im = ImageOps.exif_transpose(source)
        width, height = im.size
        im.thumbnail((320, 320), Image.Resampling.LANCZOS)
        rgba = im.convert('RGBA')
        bg = Image.new('RGBA', rgba.size, '#222222')
        bg.alpha_composite(rgba)
        dest = thumb_path(cache, digest)
        tmp = dest.with_suffix('.tmp')
        bg.convert('RGB').save(tmp, 'JPEG', quality=83)
        os.replace(tmp, dest)
    return width, height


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


def relocate_root(db,old,new, *, data):
    old,new=normpath(old),normpath(new)
    if old==new: return
    if is_under(old,new) or is_under(new,old): raise ValueError('Choose a separate destination, not a parent or child of the old folder.')
    if not os.path.isdir(new): raise ValueError('Destination folder is unavailable.')
    if is_under(new,data): raise ValueError('Choose an original image folder, not the archive cache.')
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


def scan_roots(db, roots, progress=lambda s: None, cancelled=lambda: False, *, data, cache):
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
            dirs[:]=[d for d in dirs if not is_under(os.path.join(directory,d),data)]
            if cancelled(): incomplete=True; break
            for name in names:
                if cancelled(): incomplete=True; break
                if Path(name).suffix.lower() not in EXTENSIONS: continue
                path=normpath(os.path.join(directory,name))
                if is_under(path,data) or path in seen: continue
                seen.add(path)
                try:
                    stat=os.stat(path); created=getattr(stat,'st_birthtime_ns',None)
                    if created is None and hasattr(stat,'st_birthtime'): created=int(stat.st_birthtime*1_000_000_000)
                    previous=db.execute('SELECT hash,size,mtime,present,created FROM paths WHERE path=?',(path,)).fetchone()
                    if previous and previous['size']==stat.st_size and previous['mtime']==stat.st_mtime_ns and thumb_path(cache, previous['hash']).is_file():
                        if not previous['present'] or previous['created']!=created:
                            with db: db.execute('UPDATE paths SET present=1,created=? WHERE path=?',(created,path))
                    else:
                        digest=fingerprint(path)
                        known=db.execute('SELECT hash FROM images WHERE hash=?',(digest,)).fetchone()
                        dimensions=inspect_image(cache, path,digest) if not known or not thumb_path(cache, digest).is_file() else None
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

