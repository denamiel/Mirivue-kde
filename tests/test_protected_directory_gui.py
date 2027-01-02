"""Real native KIO and GUI distinction between permission denial and emptiness."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

class TestProtectedDirectory(unittest.TestCase):
    def test_denied_and_empty_are_distinct(self):
        if os.geteuid() == 0:
            if os.environ.get('MIRIVUE_TEST_UNPRIVILEGED'):
                self.fail('Test must run as an unprivileged user')
            self.skipTest('Permission denial requires an unprivileged user')
        from mirivue.app import Window
        from mirivue.i18n import tr
        app = QApplication.instance() or QApplication(['mirivue-protected-directory'])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty, denied, populated = (root / name for name in ('empty', 'denied', 'populated'))
            for folder in (empty, denied, populated):
                folder.mkdir()
            (denied / 'protected.txt').write_text('fixture')
            (populated / 'visible.txt').write_text('fixture')
            denied.chmod(0)
            try:
                self.assertFalse(os.access(denied, os.R_OK | os.X_OK))
                settings = QSettings(str(root / 'settings.ini'), QSettings.Format.IniFormat)
                with patch('mirivue.app.mirivue_settings', return_value=settings):
                    window = Window()
                    window.show()
                    def wait():
                        deadline = time.monotonic() + 20
                        while window.scanning and time.monotonic() < deadline:
                            QTest.qWait(20)
                        self.assertFalse(window.scanning)
                        app.processEvents()
                    try:
                        window.prepare_startup_browsing(str(empty))
                        wait()
                        self.assertFalse(window.worker.listing_failed)
                        self.assertEqual(window.table.empty_message, tr('Le dossier est vide.'))
                        window.navigate(str(denied))
                        wait()
                        self.assertTrue(window.worker.listing_failed)
                        self.assertTrue(window.worker.access_denied)
                        for view in (window.table, window.icons, window.compact):
                            self.assertEqual(view.empty_message, tr('Autorisation requise pour entrer dans ce dossier.'))
                        self.assertEqual(len(window.model.rows), 0)
                        window.navigate(str(populated))
                        wait()
                        self.assertFalse(window.worker.listing_failed)
                        self.assertEqual([row.path.name for row in window.model.rows], ['visible.txt'])
                        self.assertEqual(window.table.empty_message, '')
                        window.navigate(str(empty))
                        wait()
                        self.assertEqual(window.table.empty_message, tr('Le dossier est vide.'))
                    finally:
                        window.quit_requested = True
                        window.close()
                        deadline = time.monotonic() + 10
                        while window.runtime_tasks.running() and time.monotonic() < deadline:
                            QTest.qWait(20)
                        window.close()
                        app.processEvents()
                        self.assertFalse(window.runtime_tasks.running())
            finally:
                denied.chmod(0o700)

if __name__ == '__main__':
    unittest.main()
