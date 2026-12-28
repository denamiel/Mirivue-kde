"""Empirical crash observations on two private volumes, using native KIO."""
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time

probe = str(Path(sys.argv[1]).resolve())
service = str(Path(sys.argv[2]).resolve())
size = 48 * 1024 * 1024
old = b'original-destination-must-not-disappear\n' * 64
block = bytes(range(256)) * 4096
expected = hashlib.sha256(block * (size // len(block))).hexdigest()

def content(path):
    if not path.exists():
        return {'size': None, 'sha': None}
    s = path.stat().st_size
    return {'size': s, 'sha': hashlib.sha256(path.read_bytes()).hexdigest()}

def group_kill(pid, sig):
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        pass

def size_of(path):
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return None

def fixture(mode, i):
    with tempfile.TemporaryDirectory(prefix='mirivue-probe-', dir='/dev/shm') as src_root, tempfile.TemporaryDirectory(prefix='mirivue-probe-') as dst_root:
        src = Path(src_root) / 'source.bin'
        dst = Path(dst_root) / 'destination.bin'
        part = Path(str(dst) + '.part')
        assert src.parent.stat().st_dev != dst.parent.stat().st_dev
        with src.open('wb') as f:
            for _ in range(size // len(block)):
                f.write(block)
        if mode.endswith('-overwrite'):
            dst.write_bytes(old)
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        # For G2 exercise the actual Mirivue service protocol. For overwrite,
        # explicit native KIO Overwrite selects the same copy/move engine
        # without an interactive dialog; this is not a GUI conflict test.
        fds = []
        if mode == 'move':
            incoming, outgoing = Path(dst_root) / 'in', Path(dst_root) / 'out'
            for fifo in (incoming, outgoing):
                os.mkfifo(fifo, 0o600)
                fds.append(os.open(fifo, os.O_RDWR | os.O_NONBLOCK))
            command = [service, '--service', str(incoming), str(outgoing)]
        else:
            command = [probe, mode, str(src), str(dst)]
        # A separate POSIX session prevents signaling outside this test.
        proc = subprocess.Popen(['dbus-run-session', '--', *command],
                                start_new_session=True, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if fds:
            request = {'command': 'moveas', 'id': 'probe', 'sources': [src.as_uri()], 'destination': dst.as_uri()}
            os.write(fds[0], (json.dumps(request) + '\n').encode())
        captured = False
        state = {}
        deadline = time.monotonic() + 15
        try:
            while time.monotonic() < deadline and proc.poll() is None:
                a, b = size_of(dst), size_of(part)
                # Observe *real* bytes written, never stop on a completed file.
                visible = a is not None and 131072 <= a < size
                staged = b is not None and 131072 <= b < size
                if visible or staged:
                    group_kill(proc.pid, signal.SIGSTOP)
                    time.sleep(.025)
                    before = (size_of(dst), size_of(part), size_of(src))
                    time.sleep(.05)
                    after = (size_of(dst), size_of(part), size_of(src))
                    stable = before == after
                    captured = stable and ((after[0] is not None and 131072 <= after[0] < size)
                                           or (after[1] is not None and 131072 <= after[1] < size))
                    state = {'observed': [a, b], 'stopped': list(after), 'stable': stable}
                    group_kill(proc.pid, signal.SIGKILL)
                    break
            if proc.poll() is None:
                group_kill(proc.pid, signal.SIGKILL)
            proc.communicate(timeout=10)
        finally:
            group_kill(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
            for fd in fds:
                os.close(fd)
        time.sleep(.10)
        source, destination, partial = content(src), content(dst), content(part)
        print(json.dumps({'mode': mode, 'iteration': i, 'captured_mid_transfer': captured,
                          **state, 'source': source, 'destination': destination,
                          'part': partial, 'expected': expected, 'old': hashlib.sha256(old).hexdigest(),
                          'process_return': proc.returncode}), flush=True)
        return captured

for mode in ('move', 'copy-overwrite', 'move-overwrite'):
    captured = sum(fixture(mode, i) for i in range(3))
    print(f'{mode}: {captured}/3 real captures', flush=True)

# A second relevant failure is a replacement on a volume that runs out of
# capacity. Only exhaust the bounded, private /dev/shm of this CI container.
def disk_full(mode):
    with tempfile.TemporaryDirectory(prefix='mirivue-full-src-') as src_root, tempfile.TemporaryDirectory(prefix='mirivue-full-dst-', dir='/dev/shm') as dst_root:
        src = Path(src_root) / 'source.bin'
        dst = Path(dst_root) / 'destination.bin'
        filler = Path(dst_root) / 'filler'
        assert src.parent.stat().st_dev != dst.parent.stat().st_dev
        with src.open('wb') as f:
            for _ in range(32):
                f.write(block)
        original = b'old-content-' * 699050
        dst.write_bytes(original)
        stats = os.statvfs(dst.parent)
        total = stats.f_blocks * stats.f_frsize
        assert total <= 128 * 1024 * 1024, 'only a small private test tmpfs'
        free = stats.f_bavail * stats.f_frsize
        with filler.open('wb') as f:
            os.posix_fallocate(f.fileno(), 0, free - 3 * 1024 * 1024)
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        proc = subprocess.Popen(['dbus-run-session', '--', probe, mode, str(src), str(dst)],
                                start_new_session=True, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            _, err = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            group_kill(proc.pid, signal.SIGKILL)
            _, err = proc.communicate(timeout=10)
        finally:
            group_kill(proc.pid, signal.SIGKILL)
        print(json.dumps({'mode': f'{mode}-diskfull', 'capacity': total, 'process_return': proc.returncode,
                          'source': content(src), 'destination': content(dst), 'part': content(Path(str(dst) + '.part')),
                          'expected': hashlib.sha256(block * 32).hexdigest(),
                          'old': hashlib.sha256(original).hexdigest(),
                          'stderr': err.decode(errors='replace')[-1000:]}), flush=True)

disk_full('copy-overwrite')
disk_full('move-overwrite')

def fills_after_copy_began(mode):
    with tempfile.TemporaryDirectory(prefix='mirivue-midfull-src-') as src_root, tempfile.TemporaryDirectory(prefix='mirivue-midfull-dst-', dir='/dev/shm') as dst_root:
        src = Path(src_root) / 'source.bin'
        dst = Path(dst_root) / 'destination.bin'
        part = Path(str(dst) + '.part')
        filler = Path(dst_root) / 'filler'
        assert src.parent.stat().st_dev != dst.parent.stat().st_dev
        with src.open('wb') as f:
            for _ in range(32):
                f.write(block)
        original = b'old-content-' * 699050
        dst.write_bytes(original)
        stats = os.statvfs(dst.parent)
        total = stats.f_blocks * stats.f_frsize
        assert total <= 128 * 1024 * 1024
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        proc = subprocess.Popen(['dbus-run-session', '--', probe, mode, str(src), str(dst)],
                                start_new_session=True, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        injected = False
        deadline = time.monotonic() + 10
        try:
            while time.monotonic() < deadline and proc.poll() is None:
                n = size_of(part)
                if n is not None and 131072 <= n < 16 * 1024 * 1024:
                    group_kill(proc.pid, signal.SIGSTOP)
                    time.sleep(.025)
                    stopped_size = size_of(part)
                    if stopped_size is not None and stopped_size < 16 * 1024 * 1024:
                        stats = os.statvfs(dst.parent)
                        free = stats.f_bavail * stats.f_frsize
                        with filler.open('wb') as f:
                            os.posix_fallocate(f.fileno(), 0, free - 2 * 1024 * 1024)
                        injected = True
                    group_kill(proc.pid, signal.SIGCONT)
                    break
            _, err = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            group_kill(proc.pid, signal.SIGKILL)
            _, err = proc.communicate(timeout=10)
        finally:
            group_kill(proc.pid, signal.SIGKILL)
        print(json.dumps({'mode': f'{mode}-midcopy-diskfull', 'injected_after_copy_began': injected,
                          'capacity': total, 'process_return': proc.returncode,
                          'source': content(src), 'destination': content(dst), 'part': content(part),
                          'expected': hashlib.sha256(block * 32).hexdigest(),
                          'old': hashlib.sha256(original).hexdigest(),
                          'stderr': err.decode(errors='replace')[-1000:]}), flush=True)

fills_after_copy_began('copy-overwrite')
fills_after_copy_began('move-overwrite')
