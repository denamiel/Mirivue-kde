"""Write-ahead local KIO receipts; process loss never causes automatic changes."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from mirivue.transfer_recovery import TransferRecoveryJournal, local_transfer
from PySide6.QtWidgets import QApplication, QWidget
from mirivue.background_transfers import BackgroundTransfers
from mirivue.movement import KioTransferWorker
from mirivue.platform_services import services


class TestRecoveryJournal(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'a #?.bin'
        self.source.write_bytes(b'complete source')
        self.destination = self.root / 'dest'
        self.destination.mkdir()
        self.state = self.root / 'state'
        self.journal = TransferRecoveryJournal(self.state / 'unconfirmed-local-transfers')

    def test_only_local_file_urls_no_remote_credentials(self):
        self.assertIsNone(self.journal.begin('copy', ['sftp://u:secret@example.invalid/a'], self.destination.as_uri()))
        self.assertIsNone(self.journal.begin('move', [self.source.as_uri()], 'smb://user:secret@example.invalid/share'))
        self.assertIsNone(local_transfer('copy', ['file://user:secret@remote/a'], self.destination.as_uri()))
        self.assertFalse(self.state.exists())
        receipt = self.journal.begin('move', [self.source.as_uri()], self.destination.as_uri())
        self.assertEqual(receipt['sources'], [str(self.source)])
        self.assertEqual(receipt['targets'], [str(self.destination / self.source.name)])

    def test_durable_permissions_live_pid_and_explicit_review(self):
        receipt = self.journal.begin('move', [self.source.as_uri()], self.destination.as_uri())
        marker = self.journal.root / (receipt['id'] + '.json')
        self.assertEqual(self.journal.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.journal.recover(), [], 'a live pending instance is not stale')
        self.journal.needs_review(receipt)
        self.assertEqual(self.journal.recover()[0]['status'], 'needs_review')
        self.journal.discard(receipt['id'])
        self.assertEqual(self.journal.recover(), [])
        self.assertEqual(self.source.read_bytes(), b'complete source')
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_reused_pid_and_previous_boot_are_not_ignored(self):
        receipt = self.journal.begin('copy', [self.source.as_uri()], self.destination.as_uri())
        marker = self.journal.root / (receipt['id'] + '.json')
        payload = json.loads(marker.read_text())
        payload['process_start'] += '0'
        marker.write_text(json.dumps(payload))
        self.assertEqual(self.journal.recover()[0]['id'], receipt['id'])
        payload['boot_id'] = 'another-boot'
        marker.write_text(json.dumps(payload))
        self.assertEqual(self.journal.recover()[0]['id'], receipt['id'])

    def test_corrupt_and_symlink_receipts_never_read_target(self):
        receipt = self.journal.begin('copy', [self.source.as_uri()], self.destination.as_uri())
        marker = self.journal.root / (receipt['id'] + '.json')
        marker.write_text('{broken')
        self.assertTrue(self.journal.recover()[0]['corrupt'])
        marker.unlink()
        marker.symlink_to(self.source)
        self.assertTrue(self.journal.recover()[0]['corrupt'])
        self.journal.discard(receipt['id'])
        self.assertEqual(self.source.read_bytes(), b'complete source')
        with self.assertRaises(ValueError):
            self.journal.discard('../a #?.bin')

    def test_actual_process_loss_before_completion_and_restart(self):
        script = """
