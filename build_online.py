# SPDX-License-Identifier: GPL-3.0-only
"""Build source-only Windows online setup artifacts; never bundle downloaded runtimes."""
import argparse
import hashlib
import shutil
import subprocess
import zipfile
from datetime import datetime
from pathlib import Path
from build_release import SOURCE_FILES, find_iscc

BASE = Path(__file__).resolve().parent
EXTRA = ('build_online.py', 'test_online.py', 'docs/online-setup.md',
         'online/runtime-lock.json', 'online/install_runtime.py',
         'online/Setup Runtime.ps1', 'online/Launch SolarArchive.cmd', 'online/SolarArchiveOnline.iss')
FLAT = ('runtime-lock.json', 'install_runtime.py', 'Setup Runtime.ps1', 'Launch SolarArchive.cmd')


def stage_source(root, target):
    for name in (*SOURCE_FILES, *EXTRA):
        source = root / name
        if not source.is_file() or source.resolve() != source.absolute():
            raise ValueError(f'Missing or redirected source: {name}')
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
    for name in FLAT:
        shutil.copy2(root / 'online' / name, target / name)
    # All source and setup scripts are present. No user data or binary payloads.
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--iscc')
    parser.add_argument('--zip-only', action='store_true')
    args = parser.parse_args()
    compiler = None if args.zip_only else find_iscc(args.iscc)
    if not args.zip_only and not compiler:
        parser.error('Inno Setup not found. Use --iscc PATH or --zip-only.')
    output = BASE / 'release' / ('online-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    output.mkdir(parents=True)
    bundle = stage_source(BASE, output / 'SolarArchive')
    if compiler:
        # Preserve the compiler's unmodified license notice in the shipped payload.
        path = Path(compiler).parent / 'license.txt'
        if not path.is_file():
            raise RuntimeError('Inno Setup license.txt not found; verify compiler terms before packaging.')
        shutil.copy2(path, bundle / 'INNO-SETUP-LICENSE.txt')
    zip_path = output / 'SolarArchive-Portable-Online-1.0.0-rc3-x64.zip'
    with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for p in sorted(bundle.rglob('*')):
            if p.is_file():
                z.write(p, 'SolarArchive/' + p.relative_to(bundle).as_posix())
    if compiler:
        subprocess.run([compiler, '/DBUNDLE='+str(bundle), '/DRELEASE='+str(output), str(BASE/'online/SolarArchiveOnline.iss')], check=True, cwd=BASE)
    with (output / 'SHA256SUMS.txt').open('w', encoding='utf-8') as out:
        for p in sorted(output.iterdir()):
            if p.is_file() and p.suffix.lower() in ('.zip', '.exe'):
                with p.open('rb') as stream:
                    out.write(f'{hashlib.file_digest(stream, "sha256").hexdigest()}  {p.name}\n')
    print('Online setup candidates (Windows testing required):', output)

if __name__ == '__main__':
    main()
