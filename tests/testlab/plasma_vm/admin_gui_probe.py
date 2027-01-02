"""Drive the installed Mirivue Qt GUI in a real non-root Wayland session."""
import os
from pathlib import Path
import sys
import subprocess
import time
from unittest.mock import patch
from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtTest import QTest
from mirivue.app import Window
from mirivue.i18n import tr

base,foreign=map(Path,sys.argv[1:])
assert os.geteuid()!=0 and os.environ.get('XDG_SESSION_TYPE')=='wayland'
assert os.stat(foreign).st_uid!=os.geteuid() and not os.access(foreign,os.R_OK|os.X_OK)
app=QApplication(['mirivue-admin-qualification'])
assert app.platformName().startswith('wayland')
settings=QSettings(str(base/'settings.ini'),QSettings.Format.IniFormat)
def wait(predicate,delay=20):
    end=time.monotonic()+delay
    while not predicate() and time.monotonic()<end:
        QTest.qWait(25)
    assert predicate()
def marker(text):
    print(text,flush=True)
with patch('mirivue.app.mirivue_settings',return_value=settings):
    window=Window()
    window.resize(1040,680)
    window.show()
    try:
        window.prepare_startup_browsing(str(base/'empty'))
        window.start_browsing()
        wait(lambda:not any(p.scanning for p in window.panes))
        window.set_split_view(True)
        wait(lambda:not any(p.scanning for p in window.panes))
        left,right=window.panes
        window.run_in_pane(right,window.navigate,str(base/'visible'))
        wait(lambda:not any(p.scanning for p in window.panes))
        window.activate_pane(left)
        window.navigate(str(foreign))
        wait(lambda:not any(p.scanning for p in window.panes))
        wait(lambda:left.admin_probe is None and not left.admin_button.isHidden())
        def local_unchanged():
            assert window.folder==str(foreign)
            assert window.worker.listing_failed and window.worker.access_denied
            assert len(window.model.rows)==0
            assert window.table.empty_message==tr('Autorisation requise pour entrer dans ce dossier.')
            assert left.access_banner.isVisible() and right.access_banner.isHidden()
            assert [r.path.name for r in right.model.rows]==['visible.txt']
        local_unchanged()
        marker('ADMIN_DENIED_READY')
        QTest.qWait(6500)
        def dolphin_pids():
            result=subprocess.run(['pgrep','-u',str(os.geteuid()),'-x','dolphin'],capture_output=True,check=False,text=True)
            assert result.returncode in (0,1)
            return set(result.stdout.split())
        initial_dolphin=dolphin_pids()
        def answer(button,announce=None,delay=500,key=None):
            errors=[]
            def inspect():
                modal=app.activeModalWidget()
                if not isinstance(modal,QMessageBox):
                    QTimer.singleShot(100,inspect); return
                try:
                    yes=modal.button(QMessageBox.StandardButton.Yes)
                    no=modal.button(QMessageBox.StandardButton.No)
                    marker(f'ADMIN_WARNING_DEFAULT no={no.isDefault()} yes={yes.isDefault()} focus_no={no.hasFocus()} escape_no={modal.escapeButton()==no}')
                    assert modal.defaultButton()==no and no.isDefault() and not yes.isDefault()
                    assert modal.escapeButton()==no and no.hasFocus()
                    if announce: marker(announce)
                    def respond():
                        if key is not None: QTest.keyClick(modal,key)
                        else: QTest.mouseClick(modal.button(button),Qt.MouseButton.LeftButton)
                    QTimer.singleShot(delay,modal,respond)
                except BaseException as exc:
                    errors.append(exc)
                    modal.reject()
            QTimer.singleShot(100,inspect)
            QTest.mouseClick(left.admin_button,Qt.MouseButton.LeftButton)
            assert not errors,repr(errors)
        answer(QMessageBox.StandardButton.No,'ADMIN_WARNING_NO_READY',5000,key=Qt.Key.Key_Return)
        local_unchanged()
        QTest.qWait(900)
        assert dolphin_pids()==initial_dolphin
        answer(QMessageBox.StandardButton.No,key=Qt.Key.Key_Escape)
        local_unchanged()
        QTest.qWait(900)
        assert dolphin_pids()==initial_dolphin
        marker('ADMIN_LOCAL_REFUSAL_OK')
        QTest.qWait(2500)
        answer(QMessageBox.StandardButton.Yes)
        marker('ADMIN_DOLPHIN_REQUESTED')
        wait(lambda:(base/'cancelled').exists(),100)
        local_unchanged()
        marker('ADMIN_LOCAL_UNCHANGED_OK')
    finally:
        window.quit_requested=True
        window.close()
        wait(lambda:not window.runtime_tasks.running(),15)
        window.close()
        app.processEvents()
