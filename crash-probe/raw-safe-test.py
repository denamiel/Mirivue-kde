"""Actual native Mirivue safe-paste entrypoint, deterministic race before publish."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

probe = str(Path(sys.argv[1]).resolve())
env = dict(os.environ, QT_QPA_PLATFORM='offscreen', LANG='C.UTF-8', LANGUAGE='en')
old = b'external-file-must-survive'
new = 'Été 日本 — Mirivue'.encode('utf-8')
cases = [(mode, base) for base in ('/dev/shm', tempfile.gettempdir())
         for mode in ('text', 'image', 'existing', 'race-cancel', 'race-rename')]
cases.append(('text-history', str(Path.home())))
for mode, base in cases:
    with tempfile.TemporaryDirectory(prefix='mirivue-safe-raw-', dir=base) as root:
        path = Path(root)
        result = subprocess.run(['dbus-run-session', '--', probe, mode, root], env=env,
                                capture_output=True, text=True, timeout=20)
        print(result.stdout, result.stderr, flush=True)
        assert result.returncode == 0, (mode, result.returncode)
        assert not any(item.name.startswith('.mirivue-presse-papiers-') for item in path.iterdir()), list(path.iterdir())
        if mode == 'image':
            assert (path / 'image.png').read_bytes().startswith(bytes.fromhex('89504e470d0a1a0a'))
        elif mode in ('text', 'text-history'):
            assert (path / 'same.txt').read_bytes() == new
        else:
            assert (path / 'same.txt').read_bytes() == old
            if mode != 'existing':
                assert 'RACE_INJECTED_BEFORE_ATOMIC_PUBLICATION' in result.stdout
            if mode != 'race-cancel':
                assert (path / 'keep-both.txt').read_bytes() == new
            else:
                assert not (path / 'keep-both.txt').exists()
        print('SAFE_RAW_OK', mode, base, flush=True)
