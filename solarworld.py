# SPDX-License-Identifier: GPL-3.0-only
"""Data-only SolarWorld validation and import. No Qt or creator database access."""
from __future__ import annotations
import hashlib, html, json, re, time, uuid, zipfile, os
from pathlib import Path
from html.parser import HTMLParser
from PIL import Image

def fingerprint(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


WORLD_FORMAT = 'solararchive.world'


WORLD_VERSION = 1


WORLD_MANIFEST_LIMIT = 24 * 1024**2


WORLD_ASSET_LIMIT = 64 * 1024**2


WORLD_TOTAL_LIMIT = 1024**3


WORLD_MEMBER_LIMIT = 12000


WORLD_PIXELS = 40_000_000


def world_uuid(value):
    return isinstance(value,str) and re.fullmatch(r'[0-9a-f]{32}',value) is not None


def world_hash(value):
    return isinstance(value,str) and re.fullmatch(r'[0-9a-f]{64}',value) is not None


class PublicLoreHTML(HTMLParser):
    """Allow only inert formatting, local package images and known entry links."""
    allowed={'p','div','span','b','strong','i','em','u','s','h1','h2','h3','h4','h5','h6','br','ul','ol','li','blockquote','pre','code','a','img','table','tr','td','th','hr','sub','sup'}
    blocked={'head','script','style','iframe','object','embed','svg','math','template'}
    def __init__(self,entries,assets):
        super().__init__(convert_charrefs=True); self.entries=entries; self.assets=assets; self.out=[]; self.skip=[]; self.anchors=[]
    def handle_starttag(self,tag,attrs):
        if self.skip:
            if tag in self.blocked: self.skip.append(tag)
            return
        if tag in self.blocked: self.skip.append(tag); return
        if tag not in self.allowed: return
        a=dict(attrs); esc=html.escape
        if tag=='a':
            ref=a.get('href') or ''; m=re.fullmatch(r'solarentry:([0-9a-f]{32})',ref)
            allowed=bool(m and m.group(1) in self.entries); self.anchors.append(allowed)
            if allowed: self.out.append(f'<a href="{ref}">')
            return
        if tag=='img':
            m=re.fullmatch(r'solarimage:([0-9a-f]{64})',a.get('src') or '')
            if m and m.group(1) in self.assets:
                self.out.append(f'<img src="solarimage:{m.group(1)}" width="320" />')
            return
        styles=[]
        for pair in (a.get('style') or '').split(';'):
            k,sep,v=pair.partition(':'); k=k.strip().lower(); v=v.strip().lower()
            if sep and ((k=='font-weight' and re.fullmatch(r'(normal|bold|[1-9]00)',v)) or (k=='font-style' and v in ('normal','italic')) or (k=='text-decoration' and v in ('underline','line-through','none')) or (k=='text-align' and v in ('left','center','right','justify')) or (k=='font-size' and re.fullmatch(r'(?:[8-9]|[12][0-9]|3[0-2])pt',v))): styles.append(k+':'+v)
        self.out.append('<'+tag+(' style="'+esc(';'.join(styles),quote=True)+'"' if styles else '')+'>')
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in ('img','br','hr'): self.handle_endtag(tag)
    def handle_endtag(self,tag):
        if self.skip:
            if tag==self.skip[-1]: self.skip.pop()
            return
        if tag=='a':
            if self.anchors and self.anchors.pop(): self.out.append('</a>')
        elif tag in self.allowed and tag not in ('img','br','hr'): self.out.append('</'+tag+'>')
    def handle_data(self,data):
        if not self.skip: self.out.append(html.escape(data))


def public_html(body,entries,assets):
    parser=PublicLoreHTML(entries,assets); parser.feed(body or ''); parser.close(); return ''.join(parser.out)


READER_THEMES = {
    'gold': ('Midnight gold','#191a1d','#24262a','#f0e9dc','#a8a49b','#d4af66','#3c3830'),
    'parchment': ('Parchment','#f1e8d7','#fff9ed','#322b24','#746654','#805322','#d8cbb4'),
    'crimson': ('Crimson dusk','#21191e','#2d222a','#f1e1e4','#b6a0a8','#e397a6','#4b333e'),
    'azure': ('Deep azure','#151f2b','#203043','#e1edf6','#a3b7ca','#83bfeb','#344b61'),
}


def validate_presentation(value, entries, assets):
    if not isinstance(value,dict): raise ValueError('Invalid presentation metadata.')
    result={}
    for key,limit in [('synopsis',16000),('genre',300),('website',2000)]:
        text=value.get(key,'')
        if not isinstance(text,str) or len(text)>limit: raise ValueError('Invalid presentation '+key)
        try: text.encode('utf-8')
        except UnicodeError: raise ValueError('Invalid Unicode in presentation '+key) from None
        result[key]=text
    cover=value.get('cover')
    if cover is not None and (not world_hash(cover) or cover not in assets): raise ValueError('Presentation cover is not an approved asset.')
    result['cover']=cover
    guide=value.get('guide',[])
    if not isinstance(guide,list) or len(guide)>5000 or any(not world_uuid(x) or x not in entries for x in guide) or len(set(guide))!=len(guide): raise ValueError('Invalid reading path.')
    result['guide']=guide
    theme=value.get('theme','gold')
    if not isinstance(theme,str) or theme not in READER_THEMES: raise ValueError('Invalid reader theme.')
    result['theme']=theme
    spoilers=value.get('spoilers',[])
    if not isinstance(spoilers,list) or len(spoilers)>5000 or any(not world_uuid(x) or x not in entries for x in spoilers) or len(set(spoilers))!=len(spoilers): raise ValueError('Invalid spoiler entry list.')
    result['spoilers']=spoilers
    return result


def presentation_for(m):
    root=next(e for e in m['entries'] if e['id']==m['universe'])
    p=m.get('presentation',{})
    return {'synopsis':p.get('synopsis') or root['summary'], 'genre':p.get('genre',''), 'website':p.get('website',''), 'cover':p.get('cover') or root['cover'], 'guide':p.get('guide',[]), 'theme':p.get('theme','gold'), 'spoilers':p.get('spoilers',[])}


def read_world_package(path,verify_images=True,progress=None,check=None):
    """Validate a data-only ZIP. Never extract members or execute imported content."""
    import io
    def fail(msg): raise ValueError('Invalid .solarworld: '+msg)
    def obj(v):
        if not isinstance(v,dict): fail('expected object')
        return v
    def arr(v,maxlen=50000):
        if not isinstance(v,list) or len(v)>maxlen: fail('invalid array')
        return v
    def string(v,limit=2_000_000):
        if not isinstance(v,str) or len(v)>limit: fail('invalid text')
        try: v.encode('utf-8')
        except UnicodeError: fail('invalid Unicode text')
        return v
    def integer(v,minimum,maximum):
        if type(v) is not int or not minimum<=v<=maximum: fail('invalid integer')
        return v
    def unique_pairs(pairs):
        result={}
        for k,v in pairs:
            if k in result: fail('duplicate JSON key')
            result[k]=v
        return result
    if Path(path).stat().st_size > WORLD_TOTAL_LIMIT + 16*1024**2: fail('physical package size exceeds limit')
    if check: check()
    with zipfile.ZipFile(path,'r') as z:
        infos=z.infolist(); names=[i.filename for i in infos]
        if len(infos)>WORLD_MEMBER_LIMIT or len(names)!=len(set(names)) or 'manifest.json' not in names: fail('missing manifest, duplicate members or too many files')
        if sum(i.file_size for i in infos)>WORLD_TOTAL_LIMIT: fail('uncompressed size exceeds limit')
        for i in infos:
            if i.flag_bits&1 or i.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED) or (i.external_attr>>16)&0o170000==0o120000: fail('unsupported archive member')
            if i.filename!='manifest.json' and not re.fullmatch(r'assets/[0-9a-f]{64}\.png',i.filename): fail('unexpected member path')
            if i.file_size>(WORLD_MANIFEST_LIMIT if i.filename=='manifest.json' else WORLD_ASSET_LIMIT): fail('member too large')
        try:
            m=obj(json.loads(z.read('manifest.json').decode('utf-8'),object_pairs_hook=unique_pairs,parse_constant=lambda value: fail('non-finite JSON number')))
        except (RecursionError, UnicodeError, json.JSONDecodeError) as exc: raise ValueError('Invalid .solarworld: malformed manifest') from exc
        if m.get('format')!=WORLD_FORMAT or type(m.get('format_version')) is not int or m['format_version']!=WORLD_VERSION: fail('unsupported format/version')
        for k in ('title','author','edition'): string(m.get(k),1000)
        if not m['title'].strip() or not m['author'].strip() or not m['edition'].strip(): fail('missing publication metadata')
        assets=obj(m.get('assets')); entries=arr(m.get('entries'),5000); known=set()
        if set(names)!={'manifest.json'}|{'assets/'+h+'.png' for h in assets}: fail('asset inventory mismatch')
        for n,(h,a) in enumerate(assets.items()):
            if check: check()
            if progress: progress("Validating package",n,len(assets),f"Checking artwork {n+1} of {len(assets)}…")
            if not world_hash(h): fail('invalid asset identifier')
            obj(a)
            if not world_hash(a.get('sha256')): fail('invalid checksum')
            w=integer(a.get('width'),1,WORLD_PIXELS); height=integer(a.get('height'),1,WORLD_PIXELS)
            if w*height>WORLD_PIXELS: fail('image too large')
            info=z.getinfo('assets/'+h+'.png')
            if integer(a.get('bytes'),1,WORLD_ASSET_LIMIT)!=info.file_size: fail('asset size mismatch')
            if verify_images:
                raw=z.read(info)
                if hashlib.sha256(raw).hexdigest()!=a['sha256']: fail('asset checksum mismatch')
                with Image.open(io.BytesIO(raw)) as im:
                    if im.format!='PNG' or im.size!=(w,height) or getattr(im,'n_frames',1)!=1: fail('invalid image')
                    im.verify()
                with Image.open(io.BytesIO(raw)) as im: im.load()
            if progress: progress("Validating package",n+1,len(assets),f"Checked artwork {n+1} of {len(assets)}")
        if progress: progress("Checking lore and links",0,0,"Validating entry IDs, relationships, and timelines…")
        for e in entries:
            if check: check()
            obj(e); uid=e.get('id')
            if not world_uuid(uid) or uid in known: fail('duplicate or invalid entry identifier')
            known.add(uid)
            for k in ('kind','title','status','summary','appearance','body_html','external'): string(e.get(k),1000 if k in ('kind','title','status') else 2_000_000)
            if not e['title'].strip(): fail('empty entry title')
            for f in arr(e.get('fields'),1000): obj(f); string(f.get('name'),1000); string(f.get('value'))
            for h in arr(e.get('images'),WORLD_MEMBER_LIMIT):
                if not world_hash(h) or h not in assets: fail('missing gallery asset')
            if 'cover' not in e: fail('missing cover field')
            if e.get('cover') is not None and (not world_hash(e['cover']) or e['cover'] not in e['images']): fail('missing cover')
        if not world_uuid(m.get('universe')) or m['universe'] not in known: fail('missing universe root')
        root=next(e for e in entries if e['id']==m['universe'])
        if root['kind']!='Universe' or root['title']!=m['title']: fail('invalid universe root')
        asset_ids=set(assets)
        for e in entries:
            if check: check()
            e['body_html']=public_html(e['body_html'],known,asset_ids)
        for r in arr(m.get('relationships')):
            obj(r)
            if not world_uuid(r.get('source')) or not world_uuid(r.get('target')) or r['source'] not in known or r['target'] not in known: fail('invalid relationship')
            string(r.get('label'),1000)
        timeline_ids=set()
        for t in arr(m.get('timelines'),5000):
            obj(t); tid=t.get('id')
            if not world_uuid(tid) or tid in timeline_ids: fail('invalid timeline ID')
            timeline_ids.add(tid); string(t.get('title'),1000); event_ids=set()
            for event in arr(t.get('events'),5000):
                obj(event); eid=event.get('entry')
                if not world_uuid(eid) or eid not in known or eid in event_ids: fail('invalid timeline entry')
                event_ids.add(eid); string(event.get('era'),1000); string(event.get('date'),1000)
            for event in t['events']:
                p=event.get('prerequisite')
                if p is not None and (not world_uuid(p) or p not in event_ids): fail('invalid timeline prerequisite')
        if 'presentation' in m:
            m['presentation']=validate_presentation(m['presentation'],known,set(assets))
            if m['universe'] in m['presentation']['spoilers']: fail('universe root cannot be a spoiler')
        return m


