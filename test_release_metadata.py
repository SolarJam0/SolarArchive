"""Check release metadata without compiling a platform-specific binary."""
import ast
import re
import unittest
from pathlib import Path
from archive_support import VERSION
from build_release import RC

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

if __name__ == '__main__':
    unittest.main()
