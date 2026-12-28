"""Actual native raw clipboard paste on a private destination volume."""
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
size = 32 * 1024 * 1024
newsha = hashlib.sha256(b'x' * size).hexdigest()
old = b'old-content-' * 699050
oldsha = hashlib.sha256(old).hexdigest()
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
    with tempfile.TemporaryDirectory(prefix='mirivue-raw-dst-', dir='/dev/shm') as dst_root:
        target = Path(dst_root) / 'same.txt'
        part = Path(str(target) + '.part')
        filler = Path(dst_root) / 'filler'
        assert os.statvfs(target.parent).f_blocks * os.statvfs(target.parent).f_frsize <= 128 * 1024 * 1024
        if mode == 'existing':
            target.write_bytes(old)
        proc = subprocess.Popen(['dbus-run-session', '--', probe, mode, dst_root],
                                env=env, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        injected = False
        try:
            until = time.monotonic() + 10
            while proc.poll() is None and time.monotonic() < until:
                n = size_of(part)
                if n is not None and 131072 <= n < 16 * 1024 * 1024:
                    kill_group(proc.pid, signal.SIGSTOP)
                    time.sleep(.025)
                    before = size_of(part)
                    time.sleep(.025)
                    after = size_of(part)
                    if before == after and after is not None and after < 16 * 1024 * 1024:
                        if mode == 'existing':
                            stats = os.statvfs(target.parent)
                            free = stats.f_bavail * stats.f_frsize
                            with filler.open('wb') as stream:
                                os.posix_fallocate(stream.fileno(), 0, free - 2 * 1024 * 1024)
                        else:
                            assert not target.exists(), 'native paste had not started from an absent destination'
                            target.write_bytes(old)  # external creator after native stat/PUT start
                        injected = True
                    kill_group(proc.pid, signal.SIGCONT)
                    break
            stdout, stderr = proc.communicate(timeout=18)
        except subprocess.TimeoutExpired:
            kill_group(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate(timeout=10)
        finally:
            kill_group(proc.pid, signal.SIGKILL)
        print(stdout, stderr, flush=True)
        assert injected, 'failed to inject real clipboard PUT scenario'
        result = {'mode': mode, 'injected_after_put_started': injected, 'destination':digest(target),
                  'old':oldsha, 'new':newsha, 'part_size':size_of(part), 'exit': proc.returncode,
                  'displayed_native_conflict': 'RAW_NATIVE_CONFLICT' in stdout}
        print('RAW_PASTE_G3_RESULT', json.dumps(result), flush=True)
        if mode == 'existing':
            assert result['displayed_native_conflict']
            assert result['destination'] == oldsha
        else:
            assert not result['displayed_native_conflict']
            assert result['destination'] == newsha, 'external file was not overwritten in this attempt'
            assert proc.returncode == 0
            print('RAW_PASTE_SILENT_RACE_REPRODUCED', flush=True)

scenario('existing')
scenario('concurrent')
