# SPDX-License-Identifier: GPL-3.0-only
"""Install the pinned, already-downloaded wheels into an isolated embedded runtime.
No package downloads, no executable installation hooks, and no global Python changes.
"""
import hashlib
import json
import shutil
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath


def install_wheel(wheel, runtime):
    root = runtime / 'Lib' / 'site-packages'
    root.mkdir(parents=True, exist_ok=True)
    schemes = {'purelib': root, 'platlib': root, 'scripts': runtime / 'Scripts',
               'headers': runtime / 'Include', 'data': runtime}
    with zipfile.ZipFile(wheel) as z:
        for member in z.infolist():
            parts = PurePosixPath(member.filename).parts
            if (not parts or member.filename.startswith('/') or '\\' in member.filename
                or any(p in ('.', '..') or ':' in p or p.endswith(('.', ' ')) for p in parts)
                or stat.S_ISLNK(member.external_attr >> 16)):
                raise ValueError(f'Unsafe wheel path: {member.filename}')
            if member.is_dir():
                continue
            target = root
            if parts[0].endswith('.data'):
                if len(parts) < 3 or parts[1] not in schemes:
                    raise ValueError(f'Unsupported wheel installation scheme: {member.filename}')
                target = schemes[parts[1]]
                parts = parts[2:]
            dest = target.joinpath(*parts)
            if not dest.resolve().is_relative_to(runtime.resolve()):
                raise ValueError('Wheel path escapes runtime')
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Do not overwrite runtime files or files provided by another wheel.
            with z.open(member) as source, dest.open('xb') as out:
                shutil.copyfileobj(source, out)


def main():
    runtime, downloads, lock_path = map(Path, sys.argv[1:])
    lock = json.loads(lock_path.read_text(encoding='utf-8'))
    for entry in lock['wheels']:
        wheel = downloads / entry['filename']
        with wheel.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != entry['sha256']:
            raise ValueError(f'Checksum mismatch: {wheel.name}')
        print(f'Installing {wheel.name}', flush=True)
        install_wheel(wheel, runtime)
    # The official embedded interpreter uses this file to isolate sys.path.
    # Include application modules and locally downloaded wheels only.
    (runtime / 'python313._pth').write_text('python313.zip\n.\nLib\\site-packages\n..\nimport site\n', encoding='ascii')

if __name__ == '__main__':
    main()
