# SPDX-License-Identifier: GPL-3.0-only
"""Build a clean Windows x64 release locally. Never package the creator's data."""
import argparse, hashlib, importlib.metadata as metadata, json, os, platform, shutil, struct, subprocess, sys, tempfile
from datetime import datetime
from pathlib import Path

BASE=Path(__file__).resolve().parent
from archive_support import VERSION as RC


def find_iscc(explicit=None):
    if explicit:
        p=Path(explicit); return str(p) if p.is_file() else None
    exe=shutil.which('ISCC.exe')
    if exe: return exe
    for variable in ('ProgramFiles(x86)','ProgramFiles','LOCALAPPDATA'):
        root=os.environ.get(variable)
        if not root: continue
        for suffix in ('Inno Setup 6/ISCC.exe','Programs/Inno Setup 6/ISCC.exe','Inno Setup 7/ISCC.exe','Programs/Inno Setup 7/ISCC.exe'):
            p=Path(root)/suffix
            if p.is_file(): return str(p)
    return None


LICENSE_DOCUMENTS = ('LICENSE', 'COPYRIGHT.md', 'CONTENT_RIGHTS.md', 'THIRD_PARTY_NOTICES.md')


def file_sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def copy_license_documents(bundle):
    for name in LICENSE_DOCUMENTS:
        shutil.copy2(BASE/name, bundle/name)
    (bundle/'docs').mkdir(exist_ok=True)
    shutil.copy2(BASE/'docs/licensing.md', bundle/'docs/licensing.md')


