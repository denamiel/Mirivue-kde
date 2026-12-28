"""Disposable cross-volume reproducer: source modified after a byte range was copied."""
import os, signal, subprocess, sys, tempfile, time, hashlib
from pathlib import Path
probe = str(Path(sys.argv[1]).resolve())
size = 48 * 1024 * 1024
block = bytes(range(256)) * 4096
old = block[:65536]
new = b'changed-source-' * 4369
new = (new + b'!' * 65536)[:65536]
env = dict(os.environ, QT_QPA_PLATFORM='offscreen', LANG='C.UTF-8', LANGUAGE='en')
verified = 0

def kill_group(pid, sig):
    try: os.killpg(pid, sig)
    except ProcessLookupError: pass

for attempt in range(12):
    with tempfile.TemporaryDirectory(prefix='mirivue-active-src-') as src_root, tempfile.TemporaryDirectory(prefix='mirivue-active-dst-', dir='/dev/shm') as dst_root:
        source, target = Path(src_root)/'source.bin', Path(dst_root)/'target.bin'
        assert source.parent.stat().st_dev != target.parent.stat().st_dev
        with source.open('wb') as stream:
            for _ in range(size // len(block)): stream.write(block)
        proc = subprocess.Popen(['dbus-run-session','--',probe,'move-keep-both',str(source),str(target),'unused.bin'],
                                env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        changed = False
        try:
            until = time.monotonic() + 10
            while proc.poll() is None and time.monotonic() < until:
                try:
                    n = target.stat().st_size
                except FileNotFoundError:
                    n = 0
                if 262144 <= n < size//2:
                    kill_group(proc.pid, signal.SIGSTOP)
                    time.sleep(.025)
                    try:
                        n1 = target.stat().st_size
                        with target.open('rb') as partial:
                            already_written = partial.read(len(old))
                        if 262144 <= n1 < size//2 and already_written == old and source.exists():
                            fd = os.open(source, os.O_WRONLY)
                            try:
                                assert os.pwrite(fd,new,0)==len(new)
                                os.fsync(fd)
                            finally:
                                os.close(fd)
                            with source.open('rb') as original:
                                assert original.read(len(new)) == new
                            changed = True
                    finally:
                        kill_group(proc.pid, signal.SIGCONT)
                    break
            out, err = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            kill_group(proc.pid,signal.SIGKILL)
            out,err=proc.communicate(timeout=10)
        finally:
            kill_group(proc.pid,signal.SIGKILL)
        if not changed:
            print('TIMING_MISSED',attempt,flush=True)
            continue
        assert target.exists(), (out,err)
        with target.open('rb') as dest:
            prefix=dest.read(len(old))
        lost = not source.exists() and prefix != new
        print('ACTIVE_SOURCE', {'attempt':attempt,'native_exit':proc.returncode,'source_removed':not source.exists(),'new_source_bytes_lost':lost,'destination_prefix_sha256':hashlib.sha256(prefix).hexdigest(),'modified_prefix_sha256':hashlib.sha256(new).hexdigest()},flush=True)
        if proc.returncode==0 and lost:
            verified+=1
        else:
            raise AssertionError(('Modification did not disappear with reported success',out,err))
        if verified>=3: break
assert verified>=3, f'Only {verified} independently reproduced cases'
