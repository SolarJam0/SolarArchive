# SPDX-License-Identifier: GPL-3.0-only
import csv
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from build_release import (check_lean_bundle, check_release_environment, write_native_inventory,
                           write_source_candidates, write_application_source, SOURCE_FILES, BASE, RC)
import importlib.metadata as metadata

class DistributionTests(unittest.TestCase):
    def test_lean_bundle_requires_core_and_rejects_optional_qt(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ('Qt6Core.dll','Qt6Gui.dll','Qt6Widgets.dll','qwindows.dll'):
                (root/name).touch()
            check_lean_bundle(root)
            for name in ('Qt6Pdf.dll','qpdf.dll','qtvirtualkeyboardplugin.dll','Qt6WebEngineCore.dll'):
                path = root/name; path.touch()
                with self.assertRaisesRegex(RuntimeError, 'Unexpected Qt components'): check_lean_bundle(root)
                path.unlink()
            (root/'qwindows.dll').unlink()
            with self.assertRaisesRegex(RuntimeError, 'Missing required'): check_lean_bundle(root)

    def test_native_inventory_records_actual_files(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); (root/'sample.DLL').write_bytes(b'abc'); (root/'other.txt').touch()
            write_native_inventory(root,root)
            with (root/'native-components.tsv').open(encoding='utf-8',newline='') as f: rows=list(csv.DictReader(f,delimiter='\t'))
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['relative_path'],'sample.DLL')
            self.assertEqual(rows[0]['bytes'],'3')
            self.assertEqual(rows[0]['sha256'],'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')

    def test_source_candidates_are_versioned_and_unverified(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            write_source_candidates(root,{'installed_python_distributions':[{'name':'PySide6_Essentials','version':'6.12.1'}], 'python':'3.13.17','source_commit':'abc'})
            report=json.loads((root/'source-candidates.json').read_text())
            self.assertIn('UNVERIFIED',report['status'])
            self.assertIn('qt-everywhere-src-6.12.1.tar.xz',report['candidates'][0]['url'])
            self.assertIn('pyside-setup-everywhere-src-6.12.1.tar.xz',report['candidates'][1]['url'])

    def test_source_snapshot_is_explicit_and_complete_for_application(self):
        with tempfile.TemporaryDirectory() as td:
            path=write_application_source(Path(td))
            with zipfile.ZipFile(path) as z:
                self.assertIsNone(z.testzip())
                self.assertEqual(set(z.namelist()),{'SolarArchive/'+n for n in SOURCE_FILES})
                self.assertEqual(z.read('SolarArchive/main.py'),(BASE/'main.py').read_bytes())
                self.assertFalse(any('archive_data/' in n or 'personal-legacy-aliases' in n for n in z.namelist()))

    def test_environment_rejects_optional_qt_and_version_drift(self):
        pins=dict(line.split('==') for line in (BASE/'requirements-release.txt').read_text().splitlines() if line and not line.startswith('#'))
        def get(name):
            if name in pins: return pins[name]
            raise metadata.PackageNotFoundError(name)
        with patch('build_release.metadata.version',side_effect=get): check_release_environment()
        with patch('build_release.metadata.version',return_value='6.12.1'):
            with self.assertRaisesRegex(RuntimeError,'fresh'): check_release_environment()
        pins['Pillow']='0.0'
        with patch('build_release.metadata.version',side_effect=get):
            with self.assertRaisesRegex(RuntimeError,'Pillow'): check_release_environment()

if __name__=='__main__': unittest.main()
