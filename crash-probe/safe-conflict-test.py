"""Empirical protection test, on disposable volumes only."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

probe = str(Path(sys.argv[1]).resolve())
attempt = b'old-content-' * 699050
block = bytes(range(256)) * 4096
oldsha = hashlib.sha256(attempt).hexdigest()
originalsha = hashlib.sha256(block * 32).hexdigest()
env = dict(os.environ, QT_QPA_PLATFORM='offscreen', LANG='C.UTF-8', LANGUAGE='en')

def size_of(path):
    try: return path.stat().st_size
    except FileNotFoundError: return None

def digest(path):
    try: return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError: return None

def kill_group(pid, sig):
    try: os.killpg(pid, sig)
    except ProcessLookupError: pass

def scenario(mode):
    with tempfile.TemporaryDirectory(prefix='mirivue-guard-src-') as src_root, tempfile.TemporaryDirectory(prefix='mirivue-guard-dst-', dir='/dev/shm') as dst_root:
        source = Path(src_root) / 'source.bin'
        old = Path(dst_root) / 'destination.bin'
        renamed = Path(dst_root) / 'keep-both.bin'
        filler = Path(dst_root) / 'filler'
        assert source.parent.stat().st_dev != old.parent.stat().st_dev
        with source.open('wb') as stream:
            for _ in range(32): stream.write(block)
        old.write_bytes(attempt)
        assert os.statvfs(old.parent).f_blocks * os.statvfs(old.parent).f_frsize <= 128 * 1024 * 1024
        proc = subprocess.Popen(['dbus-run-session', '--', probe, mode, str(source), str(old), renamed.name],
                                env=env, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        injected = False
        try:
            if not mode.endswith('forbidden'):
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and proc.poll() is None:
                    size = size_of(renamed)
                    if size is not None and 131072 <= size < 16 * 1024 * 1024:
                        kill_group(proc.pid, signal.SIGSTOP)
                        time.sleep(.025)
                        n = size_of(renamed)
                        if n is not None and n < 16 * 1024 * 1024:
                            stats = os.statvfs(old.parent)
                            free = stats.f_bavail * stats.f_frsize
                            with filler.open('wb') as stream:
                                os.posix_fallocate(stream.fileno(), 0, free - 2 * 1024 * 1024)
                            injected = True
                        kill_group(proc.pid, signal.SIGCONT)
                        break
            stdout, stderr = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            kill_group(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate(timeout=10)
        finally:
            kill_group(proc.pid, signal.SIGKILL)
        print(stdout, stderr, flush=True)
        assert 'NATIVE_SAFE_CONFLICT_TITLE Remplacement désactivé' in stdout
        assert digest(old) == oldsha, 'existing destination was lost or modified'
        assert digest(source) == originalsha, 'failed/cancelled transfer damaged source'
        if mode.endswith('forbidden'):
            assert 'NATIVE_SAFE_CONFLICT_RESULT' in stdout and proc.returncode == 1
            assert not renamed.exists()
        else:
            assert injected, 'failed to inject capacity loss after new-name copy started'
            assert proc.returncode != 0
        print('SAFE_G3', json.dumps({'mode': mode, 'saturated_after_safe_rename': injected,
                                   'old_sha256': digest(old), 'source_sha256': digest(source),
                                   'new_size': size_of(renamed), 'exit': proc.returncode}), flush=True)

for mode in ('copy-forbidden', 'move-forbidden', 'copy-keep-both', 'move-keep-both'):
    scenario(mode)

# Actual native directory conflict: keep both preserves every existing child.
with tempfile.TemporaryDirectory(prefix='mirivue-guard-tree-src-') as src_root, tempfile.TemporaryDirectory(prefix='mirivue-guard-tree-dst-', dir='/dev/shm') as dst_root:
    src = Path(src_root) / 'tree'
    dst = Path(dst_root) / 'tree'
    src.mkdir(); dst.mkdir()
    (src / 'same.txt').write_text('new content')
    (dst / 'same.txt').write_text('old content')
    result = subprocess.run(['dbus-run-session', '--', probe, 'copy-keep-both', str(src), str(dst), 'tree-new'],
                            env=env, capture_output=True, text=True, timeout=15)
    print(result.stdout, result.stderr, flush=True)
    assert result.returncode == 0
    assert (dst / 'same.txt').read_text() == 'old content'
    assert (Path(dst_root) / 'tree-new' / 'same.txt').read_text() == 'new content'
    print('SAFE_G3_DIRECTORY_KEEP_BOTH_OK', flush=True)

# Ordinary native transfers and normal keep-both must succeed, not merely
# preserve old bytes on failure. The protected dialogue is exercised for
# both copy and move, in each case on distinct local filesystems.
for mode in ('copy-keep-both', 'move-keep-both'):
    for conflict in (False, True):
        with tempfile.TemporaryDirectory(prefix='mirivue-normal-src-') as src_root, tempfile.TemporaryDirectory(prefix='mirivue-normal-dst-', dir='/dev/shm') as dst_root:
            source = Path(src_root) / 'source.bin'
            target = Path(dst_root) / 'destination.bin'
            renamed = Path(dst_root) / 'keep-both.bin'
            source.write_bytes(block * 4)
            expected = digest(source)
            if conflict:
                target.write_bytes(attempt)
            result = subprocess.run(['dbus-run-session', '--', probe, mode, str(source), str(target), renamed.name],
                                    env=env, capture_output=True, text=True, timeout=15)
            print(result.stdout, result.stderr, flush=True)
            assert result.returncode == 0
            assert digest(renamed if conflict else target) == expected
            if conflict:
                assert digest(target) == oldsha
                assert 'NATIVE_SAFE_CONFLICT_TITLE' in result.stdout
            else:
                assert 'NATIVE_SAFE_CONFLICT_TITLE' not in result.stdout
                assert not renamed.exists()
            if mode.startswith('move'):
                assert not source.exists()
            else:
                assert digest(source) == expected
            print('SAFE_G3_NORMAL_SUCCESS', mode, 'conflict' if conflict else 'no-conflict', flush=True)
