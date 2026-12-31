"""Exercise the actual native Places popup, only in a disposable CI profile."""

import os
from pathlib import Path
import subprocess
import sys
import time

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QApplication, QMenu, QWidget, QVBoxLayout

from mirivue.native_places_view import NativePlacesView


def main():
    assert sys.argv[1:] in (["nonempty"], ["empty"])
    expected = sys.argv[1] == "nonempty"
    root = Path(os.environ["MIRIVUE_TEST_TRASH_ROOT"]).resolve()
    # This fixture must never run with the user's real Trash or settings.
    for variable, name in (("HOME", "home"), ("XDG_DATA_HOME", "data"),
                           ("XDG_CONFIG_HOME", "config")):
        assert Path(os.environ[variable]).resolve() == root / name
    assert root.name.startswith("mirivue-trash-menu-")
    assert not (root / "data/Trash").exists()

    files = root / "data/Trash/files"
    info = root / "data/Trash/info"
    files.mkdir(parents=True)
    info.mkdir()
    status = root / "config/trashrc"
    status.write_text("[Status]\nEmpty=true\n")
    folder = root / "home"
    app = QApplication(["Mirivue-trash-menu-test"])
    parent = QWidget()
    layout = QVBoxLayout(parent)
    navigated = []
    calls = []
    adapter = NativePlacesView(parent, navigated.append, calls.append,
                               calls.append, calls.append, calls.append,
                               calls.append, calls.append, calls.append,
                               lambda: False)
    view = adapter.widget
    layout.addWidget(view)
    parent.resize(360, 640)
    parent.show()
    adapter.set_url(str(folder))

    def wait_for(predicate, message, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        raise AssertionError(message)

    wait_for(lambda: parent.windowHandle() and parent.windowHandle().isExposed(),
             "Places window not exposed")
    # KFilePlacesModel::UrlRole (public KF6 API).
    model = view.model()

    def trash_index():
        for row in range(model.rowCount()):
            index = model.index(row, 0)
            url = index.data(0x069CD12B)
            if isinstance(url, QUrl) and url.scheme() == "trash":
                return index
        return None

    wait_for(lambda: trash_index() is not None, "native Trash place missing")
    def check_popup(expected):
        # Resolve the current model row after layout/visibility settles, not a
        # QModelIndex captured before KFilePlacesModel has updated its rows.
        def visible_trash():
            index = trash_index()
            if index is None:
                return False
            view.scrollTo(index)
            rect = view.visualRect(index)
            return rect.isValid() and view.indexAt(rect.center()) == index
        wait_for(visible_trash, "Trash is not visible at the expected position")
        index = trash_index()
        assert view.currentIndex() != index, "Trash was already selected"
        assert not view.selectionModel().isSelected(index), "Trash was already selected"
        point = view.viewport().mapToGlobal(view.visualRect(index).center())
        completed = []
        error = []
        deadline = time.monotonic() + 6

        def inspect():
            popup = app.activePopupWidget()
            if isinstance(popup, QMenu):
                actions = [action for action in popup.actions() if not action.isSeparator()]
                if actions and "empty trash" in actions[0].text().replace("&", "").casefold():
                    if actions[0].isEnabled() == expected:
                        completed.append(True)
                        timer.stop()
                        popup.close()
                        return
                if time.monotonic() >= deadline:
                    error.append([(a.text(), a.isEnabled()) for a in actions])
                    timer.stop()
                    popup.close()
            elif time.monotonic() >= deadline:
                error.append("no native popup")
                timer.stop()

        timer = QTimer(parent)
        timer.timeout.connect(inspect)
        timer.start(20)
        subprocess.run(["xdotool", "mousemove", str(point.x()), str(point.y()), "click", "3"],
                       timeout=5, check=True)
        wait_for(lambda: completed or error, "right-click popup timed out", 8)
        timer.stop()
        timer.deleteLater()
        assert completed, f"Empty Trash expected enabled={expected}, observed {error}"
        assert not navigated, f"right click navigated: {navigated}"
        assert not calls, f"unexpected native operation: {calls}"

    # Real Freedesktop home-trash entry, with stale Empty=true, while no pane
    # has ever opened trash:/. The old implementation remains disabled.
    victim = files / "mirivue-disposable.txt"
    metadata = info / "mirivue-disposable.txt.trashinfo"
    if expected:
        victim.write_text("test data only")
        metadata.write_text("[Trash Info]\nPath=" + str(folder / victim.name)
                            + "\nDeletionDate=2026-12-26T00:00:00\n")
        status.write_text("[Status]\nEmpty=true\n")
        check_popup(True)
        assert victim.read_text() == "test data only"
        print("Corbeille non vide : clic droit sans navigation, action disponible.", flush=True)
    else:
        # A fresh application, model, bus and private Trash for the reverse
        # stale state. No retained model index or previous popup to interfere.
        assert not list(files.iterdir())
        status.write_text("[Status]\nEmpty=false\n")
        check_popup(False)
        print("Corbeille vide : action désactivée après contrôle KIO.", flush=True)
    parent.close()
    app.processEvents()


if __name__ == "__main__":
    main()