def import_world_package(source,library,progress=None,check=None):
    """Copy then validate the exact retained bytes; never overwrite a different edition."""
    import shutil
    library=Path(library); library.mkdir(parents=True,exist_ok=True); source=Path(source)
    size=source.stat().st_size
    if size>WORLD_TOTAL_LIMIT+16*1024**2: raise ValueError('Package file exceeds import limit.')
    tmp=library/('.import-'+uuid.uuid4().hex+'.tmp')
    if progress: progress('Copying package',0,size,'Copying into the local universe library…')
    digest_builder=hashlib.sha256()
    try:
        with source.open('rb') as src,tmp.open('wb') as dst:
            copied=0
            while True:
                if check: check()
                chunk=src.read(1024*1024)
                if not chunk: break
                copied+=len(chunk)
                if copied>WORLD_TOTAL_LIMIT+16*1024**2: raise ValueError('Package file exceeds import limit.')
                dst.write(chunk); digest_builder.update(chunk)
                if progress: progress('Copying package',copied,size,'Copying package bytes…')
        manifest=read_world_package(tmp,progress=progress,check=check); digest=digest_builder.hexdigest(); dest=library/(digest+'.solarworld')
        if check: check()
        if progress: progress('Finalizing import',0,0,'Saving validated local copy…')
        if dest.is_symlink(): raise ValueError('Library destination is a linked file; existing files were not changed.')
        if dest.exists():
            if fingerprint(dest)==digest: return dest,manifest,False
            raise ValueError('A damaged local package already occupies this location. Remove or back up that copy before importing again.')
        os.replace(tmp,dest); return dest,manifest,True
    finally:
        if tmp.exists(): tmp.unlink()


