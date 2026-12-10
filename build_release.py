"""Build a clean Windows x64 release locally. Never package the creator's data."""
import argparse, importlib.metadata as metadata, os, shutil, struct, subprocess, sys, tempfile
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


def collect_notices(out):
    # Collect notices available in Python package metadata, not a full legal review.
    folder=out/'third-party-notices'; folder.mkdir()
    lines=[]
    for name in ('PySide6','PySide6_Essentials','PySide6_Addons','PySide6_WebEngine','PySide6_Pdf','shiboken6','Pillow','watchdog','pyinstaller','pyinstaller-hooks-contrib'):
        try: d=metadata.distribution(name)
        except metadata.PackageNotFoundError: continue
        lines.append(f'{name} {d.version}\n{d.metadata.get("License-Expression",d.metadata.get("License","See upstream license"))}\n{d.metadata.get("Home-page","")}')
        for f in d.files or []:
            parts=[x.lower() for x in f.parts]; leaf=f.name.lower()
            if not (('licenses' in parts and any(x.endswith('.dist-info') for x in parts)) or (any(x.endswith('.dist-info') for x in parts) and leaf.startswith(('license','copying','notice','authors')))): continue
            src=d.locate_file(f)
            if src.is_file():
                dest=folder/name/Path(*f.parts[-2:]); dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dest)
    (folder/'inventory.txt').write_text('\n\n'.join(lines)+'\n\nNot exhaustive. Review upstream Qt/PySide, Python, Pillow, watchdog and PyInstaller license obligations before public redistribution.\n',encoding='utf-8')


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
    collect_notices(bundle)
    # The public bundle contains only the freezer output and explicitly selected resources.
    if any((bundle/name).exists() for name in ('archive_data','exports','installed.mode','personal-legacy-aliases.json','.venv')): raise RuntimeError('Unexpected user data or installed marker in portable bundle')
    zip_path=shutil.make_archive(str(release/f'SolarArchive-Portable-{RC}-x64'),'zip',root_dir=release,base_dir='SolarArchive')
    print('Portable archive:',zip_path,flush=True)
    if iscc and not args.portable_only:
        subprocess.run([iscc,'/DBUNDLE='+str(bundle),'/DRELEASE='+str(release),str(BASE/'SolarArchive.iss')],cwd=BASE,check=True)
        print('Installer:',release/f'SolarArchive-Setup-{RC}-x64.exe',flush=True)
    print('Finished. Test the portable ZIP and installer before distributing.',flush=True)

if __name__=='__main__': main()
