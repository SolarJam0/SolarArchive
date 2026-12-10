# SPDX-License-Identifier: GPL-3.0-only
"""World schema and data-only lore revision/wiki helpers; no Qt."""
from __future__ import annotations
import json
import re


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


from archive_search import gallery_rows

def lore_gallery(db,entry_id):
    entry=db.execute('SELECT * FROM lore_entries WHERE id=?',(entry_id,)).fetchone()
    if not entry: return []
    rows=gallery_rows(db," WHERE (EXISTS(SELECT 1 FROM lore_images li WHERE li.entry_id=? AND li.hash=i.hash) OR EXISTS(SELECT 1 FROM tags t WHERE t.hash=i.hash AND t.tag=?))",(entry_id,entry['tag']),0)
    order={r['hash']:r['position'] for r in db.execute('SELECT hash,position FROM lore_images WHERE entry_id=?',(entry_id,))}
    return sorted(rows,key=lambda r:(r['hash'] not in order,order.get(r['hash'],0)))


def timeline_rows(db,tid):
    return db.execute('''SELECT t.*,e.title,e.kind FROM timeline_events t JOIN lore_entries e ON e.id=t.entry_id WHERE t.timeline_id=? ORDER BY t.position,t.id''',(tid,)).fetchall()

