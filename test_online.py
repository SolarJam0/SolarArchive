# SPDX-License-Identifier: GPL-3.0-only
import json, tempfile, unittest, zipfile
from pathlib import Path
from build_online import BASE, stage_source
from online.install_runtime import install_wheel

class OnlineTests(unittest.TestCase):
    def test_source_payload(self):
        with tempfile.TemporaryDirectory() as t:
            root = stage_source(BASE, Path(t) / 'SolarArchive')
            for name in ('main.py','LICENSE','CONTENT_RIGHTS.md','Launch SolarArchive.cmd','Setup Runtime.ps1','runtime-lock.json','install_runtime.py','online/SolarArchiveOnline.iss'):
                self.assertTrue((root/name).is_file(), name)
            self.assertFalse((root/'archive_data').exists())
            self.assertFalse((root/'runtime').exists())
            self.assertFalse(any(p.suffix.lower() in ('.dll','.exe','.pyd','.whl') for p in root.rglob('*')))
    def test_locked_downloads(self):
        lock=json.loads((BASE/'online/runtime-lock.json').read_text())
        self.assertEqual(lock['python']['version'],'3.13.17')
        self.assertEqual(len(lock['wheels']),4)
        for x in [lock['python'],*lock['wheels']]:
            self.assertRegex(x['sha256'],r'^[0-9a-f]{64}$')
            self.assertIn('amd64',x['filename'])
    def test_wheel_install(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t); wheel=p/'fake.whl'; runtime=p/'runtime'
            with zipfile.ZipFile(wheel,'w') as z:
                z.writestr('demo/__init__.py','x=1')
                z.writestr('demo-1.dist-info/LICENSE','test notice')
                z.writestr('demo-1.data/purelib/demo/extra.py','x=2')
            install_wheel(wheel,runtime)
            self.assertTrue((runtime/'Lib/site-packages/demo/extra.py').is_file())
            self.assertTrue((runtime/'Lib/site-packages/demo-1.dist-info/LICENSE').is_file())
            with self.assertRaises(FileExistsError): install_wheel(wheel,runtime)
    def test_wheel_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t); wheel=p/'fake.whl'
            with zipfile.ZipFile(wheel,'w') as z: z.writestr('../escape.txt','bad')
            with self.assertRaises(ValueError): install_wheel(wheel,p/'runtime')
            self.assertFalse((p/'escape.txt').exists())

if __name__=='__main__': unittest.main()