from mirivue.transfer_recovery import TransferRecoveryJournal
import os, sys, time
from pathlib import Path
journal = TransferRecoveryJournal(sys.argv[1])
src, dst = Path(sys.argv[2]), Path(sys.argv[3])
receipt = journal.begin('move', [src.as_uri()], dst.as_uri())
(dst / src.name).write_bytes(b'partial')
print(receipt['id'], flush=True)
while True: time.sleep(1)
"""
        child = subprocess.Popen([sys.executable, '-c', script, str(self.journal.root), str(self.source), str(self.destination)],
                                 stdout=subprocess.PIPE, text=True)
        try:
            operation_id = child.stdout.readline().strip()
            self.assertTrue(operation_id)
            self.assertEqual(self.journal.recover(), [], 'other live process is not stale')
            child.kill()
            child.wait(timeout=5)
        finally:
            if child.poll() is None: child.kill(); child.wait()
            child.stdout.close()
        records = self.journal.recover()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['id'], operation_id)
        self.assertEqual(self.source.read_bytes(), b'complete source')
        self.assertEqual((self.destination / self.source.name).read_bytes(), b'partial')
        self.assertEqual(self.journal.recover(), records, 'review never silently clears receipts')

    def test_worker_starts_only_after_receipt_and_clears_on_success(self):
        with patch('mirivue.transfer_recovery.state_directory', return_value=self.state):
            worker = KioTransferWorker([self.source.as_uri()], self.destination.as_uri(), move=True)
            def complete_with_native_simulation(*args, **kwargs):
                markers = list(self.journal.root.glob('*.json'))
                self.assertEqual(len(markers), 1)
                self.assertEqual(json.loads(markers[0].read_text())['status'], 'pending')
                self.source.rename(self.destination / self.source.name)
                return True, ''
            results = []
            worker.completed.connect(lambda ok, error: results.append((ok, error)))
            with patch.object(services, 'transfer_kio', side_effect=complete_with_native_simulation):
                worker.run()
            self.assertEqual(results, [(True, '')])
            self.assertIsNone(worker.recovery_id)
            self.assertEqual(self.journal.recover(), [])

    def test_worker_fails_closed_when_receipt_cannot_be_written(self):
        self.state.mkdir()
        self.journal.root.mkdir(mode=0o755)
        with patch('mirivue.transfer_recovery.state_directory', return_value=self.state):
            worker = KioTransferWorker([self.source.as_uri()], self.destination.as_uri(), move=True)
            results = []
            worker.completed.connect(lambda ok, error: results.append((ok, error)))
            with patch.object(services, 'transfer_kio') as transfer:
                worker.run()
                transfer.assert_not_called()
            self.assertFalse(results[0][0])
            self.assertEqual(self.source.read_bytes(), b'complete source')

    def test_explicit_native_preflight_rejection_does_not_leave_warning(self):
        with patch('mirivue.transfer_recovery.state_directory', return_value=self.state):
            worker = KioTransferWorker([self.source.as_uri()], self.destination.as_uri())
            def reject(*args, **kwargs):
                kwargs['outcome']['started'] = False
                return False, 'Destination en lecture seule.'
            with patch.object(services, 'transfer_kio', side_effect=reject):
                worker.run()
            self.assertIsNone(worker.recovery_id)
            self.assertEqual(self.journal.recover(), [])
            self.assertEqual(self.source.read_bytes(), b'complete source')

    def test_only_unchanged_clean_single_file_cancellation_clears_receipt(self):
        target = self.destination / self.source.name
        target.write_bytes(b'old destination')
        with patch('mirivue.transfer_recovery.state_directory', return_value=self.state):
            for mutation in ('none', 'target', 'sibling', 'unknown'):
                with self.subTest(mutation=mutation):
                    worker = KioTransferWorker([self.source.as_uri()], self.destination.as_uri())
                    def cancel(*args, **kwargs):
                        kwargs['outcome']['started'] = True
                        if mutation != 'unknown':
                            kwargs['outcome']['cancelled_cleanly'] = True
                        if mutation == 'target':
                            target.write_bytes(b'partial data')
                        if mutation == 'sibling':
                            (self.destination / 'renamed-copy.bin').write_bytes(b'partial data')
                        return False, 'Transfert annulé.'
                    with patch.object(services, 'transfer_kio', side_effect=cancel):
                        worker.run()
                    self.assertEqual(worker.recovery_id is None, mutation == 'none')
                    if mutation != 'none':
                        self.assertEqual(len(self.journal.recover()), 1)
                        self.journal.discard(worker.recovery_id)

    def test_success_without_expected_target_stays_uncertain(self):
        with patch('mirivue.transfer_recovery.state_directory', return_value=self.state):
            worker = KioTransferWorker([self.source.as_uri()], self.destination.as_uri())
            with patch.object(services, 'transfer_kio', return_value=(True, '')):
                worker.run()
            self.assertTrue(worker.recovery_uncertain)
            self.assertEqual(self.journal.recover()[0]['status'], 'needs_review')

    def test_restart_populates_warning_without_mutating_user_files(self):
        receipt = self.journal.begin('move', [self.source.as_uri()], self.destination.as_uri())
        self.journal.needs_review(receipt)
        app = QApplication.instance() or QApplication([])
        class Window(BackgroundTransfers, QWidget):
            def __init__(self):
                super().__init__()
                self.transfer_history = []
                self.messages = []
            def update_transfer_footer(self): pass
            def show_activity_message(self, message, *_args): self.messages.append(message)
        window = Window()
        with patch('mirivue.transfer_recovery.state_directory', return_value=self.state), patch('mirivue.background_transfers.QMessageBox.warning') as warn:
            self.assertTrue(window.restore_unconfirmed_transfers())
            warn.assert_called_once()
            self.assertEqual(window.transfer_history[0]['state'], 'À vérifier')
            self.assertEqual(window.transfer_history[0]['recovery_id'], receipt['id'])
            self.assertTrue(window.messages)
            self.assertEqual(window.pending_transfers(), [])
            self.assertEqual(window.clear_transfer_history(), 1)
        self.assertEqual(self.source.read_bytes(), b'complete source')
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual(self.journal.recover(), [])