def verified_asset_bytes(path,manifest,h):
    if h not in manifest['assets']: raise ValueError('Unknown illustration.')
    expected=manifest['assets'][h]
    with zipfile.ZipFile(path) as z:
        member=z.getinfo('assets/'+h+'.png')
        if member.file_size!=expected['bytes'] or member.file_size>WORLD_ASSET_LIMIT: raise ValueError('Image size mismatch.')
        raw=z.read(member)
    if hashlib.sha256(raw).hexdigest()!=expected['sha256']: raise ValueError('Image checksum mismatch.')
    import io
    with Image.open(io.BytesIO(raw)) as im:
        if im.format!='PNG' or im.size!=(expected['width'],expected['height']) or getattr(im,'n_frames',1)!=1: raise ValueError('Invalid PNG.')
    return raw


def visible_world(manifest, reveal=False):
    """Return a filtered reader view; the original validated package remains untouched."""
    if reveal: return manifest
    hidden=set(presentation_for(manifest)['spoilers'])-{manifest['universe']}
    if not hidden: return manifest
    visible=[e for e in manifest['entries'] if e['id'] not in hidden]; ids={e['id'] for e in visible}
    p=presentation_for(manifest); p['guide']=[uid for uid in p['guide'] if uid in ids]
    hashes={h for e in visible for h in e['images']}
    if p['cover']: hashes.add(p['cover'])
    assets={h:a for h,a in manifest['assets'].items() if h in hashes}
    entries=[dict(e,body_html=public_html(e['body_html'],ids,set(assets))) for e in visible]
    timelines=[]
    for t in manifest['timelines']:
        events=[e for e in t['events'] if e['entry'] in ids]; event_ids={e['entry'] for e in events}
        if events: timelines.append(dict(t,events=[dict(e,prerequisite=e['prerequisite'] if e['prerequisite'] in event_ids else None) for e in events]))
    return dict(manifest,entries=entries,assets=assets,presentation=p,timelines=timelines,relationships=[r for r in manifest['relationships'] if r['source'] in ids and r['target'] in ids])


def same_world(a,b):
    return a['universe']==b['universe'] and a['author'].strip().casefold()==b['author'].strip().casefold()


def merge_edition_state(manifest,target,source):
    ids={e['id'] for e in manifest['entries']}; result=dict(target)
    for k in ('visited','bookmarks','recent'):
        result[k]=list(dict.fromkeys(x for x in target.get(k,[])+source.get(k,[]) if x in ids))
    result['recent']=result['recent'][:200]
    result['last']=next((x for x in (target.get('last'),source.get('last')) if x in ids),None); result['updated']=time.time(); return result

