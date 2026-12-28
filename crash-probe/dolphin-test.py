"""Actual Dolphin GUI copy, private files and private tmpfs only."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

old = b'old-content-' * 699050
block = bytes(range(256)) * 4096
oldsha = hashlib.sha256(old).hexdigest()
originalsha = hashlib.sha256(block * 32).hexdigest()

def xdo(*args, check=True):
    return subprocess.run(['xdotool', *map(str, args)], check=check, capture_output=True, text=True, timeout=8)

def find_window(kind, pattern, timeout=10):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        result = xdo('search', '--onlyvisible', kind, pattern, check=False)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip().splitlines()[-1]
        time.sleep(.1)
    names = xdo('search', '--onlyvisible', '--name', '.*', check=False)
    for window in names.stdout.splitlines():
        print('visible X11 window', window, xdo('getwindowname', window, check=False).stdout.strip(), flush=True)
    raise RuntimeError(f'Cannot find GUI window {kind} {pattern}')

def key(window, *keys):
    xdo('windowfocus', '--sync', window)
    xdo('key', '--clearmodifiers', *keys)

def digest(path):
    try: return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError: return None

def size(path):
    try: return path.stat().st_size
    except FileNotFoundError: return None

def kill_group(pid, sig):
    try: os.killpg(pid, sig)
    except ProcessLookupError: pass

with tempfile.TemporaryDirectory(prefix='dolphin-source-') as src_root, tempfile.TemporaryDirectory(prefix='dolphin-dest-', dir='/dev/shm') as dst_root, tempfile.TemporaryDirectory(prefix='dolphin-env-') as config:
    source = Path(src_root) / 'same.bin'
    target = Path(dst_root) / source.name
    partial = Path(str(target) + '.part')
    filler = Path(dst_root) / 'fixture-diskfull'
    assert source.parent.stat().st_dev != target.parent.stat().st_dev
    assert os.statvfs(target.parent).f_blocks * os.statvfs(target.parent).f_frsize <= 128 * 1024 * 1024
    with source.open('wb') as stream:
        for _ in range(32): stream.write(block)
    target.write_bytes(old)
    env = dict(os.environ, QT_QPA_PLATFORM='xcb', LANG='C.UTF-8', LANGUAGE='en',
               XDG_CURRENT_DESKTOP='KDE', XDG_CONFIG_HOME=config+'/config', XDG_CACHE_HOME=config+'/cache',
               XDG_DATA_HOME=config+'/data', XDG_STATE_HOME=config+'/state')
    for keyname in ('XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME'):
        Path(env[keyname]).mkdir()
    proc = subprocess.Popen(['dbus-run-session','--','dolphin','--new-window','--select',str(source)],
                            env=env, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    injected = False
    try:
        window = find_window('--class', 'dolphin', timeout=20)
        print('DOLPHIN_GUI_WINDOW', xdo('getwindowname', window).stdout.strip(), flush=True)
        time.sleep(1)
        key(window, 'ctrl+a', 'ctrl+c')
        time.sleep(.4)
        key(window, 'ctrl+l')
        xdo('type', '--clearmodifiers', dst_root)
        xdo('key', 'Return')
        time.sleep(1)
        print('DOLPHIN_DESTINATION_WINDOW', xdo('getwindowname', window).stdout.strip(), flush=True)
        key(window, 'ctrl+v')
        dialog = find_window('--name', 'File Already Exists|Already Exists', timeout=12)
        print('DOLPHIN_NATIVE_CONFLICT', xdo('getwindowname', dialog).stdout.strip(), flush=True)
        key(dialog, 'alt+o')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and proc.poll() is None:
            n = size(partial)
            if n is not None and 131072 <= n < 16 * 1024 * 1024:
                kill_group(proc.pid, signal.SIGSTOP)
                time.sleep(.025)
                before = size(partial)
                time.sleep(.05)
                after = size(partial)
                if before == after and after is not None and after < 16 * 1024 * 1024:
                    stats = os.statvfs(target.parent)
                    free = stats.f_bavail * stats.f_frsize
                    with filler.open('wb') as stream:
                        os.posix_fallocate(stream.fileno(), 0, free - 2 * 1024 * 1024)
                    injected = True
                    print('DOLPHIN_MIDCOPY_SATURATED', after, flush=True)
                kill_group(proc.pid, signal.SIGCONT)
                break
        if not injected:
            print('DOLPHIN_INCONCLUSIVE', {'old_size': size(target), 'part_size': size(partial)}, flush=True)
            raise RuntimeError('No verified interruption while real GUI replacement was in progress')
        until = time.monotonic() + 20
        while time.monotonic() < until and target.exists():
            time.sleep(.05)
        # Observe final local contents only; no external process or user data.
        result = {'source':digest(source),'expected_source':originalsha,
                  'old_destination':digest(target),'expected_old':oldsha,'partial_size':size(partial)}
        print('DOLPHIN_GUI_G3_RESULT', json.dumps(result), flush=True)
        assert result['source'] == originalsha
        assert result['old_destination'] != oldsha, 'Dolphin retained the existing file in this observed test'
        print('DOLPHIN_GUI_G3_REPRODUCED', flush=True)
    finally:
        kill_group(proc.pid, signal.SIGCONT)
        kill_group(proc.pid, signal.SIGKILL)
        stdout, stderr = proc.communicate(timeout=10)
        print(stdout[-2000:],stderr[-2000:],flush=True)
