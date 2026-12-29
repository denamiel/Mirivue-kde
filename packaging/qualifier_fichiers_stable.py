"""Validate real file operations on a disposable ext4 or NTFS3 mount."""
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import time

from PySide6.QtWidgets import QApplication
from mirivue.platform_services import services

root = Path(os.environ['MIRIVUE_FILESYSTEM_ROOT'])
assert root.is_mount(), 'a mounted image is required'
app = QApplication(['Mirivue-filesystem-validation'])
with tempfile.TemporaryDirectory(prefix='mirivue-fs-', dir=root) as folder:
    work = Path(folder)
    for key, name in [('HOME', 'home'), ('XDG_CONFIG_HOME', 'config'),
                      ('XDG_DATA_HOME', 'data'), ('XDG_STATE_HOME', 'state'),
                      ('XDG_CACHE_HOME', 'cache')]:
        (work / name).mkdir()
        os.environ[key] = str(work / name)
    (work / 'config/kiorc').write_text('[Confirmations]\nConfirmTrash=false\nConfirmDelete=false\n')
    source, target = work / 'source', work / 'target'
    source.mkdir()
    target.mkdir()
    payload = bytes(range(256)) * 4096
    (source / 'été 日本.bin').write_bytes(payload)
    (source / 'photo ').write_bytes(b'SPACE')
    (source / 'photo').write_bytes(b'OTHER')
    (source / 'link').symlink_to('été 日本.bin')

    def manifest(folder):
        return {str(p.relative_to(folder)): ('link', os.readlink(p)) if p.is_symlink()
                else ('directory',) if p.is_dir()
                else ('file', hashlib.sha256(p.read_bytes()).hexdigest())
                for p in folder.rglob('*')}

    expected = manifest(source)

    def request(command, paths, destination='', cancelled=None, outcome=None):
        return services._kio_service_request(command,
            sources=[p.as_uri() if isinstance(p, Path) else p for p in paths],
            destination=destination.as_uri() if isinstance(destination, Path) else destination,
            cancelled=cancelled, timeout=15, outcome=outcome)

    try:
        ok, error = request('copy', [source], target)
        assert ok, error
        assert manifest(source) == expected
        copied = target / 'source'
        assert manifest(copied) == expected
        moved = work / 'moved'
        moved.mkdir()
        # Decide expected policy from the actual mounted filesystem, not
        # the requested test label nor whether the operation happened to fail.
        def unescape_mount(value):
            return re.sub(rb'\\([0-7]{3})', lambda m: bytes([int(m[1], 8)]), value)
        mount_types = [
            line.split(b' - ', 1)[1].split()[0].decode('ascii')
            for line in Path('/proc/self/mountinfo').read_bytes().splitlines()
            if unescape_mount(line.split()[4]) == os.fsencode(root.resolve())
        ]
        assert len(mount_types) == 1, mount_types
        filesystem = mount_types[0]
        safe_copy_fuse = filesystem == 'fuseblk'
        outcome = {}
        ok, error = request('move', [copied], moved, outcome=outcome)
        if safe_copy_fuse:
            assert not ok and outcome.get('started') is False and outcome.get('requires_copy') is True, (error, outcome)
            assert manifest(copied) == expected
            assert not list(moved.iterdir())
            # The GUI offers this distinct request only on explicit consent.
            ok, error = request('copy', [copied], moved)
            assert ok, error
            assert manifest(copied) == expected
            print('REAL_NTFS3G_MOVE_REFUSED_SOURCE_PRESERVED_EXPLICIT_COPY_OK')
        else:
            assert ok, error
            assert not copied.exists()
        assert manifest(moved / 'source') == expected

        collision = moved / 'source/photo'
        collision.write_bytes(b'DESTINATION')
        started = time.monotonic()
        ok, error = request('copy', [source / 'photo'], moved / 'source',
                            cancelled=lambda: time.monotonic() - started > 0.8)
        assert not ok, 'collision unexpectedly accepted'
        assert collision.read_bytes() == b'DESTINATION'
        assert (source / 'photo').read_bytes() == b'OTHER'

        victim = source / 'photo '
        ok, error = request('trash', [victim])
        assert ok, error
        assert not victim.exists()
        assert (source / 'photo').read_bytes() == b'OTHER'
        listed = subprocess.run([services.tool_path('mirivue-kio-list'), 'trash:/'],
                                capture_output=True, text=True, timeout=15, check=True)
        entries = json.loads(listed.stdout.splitlines()[-1])['entries']
        uri = next(e['url'] for e in entries if e['name'] == 'photo ')
        ok, error = request('restore', [uri])
        assert ok, error
        assert victim.read_bytes() == b'SPACE'

        link = source / 'link'
        ok, error = request('trash', [link])
        assert ok, error
        assert not link.is_symlink()
        assert (source / 'été 日本.bin').read_bytes() == payload
        print(json.dumps(dict(filesystem=os.environ['MIRIVUE_FILESYSTEM_TYPE'],
                             copy=True, move=not safe_copy_fuse, safe_copy_fuse=safe_copy_fuse,
                             actual_filesystem=filesystem, conflict_cancel=True, trash_restore=True,
                             exact_name=True, symlink_target_preserved=True)))
    finally:
        services.shutdown_kio_service()
