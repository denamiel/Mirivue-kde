"""Integration checks run in a disposable GNOME or Plasma desktop session."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from PIL import Image


class Gnome:
    def __init__(self):
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Gio, GLib, Gtk

        Gtk.init()
        self.gio = Gio
        self.glib = GLib

    def trash_roundtrip(self, file):
        from mirivue_gtk4.core import trash
        from mirivue_gtk4.core.undo import TrashRecord, UndoManager

        uri = trash.trash_tracked(file)
        assert uri and not file.exists(), file
        manager = UndoManager()
        manager.record_prepared(TrashRecord(file, uri, trash.entry_signature(uri)))
        manager.undo()
        assert file.read_bytes() == b"Mirivue\n"
        manager.redo()
        assert not file.exists()
        manager.undo()
        assert file.read_bytes() == b"Mirivue\n"

    def download(self, url, destination):
        from mirivue_gtk4.core import gio_backend

        remote = self.gio.File.new_for_uri(url)
        loop = self.glib.MainLoop()
        operation = self.gio.MountOperation()
        errors = []

        def finish(source, result):
            try:
                source.mount_enclosing_volume_finish(result)
            except self.glib.Error as error:
                if not error.matches(self.gio.io_error_quark(), self.gio.IOErrorEnum.ALREADY_MOUNTED):
                    errors.append(error)
            finally:
                loop.quit()

        operation.connect("ask-password", self._authenticate)
        remote.mount_enclosing_volume(self.gio.MountMountFlags.NONE, operation, None, finish)
        loop.run()
        if errors:
            raise errors[0]
        entries = gio_backend.browse(remote)
        child, = [entry[1] for entry in entries if entry[1].get_basename() == "exemple.txt"]
        gio_backend.transfer([child], self.gio.File.new_for_path(str(destination)))

    def _authenticate(self, operation, _message, _user, _domain, flags):
        if flags & self.gio.AskPasswordFlags.ANONYMOUS_SUPPORTED:
            operation.set_anonymous(True)
            operation.reply(self.gio.MountOperationResult.HANDLED)
        else:
            operation.reply(self.gio.MountOperationResult.ABORTED)

    def check_media(self, directory):
        from mirivue_gtk4.core.media import inspect_media
        from mirivue_gtk4.preview import render_pdf_page

        assert render_pdf_page(directory / "test.pdf", 0, directory / "page.png") == 1
        assert Image.open(directory / "page.png").width > 0
        for name in ("test.wav", "test.webm"):
            assert inspect_media(directory / name).media_technical, name


class Kde:
    def __init__(self):
        from PySide6.QtWidgets import QApplication
        from mirivue.platform_services import services

        self.app = QApplication([])
        self.services = services

    def request(self, command, sources, destination=""):
        ok, error = self.services._kio_service_request(
            command, sources=sources, destination=destination, timeout=30
        )
        assert ok, (command, error)

    def check_filesystem(self, directory, label):
        qualifier = Path(__file__).resolve().parents[1] / "packaging/qualifier_fichiers_stable.py"
        environment = dict(os.environ, MIRIVUE_FILESYSTEM_ROOT=str(directory),
                           MIRIVUE_FILESYSTEM_TYPE=label.lower())
        subprocess.run([sys.executable, str(qualifier)], env=environment,
                       check=True, timeout=85)

    def download(self, url, destination):
        entries = self.services.list_kio_location(url)
        assert entries is not None, url
        child, = [entry["url"] for entry in entries if entry["realName"] == "exemple.txt"]
        self.request("copy", [child], destination.as_uri())

    def check_remote_inventory(self, url):
        from mirivue.background_listing import FolderSizeWorker, KioRemoteSearchWorker
        from mirivue.inventory import inventory
        from PySide6.QtCore import QUrl

        root = url.rstrip('/') + '/recherche-kio'
        protocol = QUrl(url).scheme()
        visible = {'match-racine.txt', 'match-é%.txt'}
        if protocol == 'sftp':
            visible.add('match-espace ')
        rows, warnings = [], []
        worker = KioRemoteSearchWorker(root, 'match')
        worker.listed.connect(rows.extend)
        worker.notice.connect(warnings.append)
        worker.run()
        assert not warnings, warnings
        assert {row.real_name for row in rows} == visible, [(row.real_name, row.values[12]) for row in rows]
        assert len(rows) == len(visible)
        for row in rows:
            uri = QUrl(row.path)
            assert uri.fileName() == row.real_name, row.real_name
            assert row.values[12] == ('.' if row.real_name == 'match-racine.txt' else 'visible')
        # All files, including hidden ones, count towards logical size; linked
        # directory entries are not followed. No second auth or local mount.
        sizes = []
        size_worker = FolderSizeWorker([root], 'size')
        size_worker.results_ready.connect(lambda result, _mode: sizes.extend(result))
        size_worker.run()
        assert sizes == [(root, 17 if protocol == 'sftp' else 15, True)], sizes
        counts = []
        count_worker = FolderSizeWorker([root], 'count')
        count_worker.results_ready.connect(lambda result, _mode: counts.extend(result))
        count_worker.run()
        assert counts == [(root, 4 if protocol == 'sftp' else 3, True)], counts
        if protocol == 'sftp':
            incomplete = url.rstrip('/') + '/inaccessible-kio'
            partial = []
            try:
                for batch in self.services.recursive_inventory_batches(incomplete, lambda: False):
                    partial.extend(batch)
            except OSError:
                assert any(item['realName'] == 'match-accessible.txt' for item in partial)
            else:
                raise AssertionError('KIO a présenté un inventaire partiel comme complet')
        # Stop exactly this request after its first batch, without killing the
        # shared KIO service. A subsequent independent inventory must succeed.
        stream = self.services.recursive_inventory_batches(root, lambda: False)
        assert next(stream)
        process = inventory.process
        stream.close()
        assert not inventory.requests
        assert self.services.list_kio_location(root)
        assert inventory.process is process
        print(f"Recherche, taille, nombre et annulation KIO vérifiés sur {protocol}", flush=True)

    def check_media(self, directory):
        from PySide6.QtCore import QItemSelectionModel, QThread
        from PySide6.QtTest import QTest
        from mirivue.app import Window
        from mirivue.background_listing import listed_media_entry
        from mirivue.media import inspect_media
        from mirivue.media_preview import render_pdf_page

        image, pages = render_pdf_page(directory / "test.pdf")
        assert pages == 1 and not image.isNull()
        window = Window()
        window.prepare_startup_browsing(str(directory))
        window.show()
        window.preview_dock.show()

        def wait_for(predicate, message):
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                self.app.processEvents()
                if predicate():
                    return
                QTest.qWait(50)
            raise AssertionError(message)

        class ShutdownProbe(QThread):
            """Keep a registered worker alive through the first close event."""

            def run(self):
                deadline = time.monotonic() + 5
                while not self.isInterruptionRequested() and time.monotonic() < deadline:
                    self.msleep(10)
                # Model a worker that must finish cleaning up after cancellation.
                self.msleep(150)

        try:
            wait_for(lambda: not window.scanning, "Le dossier d’essai n’a pas été chargé.")
            window.visible_watcher.blockSignals(True)
            for name in ("test.wav", "test.webm"):
                path = directory / name
                assert inspect_media(path).media_technical, name
                window.model.clear()
                window.model.add(listed_media_entry(path))
                index = window.proxy.index(0, 0)
                assert index.isValid()
                view = window.active_view()
                view.selectionModel().setCurrentIndex(
                    index, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows
                )
                window.update_media_preview()
                window.play_media_at(0)
                player = window.media_player
                assert player is not None, name
                wait_for(lambda: player.position() > 250, player.errorString() or name)
                if name.endswith(".webm"):
                    wait_for(lambda: player.videoSink().videoFrame().isValid(), "Image vidéo absente.")
                window.toggle_media_playback()
                wait_for(lambda: player.playbackState() == player.PlaybackState.PausedState,
                         "La lecture ne se met pas en pause.")
                window.stop_media_playback()

            # Exercise the asynchronous shutdown even when the real preview
            # workers happen to have finished before close() is called.
            probe = ShutdownProbe()
            window.start_runtime_worker(probe, "Validation de la fermeture")
        finally:
            # closeEvent may ignore the first request while background threads
            # finish and schedule another close via QTimer. Keep the Window
            # alive and dispatch Qt events until the actual close is accepted.
            window.quit_requested = True
            window.close()
            wait_for(
                lambda: not window.isVisible()
                and not window.runtime_tasks.running()
                and not any(thread.isRunning() for thread in window.findChildren(QThread)),
                "La fenêtre Mirivue ou ses traitements sont encore actifs après la demande de fermeture.",
            )
        print("Fermeture de la fenêtre et arrêt des threads vérifiés", flush=True)


def run(backend):
    failures = []
    for label in ("EXT4", "NTFS"):
        directory = Path("/media/validation") / f"MIRIVUE_{label}"
        try:
            if isinstance(backend, Kde):
                backend.check_filesystem(directory, label)
            else:
                with tempfile.TemporaryDirectory(dir=directory) as sample:
                    file = Path(sample) / "corbeille.txt"
                    file.write_bytes(b"Mirivue\n")
                    backend.trash_roundtrip(file)
            print(f"Corbeille et restauration sur {label} vérifiées", flush=True)
        except Exception:
            traceback.print_exc()
            failures.append(label)

    local_sftp = f"sftp://validation@127.0.0.1{Path.home()}/validation-ssh/"
    for url, expected in (("smb://127.0.0.1/mirivue/", b"smb-fixture\n"), (local_sftp, b"sftp-fixture\n")):
        protocol = url.split(":", 1)[0]
        try:
            with tempfile.TemporaryDirectory() as destination:
                target = Path(destination)
                backend.download(url, target)
                assert (target / "exemple.txt").read_bytes() == expected
            print(f"Copie et contenu vérifiés depuis {protocol}", flush=True)
            if isinstance(backend, Kde):
                backend.check_remote_inventory(url)
        except Exception:
            traceback.print_exc()
            failures.append(protocol)

    try:
        with tempfile.TemporaryDirectory() as media:
            directory = Path(media)
            with Image.new("RGB", (80, 100), "white") as image:
                image.save(directory / "test.pdf")
            ffmpeg = shutil.which("ffmpeg")
            assert ffmpeg
            for source, output in (("sine=frequency=440", "test.wav"), ("color=c=blue:s=80x80:r=10", "test.webm")):
                subprocess.run(
                    [ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", source,
                     "-t", "4", str(directory / output)],
                    check=True, timeout=30,
                )
            backend.check_media(directory)
        print("Rendu PDF, lecture et pause des fichiers audio et vidéo vérifiés", flush=True)
    except Exception:
        traceback.print_exc()
        failures.append("médias")

    if failures:
        raise SystemExit("Vérifications en échec — " + ", ".join(failures))


if __name__ == "__main__":
    backend = Gnome() if sys.argv[1] == "mirivue-gnome" else Kde()
    try:
        run(backend)
    finally:
        if isinstance(backend, Kde):
            backend.services.shutdown_kio_service()
