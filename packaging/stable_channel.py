"""Both automatic publication jobs require a consistent stable checkout."""
import ast
from pathlib import Path
import re
import tomllib
import xml.etree.ElementTree as ET


def stable_version(root):
    root = Path(root)
    tree = ast.parse((root / 'mirivue/__init__.py').read_text())
    version = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == '__version__' for t in n.targets))
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        return None
    if tomllib.loads((root / 'pyproject.toml').read_text())['project']['version'] != version:
        return None
    for name in ('mirivue-local.xml', 'org.pdenams.Mirivue.Qt.metainfo.xml'):
        document = ET.parse(root / 'packaging' / name).getroot()
        components = [document] if document.tag == 'component' else document.findall('component')
        matches = [component for component in components
                   if component.findtext('id') == 'org.pdenams.Mirivue.Qt']
        first = matches[0].find('releases/release') if len(matches) == 1 else None
        if first is None or first.get('version') != version or first.get('type') != 'stable':
            return None
    spec = (root / 'packaging/fedora/mirivue-kde.spec').read_text()
    if not re.search(r'^Version:[ \t]+' + re.escape(version) + r'$', spec, re.M):
        return None
    if not re.search(r'^Release:[ \t]+[1-9]\d*(?:\.\d+)*(?:%\{\?dist\})?$', spec, re.M):
        return None
    return version
