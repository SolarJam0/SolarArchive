# SPDX-License-Identifier: GPL-3.0-only
"""Check release metadata without compiling a platform-specific binary."""
import ast
import re
import unittest
import tempfile
import hashlib
import importlib.metadata as metadata
import json
from unittest.mock import patch
from pathlib import Path
from archive_support import VERSION
from build_release import RC, copy_license_documents, collect_notices, LICENSE_DOCUMENTS

BASE = Path(__file__).resolve().parent


class ReleaseMetadataTests(unittest.TestCase):
    def test_release_metadata_matches(self):
        self.assertEqual(RC, VERSION)
        self.assertRegex(VERSION, r'^\d+\.\d+\.\d+-rc\d+$')
        installer = (BASE / 'SolarArchive.iss').read_text(encoding='utf-8')
        self.assertIn(f'AppVersion={VERSION}\n', installer)
        self.assertIn(f'OutputBaseFilename=SolarArchive-Setup-{VERSION}-x64\n', installer)
        resources = (BASE / 'windows-version.txt').read_text(encoding='utf-8')
        for key in ('FileVersion', 'ProductVersion'):
            self.assertIn(f"StringStruct('{key}','{VERSION}')", resources)
        numbers = tuple(map(int, re.findall(r'\d+', VERSION)))
        expected = '(' + ','.join(map(str, numbers)) + ')'
        self.assertIn('filevers=' + expected, resources)
        self.assertIn('prodvers=' + expected, resources)
        ast.parse(resources)

    def test_upgrade_identity_preserved(self):
        installer = (BASE / 'SolarArchive.iss').read_text(encoding='utf-8')
        self.assertIn('AppId={{B0D81BCC-9979-4551-B3D2-5B235AF239A1}', installer)
        self.assertIn(r'DefaultDirName={localappdata}\Programs\SolarArchive', installer)
        self.assertIn('Source: "installed.mode";', installer)
        self.assertNotIn('[InstallDelete]', installer)
        self.assertNotIn('[UninstallDelete]', installer)

    def test_license_documents_copied(self):
        with tempfile.TemporaryDirectory() as td:
            bundle=Path(td)
            copy_license_documents(bundle)
            self.assertIn('GNU GENERAL PUBLIC LICENSE',(bundle/'LICENSE').read_text(encoding='utf-8'))
            self.assertIn('Version 3, 29 June 2007',(bundle/'LICENSE').read_text(encoding='utf-8'))
            for name in (*LICENSE_DOCUMENTS,'docs/licensing.md'):
                self.assertEqual((bundle/name).read_bytes(),(BASE/name).read_bytes())

    def test_preliminary_build_records(self):
        with tempfile.TemporaryDirectory() as td:
            bundle=Path(td)
            (bundle/'payload.bin').write_bytes(b'example')
            copy_license_documents(bundle)
            with patch('build_release.metadata.distributions', return_value=[]), patch('build_release.metadata.distribution', side_effect=metadata.PackageNotFoundError), patch('build_release.shutil.which',return_value=None):
                collect_notices(bundle)
            folder=bundle/'third-party-notices'
            report=json.loads((folder/'build-environment.json').read_text(encoding='utf-8'))
            self.assertEqual(report['solararchive_version'],RC)
            manifest=(folder/'bundle-files.sha256').read_text(encoding='utf-8')
            self.assertIn(hashlib.sha256(b'example').hexdigest()+'  payload.bin',manifest)
            self.assertIn('  LICENSE',manifest)
            self.assertNotIn('  third-party-notices/bundle-files.sha256',manifest)

if __name__ == '__main__':
    unittest.main()
