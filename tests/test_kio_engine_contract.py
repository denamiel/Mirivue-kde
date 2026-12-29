"""KIO failures are terminal, visible, and never retried through another engine."""
import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch
from mirivue.movement import KioTransferWorker
from mirivue.platform_services import services

class TestKioEngineContract(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        patched = patch('mirivue.transfer_recovery.state_directory', return_value=Path(temporary.name))
        patched.start()
        self.addCleanup(patched.stop)


    def test_backend_exception_emits_failure_once(self):
        worker = KioTransferWorker(['file:///source'], 'file:///destination')
        results = []
        worker.completed.connect(lambda ok, error: results.append((ok, error)))
        with patch.object(services, 'transfer_kio', side_effect=RuntimeError('test backend failure')), \
             patch('mirivue.diagnostics._logger') as logger:
            worker.run()
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0][0])
        self.assertIn('source et la destination', results[0][1])
        logger.return_value.exception.assert_called_once()

    def test_successful_kio_move_with_source_remaining_is_partial(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / 'source'
            source.mkdir()
            (source / 'late-item').write_text('external change')
            destination = Path(root) / 'destination'
            destination.mkdir()
            worker = KioTransferWorker([source.as_uri()], destination.as_uri(), move=True)
            with patch.object(services, 'transfer_kio', return_value=(True, '')):
                worker.run()
            self.assertTrue(worker.partial_move)
            self.assertEqual((source / 'late-item').read_text(), 'external change')

    def test_backend_failure_is_not_retried(self):
        worker = KioTransferWorker(['file:///source'], 'file:///destination')
        results = []
        worker.completed.connect(lambda ok, error: results.append((ok, error)))
        with patch.object(services, 'transfer_kio', return_value=(False, 'destination indisponible')) as transfer:
            worker.run()
        transfer.assert_called_once()
        self.assertEqual(results, [(False, 'destination indisponible')])

    def test_extraction_never_succeeds_after_skip_or_legacy_reply(self):
        for outcome in ({'partial': True}, {}, {'partial': False}):
            with self.subTest(outcome=outcome):
                worker = KioTransferWorker(['zip:/archive.zip/note.txt'], 'file:///destination', operation='extract')
                results = []
                worker.completed.connect(lambda ok, error: results.append((ok, error)))
                def transfer(*args, **kwargs):
                    kwargs['outcome'].update(outcome)
                    return True, ''
                with patch.object(services, 'transfer_kio', side_effect=transfer):
                    worker.run()
                self.assertEqual(results[0][0], outcome.get('partial') is False)
                self.assertEqual(worker.partial_transfer, outcome.get('partial') is True)

if __name__ == '__main__': unittest.main()
