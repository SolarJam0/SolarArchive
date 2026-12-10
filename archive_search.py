# SPDX-License-Identifier: GPL-3.0-only
"""Gallery query construction and filename suggestions; no Qt."""
from __future__ import annotations
import os
import re
import shlex
from pathlib import Path
from datetime import datetime
from archive_tags import normalize_tag, resolve_tag, STARTER_TAGS


def normpath(path):
    return os.path.normcase(os.path.abspath(path))


def is_under(path, root):
    try:
        return os.path.commonpath([normpath(path), normpath(root)]) == normpath(root)
    except ValueError:  # Different Windows drives.
        return False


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
