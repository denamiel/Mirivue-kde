"""Real native KIO and GUI distinction between permission denial and emptiness."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox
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
                        while any(p.scanning for p in window.panes) and time.monotonic() < deadline:
                            QTest.qWait(20)
                        self.assertFalse(any(p.scanning for p in window.panes))
                        app.processEvents()
                    try:
                        window.prepare_startup_browsing(str(empty))
                        window.start_browsing()
                        wait()
                        self.assertFalse(window.worker.listing_failed)
                        self.assertEqual(window.table.empty_message, tr('Le dossier est vide.'))
                        window.set_split_view(True)
                        wait()
                        left, right = window.panes
                        window.run_in_pane(right, window.navigate, str(populated))
                        wait()
                        window.activate_pane(left)
                        window.navigate(str(denied))
                        wait()
                        self.assertTrue(window.worker.listing_failed)
                        self.assertTrue(window.worker.access_denied)
                        for view in (window.table, window.icons, window.compact):
                            self.assertEqual(view.empty_message, tr('Autorisation requise pour entrer dans ce dossier.'))
                        self.assertEqual(len(window.model.rows), 0)
                        self.assertEqual(right.folder, str(populated))
                        self.assertEqual([r.path.name for r in right.model.rows], ['visible.txt'])
                        self.assertFalse(right.worker.listing_failed)
                        self.assertTrue(left.access_banner.isVisible())
                        self.assertTrue(right.access_banner.isHidden())
                        deadline = time.monotonic() + 5
                        while left.admin_probe is not None and time.monotonic() < deadline:
                            QTest.qWait(20)
                        self.assertIsNone(left.admin_probe)
                        from mirivue.platform_services import services
                        helper=services.tool_path('mirivue-kio-open')
                        available=bool(helper and subprocess.run([helper,'--admin-available'],
                            capture_output=True,timeout=10).returncode==0)
                        self.assertEqual(not left.admin_button.isHidden(),available)
                        # If the native worker exists, cancelling the warning
                        # must keep the actual pane local and read neither
                        # the inaccessible directory nor any admin URL.
                        if not left.admin_button.isHidden():
                            def refuse():
                                modal = app.activeModalWidget()
                                if isinstance(modal, QMessageBox):
                                    modal.button(QMessageBox.StandardButton.No).click()
                            QTimer.singleShot(100, refuse)
                            QTest.mouseClick(left.admin_button, Qt.MouseButton.LeftButton)
                            self.assertEqual(window.folder, str(denied))
                            self.assertTrue(window.worker.access_denied)
                        foreign = os.environ.get('MIRIVUE_TEST_FOREIGN_DIR')
                        if foreign:
                            foreign_stat = os.stat(foreign)
                            self.assertNotEqual(foreign_stat.st_uid, os.geteuid())
                            self.assertEqual(foreign_stat.st_mode & 0o777, 0o700)
                            self.assertFalse(os.access(foreign, os.R_OK | os.X_OK))
                            window.navigate(foreign)
                            wait()
                            self.assertTrue(window.worker.listing_failed)
                            self.assertTrue(window.worker.access_denied)
                            self.assertEqual(len(window.model.rows), 0)
                            for view in (window.table, window.icons, window.compact):
                                self.assertEqual(view.empty_message, tr('Autorisation requise pour entrer dans ce dossier.'))
                            self.assertEqual([r.path.name for r in right.model.rows], ['visible.txt'])
                            self.assertEqual(os.stat(foreign).st_mode, foreign_stat.st_mode)
                            print('MIRIVUE_PROTECTED_FOREIGN_OWNER_OK', flush=True)
                        window.navigate(str(populated))
                        wait()
                        self.assertFalse(window.worker.listing_failed)
                        self.assertEqual([row.path.name for row in window.model.rows], ['visible.txt'])
                        self.assertEqual(window.table.empty_message, '')
                        self.assertTrue(left.access_banner.isHidden())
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
