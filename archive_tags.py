# SPDX-License-Identifier: GPL-3.0-only
"""Tag catalog, assignments, aliases and tag-backed lore preservation; no Qt."""
from __future__ import annotations
import json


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


def preserve_lore_gallery(db,tag):
    row=db.execute('SELECT id FROM lore_entries WHERE tag=?',(tag,)).fetchone()
    if not row: return
    # Called within the enclosing tag operation's transaction; never commit separately.
    position=db.execute('SELECT coalesce(max(position),-1)+1 FROM lore_images WHERE entry_id=?',(row[0],)).fetchone()[0]
    for n,r in enumerate(db.execute('SELECT hash FROM tags WHERE tag=? ORDER BY hash',(tag,)).fetchall()):
        db.execute('INSERT OR IGNORE INTO lore_images(entry_id,hash,position) VALUES(?,?,?)',(row[0],r[0],position+n))
