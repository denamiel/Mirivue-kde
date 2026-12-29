"""Actual Mirivue KioTransferWorker → native service → crash → real new Qt session."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

from mirivue.transfer_recovery import TransferRecoveryJournal

service = str(Path(sys.argv[1]).resolve())
size = 48 * 1024 * 1024
block = bytes(range(256)) * 4096
expected = hashlib.sha256(block * (size // len(block))).hexdigest()

child_script = r"""
import sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from mirivue.platform_services import services
from mirivue.movement import KioTransferWorker
app = QCoreApplication([])
native = services.tool_path
services.tool_path = lambda name: sys.argv[1] if name == 'mirivue-kio-service' else native(name)
worker = KioTransferWorker([Path(sys.argv[2]).as_uri()], Path(sys.argv[3]).as_uri(), operation=sys.argv[4])
worker.completed.connect(lambda ok, error: print('COMPLETE', ok, error, 'REQUIRES_COPY', worker.requires_copy, flush=True))
worker.run()
services.shutdown_kio_service()
"""

restart_script = r"""
import sys
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QWidget
from mirivue.background_transfers import BackgroundTransfers
from mirivue.transfer_recovery import TransferRecoveryJournal
app = QApplication([])
class Window(BackgroundTransfers, QWidget):
    def __init__(self):
        super().__init__()
        self.transfer_history = []
        self.feedback = []
    def update_transfer_footer(self): pass
    def show_activity_message(self, message, *_): self.feedback.append(message)
w = Window()
with patch('mirivue.background_transfers.QMessageBox.warning') as dialog:
    assert w.restore_unconfirmed_transfers()
    dialog.assert_called_once()
assert len(w.transfer_history) == 1
entry = w.transfer_history[0]
assert entry['state'] == 'À vérifier'
assert w.feedback
assert w.pending_transfers() == []
assert len(TransferRecoveryJournal().recover()) == 1
print('REAL_RESTART_WARNING', entry['state'], entry['message'], flush=True)
"""

with tempfile.TemporaryDirectory(prefix='mirivue-recovery-src-', dir='/dev/shm') as src_root, tempfile.TemporaryDirectory(prefix='mirivue-recovery-target-') as target_root:
    src = Path(src_root) / 'source.bin'
    dst = Path(target_root) / 'destination.bin'
    state = Path(target_root) / 'state'
    assert src.parent.stat().st_dev != dst.parent.stat().st_dev
    with src.open('wb') as f:
        for _ in range(size // len(block)):
            f.write(block)
    env = dict(os.environ, XDG_STATE_HOME=str(state), QT_QPA_PLATFORM='offscreen')
    # The protected move must not start; the user may request a separate copy.
    result = subprocess.run(['dbus-run-session', '--', sys.executable, '-c', child_script, service,
                             str(src), str(dst), 'moveas'], capture_output=True, text=True, env=env, timeout=20)
    print(result.stdout, result.stderr, flush=True)
    assert result.returncode == 0 and 'COMPLETE False' in result.stdout and 'REQUIRES_COPY True' in result.stdout
    assert src.exists() and not dst.exists()
    assert not TransferRecoveryJournal(state / 'mirivue' / 'unconfirmed-local-transfers').recover()
    print('REAL_CROSS_VOLUME_MOVE_NOT_STARTED', flush=True)
    proc = subprocess.Popen(['dbus-run-session', '--', sys.executable, '-c', child_script, service, str(src), str(dst), 'copyas'],
                            start_new_session=True, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    captured = False
    try:
        until = time.monotonic() + 15
        while proc.poll() is None and time.monotonic() < until:
            if dst.exists() and 131072 <= dst.stat().st_size < size:
                os.killpg(proc.pid, signal.SIGSTOP)
                time.sleep(.025)
                length = dst.stat().st_size
                time.sleep(.05)
                captured = length == dst.stat().st_size and 131072 <= length < size
                os.killpg(proc.pid, signal.SIGKILL)
                break
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
        stdout, stderr = proc.communicate(timeout=10)
    finally:
        try: os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        proc.wait(timeout=10)
    assert captured, (stdout, stderr)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == expected
    assert 131072 <= dst.stat().st_size < size
    journal = TransferRecoveryJournal(state / 'mirivue' / 'unconfirmed-local-transfers')
    before = journal.recover()
    assert len(before) == 1 and before[0]['status'] == 'pending'
    assert before[0]['sources'] == [str(src)] and before[0]['targets'] == [str(dst)]
    result = subprocess.run([sys.executable, '-c', restart_script], capture_output=True, text=True, env=env, timeout=15)
    print(result.stdout, result.stderr, flush=True)
    assert result.returncode == 0
    assert journal.recover() == before
    assert hashlib.sha256(src.read_bytes()).hexdigest() == expected
    assert 131072 <= dst.stat().st_size < size
    print('REAL_CRASH_RECEIPT_OK', json.dumps({'source_sha256': expected, 'partial_bytes': dst.stat().st_size, 'id': before[0]['id']}), flush=True)
    # A separate successful real operation must leave no warning.
    journal.discard(before[0]['id'])
    dst.unlink()  # only this disposable test fixture, never application code
    result = subprocess.run(['dbus-run-session', '--', sys.executable, '-c', child_script, service, str(src), str(dst), 'copyas'],
                            capture_output=True, text=True, env=env, timeout=20)
    print(result.stdout, result.stderr, flush=True)
    assert result.returncode == 0 and 'COMPLETE True' in result.stdout
    assert src.exists() and hashlib.sha256(src.read_bytes()).hexdigest() == expected
    assert hashlib.sha256(dst.read_bytes()).hexdigest() == expected
    assert journal.recover() == []
    print('REAL_CONFIRMED_COPY_NO_RECEIPT_OK', flush=True)

    # A writer can change a region already copied. The protected operation is
    # a copy, so such changes must remain accessible at the source, whatever
    # the subsequent KIO copy result. Do not claim a consistent snapshot.
    dst.unlink()
    replacement = b'changed-source-prefix' * 4096
    proc = subprocess.Popen(['dbus-run-session', '--', sys.executable, '-c', child_script, service,
                             str(src), str(dst), 'copyas'], start_new_session=True, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    injected = False
    try:
        until = time.monotonic() + 15
        while proc.poll() is None and time.monotonic() < until:
            if dst.exists() and 262144 <= dst.stat().st_size < size:
                os.killpg(proc.pid, signal.SIGSTOP)
                time.sleep(.025)
                if dst.stat().st_size < size:
                    with src.open('r+b') as f:
                        f.write(replacement)
                        f.flush()
                        os.fsync(f.fileno())
                    injected = True
                os.killpg(proc.pid, signal.SIGCONT)
                break
        stdout, stderr = proc.communicate(timeout=20)
        print(stdout.decode(errors='replace'), stderr.decode(errors='replace'), flush=True)
    finally:
        if proc.poll() is None:
            try: os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError: pass
        proc.wait(timeout=10)
    assert injected, 'failed to inject the concurrent write during the native copy'
    assert src.exists()
    with src.open('rb') as f:
        assert f.read(len(replacement)) == replacement
    print('REAL_ACTIVE_SOURCE_MODIFICATION_PRESERVED', flush=True)
