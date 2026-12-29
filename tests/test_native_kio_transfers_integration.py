"""Real KIO service, local disposable data and actual filesystem boundaries."""
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from PySide6.QtWidgets import QApplication
from mirivue.platform_services import services


def manifest(root):
    result = {}
    for p in root.rglob('*'):
        name = str(p.relative_to(root))
        if p.is_symlink(): result[name] = ('link', os.readlink(p))
        elif p.is_dir(): result[name] = ('dir',)
        else: result[name] = ('file', hashlib.sha256(p.read_bytes()).hexdigest())
    return result


class TestNativeKioTransfers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['Mirivue-KIO-test'])
        if not services.tool_path('mirivue-kio-service'):
            raise RuntimeError('Compiled KIO service required')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mirivue-real-kio-')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(services.shutdown_kio_service)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        (self.source / 'Été_日本').mkdir()
        (self.source / 'Été_日本/data').write_bytes(bytes(range(256)) * 4096)
        (self.source / '.hidden').write_bytes(b'hidden')
        (self.source / 'empty').write_bytes(b'')
        (self.source / 'link').symlink_to('.hidden')
        self.expected = manifest(self.source)
        self.target = self.root / 'destination'
        self.target.mkdir()

    def request(self, command, source, destination, cancelled=None):
        return services._kio_service_request(command, sources=[source.as_uri()],
            destination=destination.as_uri(), timeout=15, cancelled=cancelled)

    def test_failed_mkdir_undo_does_not_report_success(self):
        target = self.target / 'new'
        ok, error = services._kio_service_request('mkdir', destination=target.as_uri(), timeout=10)
        self.assertTrue(ok, error)
        self.assertTrue(services._kio_undo_available)
        late = target / 'external.txt'
        late.write_text('external change')
        ok, error = services._kio_service_request('undo', timeout=10)
        self.assertFalse(ok, 'nonempty mkdir undo must never report success')
        self.assertTrue(services._kio_history_consumed)
        self.assertFalse(services._kio_redo_available)
        self.assertEqual(late.read_text(), 'external change')

    def test_native_copy_redo_collision_preserves_external_file(self):
        source = self.source / '.hidden'
        target = self.target / source.name
        ok, error = self.request('copy', source, self.target)
        self.assertTrue(ok, error)
        ok, error = services._kio_service_request('undo', timeout=10)
        self.assertTrue(ok, error)
        self.assertFalse(target.exists())
        target.write_bytes(b'external data must survive')
        ok, error = services._kio_service_request('redo', timeout=10)
        self.assertFalse(ok)
        self.assertEqual(target.read_bytes(), b'external data must survive')
        self.assertEqual(source.read_bytes(), b'hidden')

    def test_mkdir_success_then_failed_redo_preserves_external_directory(self):
        target = self.target / 'another'
        ok, error = services._kio_service_request('mkdir', destination=target.as_uri(), timeout=10)
        self.assertTrue(ok, error)
        ok, error = services._kio_service_request('undo', timeout=10)
        self.assertTrue(ok, error)
        self.assertFalse(target.exists())
        self.assertTrue(services._kio_redo_available)
        target.mkdir()
        (target / 'external.txt').write_text('external change')
        ok, error = services._kio_service_request('redo', timeout=10)
        self.assertFalse(ok)
        self.assertTrue(services._kio_history_consumed)
        self.assertFalse(services._kio_undo_available)
        self.assertEqual((target / 'external.txt').read_text(), 'external change')

    def test_copy_preserves_complete_manifest_and_source(self):
        ok, error = self.request('copy', self.source, self.target)
        self.assertTrue(ok, error)
        self.assertEqual(manifest(self.source), self.expected)
        self.assertEqual(manifest(self.target / 'source'), self.expected)

    def test_move_preserves_manifest_and_removes_source(self):
        ok, error = self.request('move', self.source, self.target)
        self.assertTrue(ok, error)
        self.assertFalse(self.source.exists())
        self.assertEqual(manifest(self.target / 'source'), self.expected)

    def test_cancel_native_request_preserves_source(self):
        calls = 0
        def cancelled():
            nonlocal calls
            calls += 1
            return calls >= 3
        ok, _ = self.request('copy', self.source, self.target, cancelled)
        self.assertFalse(ok)
        self.assertEqual(manifest(self.source), self.expected)

    def test_conflict_cancel_does_not_overwrite_destination(self):
        source = self.source / '.hidden'
        existing = self.target / source.name
        existing.write_bytes(b'preserve destination')
        calls = 0
        def cancelled():
            nonlocal calls
            calls += 1
            return calls >= 4
        ok, _ = self.request('copy', source, self.target, cancelled)
        self.assertFalse(ok)
        self.assertEqual(existing.read_bytes(), b'preserve destination')
        self.assertEqual(source.read_bytes(), b'hidden')

    def test_missing_source_reports_failure_without_destination(self):
        ok, _ = self.request('copy', self.root / 'absent', self.target)
        self.assertFalse(ok)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_move_symlink_itself_on_same_volume_and_reject_cross_volume_target(self):
        with tempfile.TemporaryDirectory(prefix='mirivue-mount-link-', dir='/dev/shm') as folder:
            other = Path(folder)
            self.assertNotEqual(other.stat().st_dev, self.target.stat().st_dev)
            file = other / 'external.dat'
            file.write_bytes(b'original')
            link = self.source / 'foreign-volume-link'
            link.symlink_to(file)
            ok, error = self.request('move', link, self.target)
            self.assertTrue(ok, error)
            self.assertFalse(link.is_symlink())
            self.assertTrue((self.target / link.name).is_symlink())
            self.assertEqual(file.read_bytes(), b'original')

            dest_link = self.root / 'other-volume'
            dest_link.symlink_to(other, target_is_directory=True)
            regular = self.source / '.hidden'
            outcome = {}
            ok, error = services._kio_service_request('move', sources=[regular.as_uri()],
                destination=dest_link.as_uri(), timeout=15, outcome=outcome)
            self.assertFalse(ok)
            self.assertTrue(outcome.get('requires_copy'), error)
            self.assertIs(outcome.get('started'), False)
            self.assertEqual(regular.read_bytes(), b'hidden')
            self.assertFalse((other / regular.name).exists())

    def test_cross_filesystem_late_file_survives_explicit_native_copy(self):
        # Destination directory creation means KIO has already enumerated the
        # source tree. Add a child at this boundary while KIO transfers files.
        for n in range(250):
            (self.source / f'item-{n:03d}').write_bytes(bytes(range(256)) * 16)
        with tempfile.TemporaryDirectory(prefix='mirivue-late-', dir='/dev/shm') as folder:
            other = Path(folder)
            self.assertNotEqual(other.stat().st_dev, self.source.stat().st_dev)
            arrived = other / 'source'
            injected = threading.Event()
            late = self.source / 'late-external.txt'
            def inject():
                end = time.monotonic() + 10
                while not arrived.is_dir() and time.monotonic() < end:
                    time.sleep(.001)
                if self.source.is_dir() and arrived.is_dir():
                    late.write_text('late data must survive')
                    injected.set()
            injector = threading.Thread(target=inject)
            injector.start()
            try:
                self.request('copy', self.source, other)
            finally:
                injector.join(11)
            self.assertTrue(injected.is_set(), 'test did not inject a file during the real operation')
            self.assertEqual(late.read_text(), 'late data must survive')

    def test_native_worker_cross_volume_guard_and_confirmed_copy_clear_receipt(self):
        from unittest.mock import patch
        from mirivue.movement import KioTransferWorker
        from mirivue.transfer_recovery import TransferRecoveryJournal
        state = self.root / 'journal-state'
        with tempfile.TemporaryDirectory(prefix='mirivue-kio-journal-', dir='/dev/shm') as folder:
            other = Path(folder)
            self.assertNotEqual(other.stat().st_dev, self.source.stat().st_dev)
            with patch('mirivue.transfer_recovery.state_directory', return_value=state):
                worker = KioTransferWorker([self.source.as_uri()], other.as_uri(), move=True)
                results = []
                worker.completed.connect(lambda ok, error: results.append((ok, error)))
                worker.run()
                self.assertEqual(len(results), 1)
                self.assertFalse(results[0][0])
                self.assertTrue(worker.requires_copy)
                self.assertIsNone(worker.recovery_id)
                self.assertEqual(TransferRecoveryJournal().recover(), [])
                self.assertTrue(self.source.exists())
                self.assertFalse((other / 'source').exists())
                copy = KioTransferWorker([self.source.as_uri()], other.as_uri(), move=False)
                copy_results = []
                copy.completed.connect(lambda ok, error: copy_results.append((ok, error)))
                copy.run()
                self.assertEqual(copy_results, [(True, '')])
                self.assertFalse(copy.requires_copy)
                self.assertIsNone(copy.recovery_id)
                self.assertEqual(TransferRecoveryJournal().recover(), [])
            self.assertTrue(self.source.exists())
            self.assertEqual(manifest(other / 'source'), self.expected)

    def test_cross_filesystem_round_trip(self):
        shared = Path('/dev/shm')
        self.assertTrue(shared.is_dir())
        self.assertNotEqual(shared.stat().st_dev, self.root.stat().st_dev)
        with tempfile.TemporaryDirectory(prefix='mirivue-kio-cross-', dir=shared) as folder:
            other = Path(folder)
            ok, error = self.request('move', self.source, other)
            self.assertFalse(ok)
            self.assertTrue(self.source.exists())
            self.assertFalse((other / 'source').exists())
            ok, error = self.request('copy', self.source, other)
            self.assertTrue(ok, error)
            self.assertEqual(manifest(self.source), self.expected)
            self.assertEqual(manifest(other / 'source'), self.expected)
            ok, error = self.request('move', other / 'source', self.target)
            self.assertFalse(ok)
            self.assertFalse((self.target / 'source').exists())
            ok, error = self.request('copy', other / 'source', self.target)
            self.assertTrue(ok, error)
            self.assertEqual(manifest(other / 'source'), self.expected)
            self.assertEqual(manifest(self.target / 'source'), self.expected)



    def test_cancel_move_after_request_submission_preserves_both_files(self):
        # The first three checks are before submission. The fourth is in the
        # response loop, after the real native job has been requested.
        source = self.source / '.hidden'
        existing = self.target / source.name
        existing.write_bytes(b'keep destination')
        calls = 0
        def cancelled():
            nonlocal calls
            calls += 1
            return calls >= 4
        ok, error = self.request('move', source, self.target, cancelled)
        self.assertFalse(ok)
        self.assertEqual(error, 'Transfert annulé.')
        self.assertGreaterEqual(calls, 4)
        self.assertEqual(source.read_bytes(), b'hidden')
        self.assertEqual(existing.read_bytes(), b'keep destination')

    def test_read_only_destination_preserves_source(self):
        readonly = Path(os.environ.get('MIRIVUE_TEST_READONLY_ROOT', '/sys'))
        self.assertTrue(os.statvfs(readonly).f_flag & os.ST_RDONLY,
                        'CI requires a read-only test mount')
        source = self.source / '.hidden'
        # A unique name also works with the default read-only /sys mount.
        source = source.rename(self.source / ('mirivue-test-' + self.root.name))
        ok, error = self.request('move', source, readonly)
        self.assertFalse(ok)
        self.assertTrue(error)
        self.assertNotEqual(error, 'Transfert annulé.', 'a timeout must not masquerade as the filesystem error')
        self.assertNotIn('ne répond pas', error)
        self.assertEqual(source.read_bytes(), b'hidden')
        self.assertFalse((readonly / source.name).exists())

    @unittest.skipUnless(os.environ.get('MIRIVUE_TEST_PRIVATE_TMPFS') == '1',
                         'Requires an explicitly opted-in private CI tmpfs')
    def test_full_destination_preserves_cross_filesystem_copy_source(self):
        # Docker's /dev/shm is a private, bounded tmpfs (not the host's disk).
        # Actually exhaust it instead of injecting an error in another engine.
        shared = Path(os.environ.get('MIRIVUE_TEST_FULL_ROOT', '/dev/shm'))
        total = os.statvfs(shared).f_blocks * os.statvfs(shared).f_frsize
        self.assertLessEqual(total, 128 * 1024 * 1024,
                             'Only run this test in a small private CI tmpfs')
        self.assertNotEqual(shared.stat().st_dev, self.root.stat().st_dev)
        source = self.source / 'large.bin'
        payload = bytes(range(256)) * 8192
        source.write_bytes(payload)
        with tempfile.TemporaryDirectory(prefix='mirivue-full-', dir=shared) as folder:
            destination = Path(folder)
            with (destination / 'filler').open('wb') as filler:
                free = os.statvfs(shared).f_bavail * os.statvfs(shared).f_frsize
                os.posix_fallocate(filler.fileno(), 0, free - 65536)
                ok, error = self.request('copy', source, destination)
            self.assertFalse(ok)
            self.assertTrue(error)
            self.assertNotEqual(error, 'Transfert annulé.', 'a timeout must not masquerade as the filesystem error')
            self.assertNotIn('ne répond pas', error)
            self.assertEqual(source.read_bytes(), payload)
            # Partial-copy naming/cleanup belongs to KIO. Do not promise its
            # atomic publication or unconditional removal of every partial.


if __name__ == '__main__': unittest.main()