def collect_notices(out, iscc=None):
    # Preliminary evidence, not a complete list of shipped components.
    folder=out/'third-party-notices'; folder.mkdir()
    lines=[]
    names=('PySide6','PySide6_Essentials','PySide6_Addons','PySide6_WebEngine','PySide6_Pdf','shiboken6','Pillow','watchdog','pyinstaller','pyinstaller-hooks-contrib')
    for name in names:
        try: d=metadata.distribution(name)
        except metadata.PackageNotFoundError: continue
        lines.append(f'{name} {d.version}\n{d.metadata.get("License-Expression",d.metadata.get("License","See upstream license"))}\n{d.metadata.get("Home-page","")}')
        count=0
        for f in d.files or []:
            parts=[x.lower() for x in f.parts]; leaf=f.name.lower()
            if not parts or any(x in ('..','.') for x in f.parts) or f.is_absolute(): continue
            if not ('licenses' in parts or leaf.startswith(('license','copying','notice','authors','copyright','thirdparty','third-party'))): continue
            src=d.locate_file(f)
            if src.is_file():
                dest=folder/'packages'/name/Path(*f.parts); dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dest); count+=1
        lines.append(f'Collected files: {count}; verify completeness against exact upstream version.')
    for name in ('LICENSE.txt','LICENSE','COPYING'):
        src=Path(sys.base_prefix)/name
        if src.is_file():
            dest=folder/'Python'/name; dest.parent.mkdir(exist_ok=True); shutil.copy2(src,dest)
    if iscc:
        for src in Path(iscc).parent.iterdir():
            if src.is_file() and src.name.lower().startswith(('license','copying','notice')):
                dest=folder/'InnoSetup'/src.name; dest.parent.mkdir(exist_ok=True); shutil.copy2(src,dest)
    git=shutil.which('git'); commit=None; clean=None
    if git:
        try:
            commit=subprocess.check_output([git,'rev-parse','HEAD'],cwd=BASE,text=True,stderr=subprocess.DEVNULL).strip()
            clean=not subprocess.check_output([git,'status','--porcelain'],cwd=BASE,text=True,stderr=subprocess.DEVNULL).strip()
        except (OSError, subprocess.CalledProcessError): pass
    report={
        'solararchive_version': RC, 'source_commit': commit, 'clean_checkout': clean,
        'python': platform.python_version(), 'architecture': platform.machine(), 'platform': sys.platform,
        'installed_python_distributions': sorted([{'name':d.metadata.get('Name','Unknown'),'version':d.version} for d in metadata.distributions()],key=lambda x:(x['name'].lower(),x['version'])),
        'inno_setup_compiler_sha256':file_sha256(Path(iscc)) if iscc else None,
        'note':'Installed distributions are not an actual bundled SBOM. Record exact installer version and verify embedded/transitive components separately. If source_commit is null, record it manually.'}
    (folder/'build-environment.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    (folder/'inventory.txt').write_text('\n\n'.join(lines)+'\n\nNot exhaustive. Complete docs/licensing.md before distribution.\n',encoding='utf-8')
    # Hash bundle payload (excluding only this self-referential manifest).
    manifest=folder/'bundle-files.sha256'
    files=sorted(p for p in out.rglob('*') if p.is_file() and p!=manifest)
    manifest.write_text(''.join(f'{file_sha256(p)}  {p.relative_to(out).as_posix()}\n' for p in files),encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--iscc'); parser.add_argument('--portable-only',action='store_true'); args=parser.parse_args()
    if sys.platform!='win32' or struct.calcsize('P')!=8: raise SystemExit('Run on 64-bit Windows with 64-bit Python.')
    iscc=find_iscc(args.iscc)
    if not args.portable_only and not iscc: print('Inno Setup compiler not found. Building portable edition only. Install Inno Setup and rerun to create installer.',flush=True)
    release=BASE/'release'/datetime.now().strftime('%Y%m%d-%H%M%S-%f'); release.mkdir(parents=True)
    print('Release output:',release,flush=True)
    with tempfile.TemporaryDirectory(prefix='solar-build-') as temp:
        temp=Path(temp)
        cmd=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir','--windowed','--noupx','--name','SolarArchive','--icon',str(BASE/'assets/solararchive.ico'),'--version-file',str(BASE/'windows-version.txt'),'--add-data',str(BASE/'assets')+':assets','--hidden-import','watchdog.observers.read_directory_changes','--distpath',str(temp/'dist'),'--workpath',str(temp/'work'),'--specpath',str(temp)]
        for pkg in ('PySide6','Pillow','watchdog'): cmd+=['--copy-metadata',pkg]
        cmd.append(str(BASE/'main.py')); subprocess.run(cmd,cwd=BASE,check=True)
        bundle=release/'SolarArchive'; shutil.copytree(temp/'dist/SolarArchive',bundle)
    for name in ('sample-world.solarworld','solarworld-format.md','README-v1.0.txt'): shutil.copy2(BASE/name,bundle/name)
    copy_license_documents(bundle)
    collect_notices(bundle, iscc if not args.portable_only else None)
    # The public bundle contains only the freezer output and explicitly selected resources.
    if any((bundle/name).exists() for name in ('archive_data','exports','installed.mode','personal-legacy-aliases.json','.venv')): raise RuntimeError('Unexpected user data or installed marker in portable bundle')
    zip_path=shutil.make_archive(str(release/f'SolarArchive-Portable-{RC}-x64'),'zip',root_dir=release,base_dir='SolarArchive')
    print('Portable archive:',zip_path,flush=True)
    if iscc and not args.portable_only:
        subprocess.run([iscc,'/DBUNDLE='+str(bundle),'/DRELEASE='+str(release),str(BASE/'SolarArchive.iss')],cwd=BASE,check=True)
        print('Installer:',release/f'SolarArchive-Setup-{RC}-x64.exe',flush=True)
    artifacts=sorted(p for p in release.iterdir() if p.is_file() and p.suffix.lower() in ('.exe','.zip'))
    (release/'SHA256SUMS.txt').write_text(''.join(f'{file_sha256(p)}  {p.name}\n' for p in artifacts),encoding='utf-8')
    print('Finished. Test both editions and complete licensing review before distributing.',flush=True)

if __name__=='__main__': main()
