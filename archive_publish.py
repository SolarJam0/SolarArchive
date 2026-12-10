# SPDX-License-Identifier: GPL-3.0-only
"""Creator publication services, independent of Qt and runtime paths."""
from __future__ import annotations
import hashlib, json, os, re, uuid, zipfile
from pathlib import Path
from PIL import Image, ImageOps
from archive_lore import lore_gallery, timeline_rows
from archive_safeio import safe_export_destination
from solarworld import (WORLD_ASSET_LIMIT, WORLD_PIXELS, WORLD_FORMAT, WORLD_VERSION, WORLD_TOTAL_LIMIT, WORLD_MANIFEST_LIMIT, world_hash, public_html, validate_presentation, read_world_package)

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
    dest=safe_export_destination(db,destination); tmp=dest.with_name(dest.name+'.'+uuid.uuid4().hex+'.tmp')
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
        safe_export_destination(db,dest)
        os.replace(tmp,dest)
    finally:
        if tmp.exists(): tmp.unlink()
    return manifest

