"""Release identity and plain incident explanations stay consistent."""
import ast
from datetime import datetime
from email.utils import parsedate_to_datetime
import re
from pathlib import Path
import tomllib
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]

class TestReleaseIdentity(unittest.TestCase):
    def test_version_consistent_in_application_python_and_appstream(self):
        tree = ast.parse((ROOT/'mirivue/__init__.py').read_text())
        version = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                       and any(isinstance(t,ast.Name) and t.id=='__version__' for t in n.targets))
        python_version = tomllib.loads((ROOT/'pyproject.toml').read_text())['project']['version']
        self.assertEqual(version, '1.3.0')
        self.assertEqual(python_version, '1.3.0')
        for path in ('packaging/org.pdenams.Mirivue.Qt.metainfo.xml','packaging/mirivue-local.xml'):
            release = ET.parse(ROOT/path).find('.//release')
            self.assertEqual(release.attrib['version'], version, path)
            self.assertEqual(release.attrib['date'], '2026-12-31')
            self.assertEqual(release.attrib['type'], 'stable')

    def test_rpm_final_identity_uses_release_one(self):
        spec = (ROOT/'packaging/fedora/mirivue-kde.spec').read_text()
        self.assertIn('kf6-kio-devel >= 6.21', spec)
        self.assertIn('Version: 1.3.0', spec)
        self.assertIn('Release: 1%{?dist}', spec)
        self.assertIn('Mirivue-1.3.0-KDE.tar.gz', spec)
        self.assertTrue((ROOT/'debian/changelog').read_text().startswith('mirivue-kde (1.3.0-1)'))

    def test_final_release_history_is_ordered(self):
        for path in ('packaging/org.pdenams.Mirivue.Qt.metainfo.xml', 'packaging/mirivue-local.xml'):
            releases = ET.parse(ROOT/path).findall('.//release')
            versions = [tuple(map(int, item.attrib['version'].split('.'))) for item in releases]
            self.assertEqual(versions, sorted(versions, reverse=True), path)
            self.assertEqual(len(versions), len(set(versions)), path)
            dates = [item.attrib['date'] for item in releases]
            self.assertEqual(dates, sorted(dates, reverse=True), path)
        spec = (ROOT/'packaging/fedora/mirivue-kde.spec').read_text()
        dates = [datetime.strptime(date, '%a %b %d %Y') for date in
                 re.findall(r'^\* (\w{3} \w{3} \d{1,2} \d{4}) ', spec.split('%changelog')[1], re.M)]
        self.assertGreater(len(dates), 2)
        self.assertEqual(dates, sorted(dates, reverse=True))
        deb = (ROOT/'debian/changelog').read_text()
        dates = [parsedate_to_datetime(date) for date in re.findall(r'^ -- .*?  (.+)$', deb, re.M)]
        self.assertGreater(len(dates), 2)
        self.assertEqual(dates, sorted(dates, reverse=True))

    def test_media_read_failure_is_explained_without_claiming_a_crash(self):
        tree = ast.parse((ROOT/'mirivue/metadata.py').read_text())
        failed = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name=='failed')
        scope = {'Video': lambda *args,**kwargs:(args,kwargs), 'tr':lambda text:text}
        exec(compile(ast.Module(body=[failed],type_ignores=[]),'metadata.py','exec'),scope)
        args,_ = scope['failed'](Path('incomplete.mkv'),'EBML header parsing failed')
        detail = args[3]
        self.assertIn('incomplet', detail)
        self.assertIn('Aucun contenu n’a été modifié', detail)
        self.assertIn('EBML header parsing failed', detail)

if __name__=='__main__': unittest.main()
