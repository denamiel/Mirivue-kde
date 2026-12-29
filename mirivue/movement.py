from .item_presentation import map_file_index
from .mounts import network_mount
from .i18n import tr, trf
tr('User-facing grouping and confirmed file moves.')
from pathlib import Path
import os
from types import SimpleNamespace
from PySide6.QtCore import Qt, QMimeData, QUrl, QThread, Signal, QTimer
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QMessageBox, QInputDialog
from .file_moves import normalize_sources, suggest_folder, valid_name, invalid_name_reason, exists
from .extensions import Rename, apply_renames, fingerprint
from .locations import Location
from .platform_services import services

def kio_source_url(path):
    """Return the KIO URL of a selected source without following a symlink.

    Location.uri resolves symlinks, which suits destinations but not sources:
    like Dolphin, KIO must act on the link itself.
    """
    location = Location.from_value(path)
    if location.is_uri:
        return location.value
    return QUrl.fromLocalFile(str(location.path.absolute())).toString()

def cancelled_existing_file_conflict(sources, destination, error):
    """Recognize KIO's empty-error response to cancelling one local conflict.

    Keep genuine failures visible: this applies only to a known collision
    whose source and destination still exist after the job stopped.
    """
    if error or len(sources) != 1:
        return False
    source_url, target_url = QUrl(str(sources[0])), QUrl(str(destination))
    if not source_url.isLocalFile() or not target_url.isLocalFile():
        return False
    source = Path(source_url.toLocalFile())
    target = Path(target_url.toLocalFile()) / source.name
    return source != target and source.exists() and target.exists()

def transfer_labels(operation):
    """Use the action the user chose in progress and result messages."""
    return {
        'move': (tr('Déplacement'), tr('Le déplacement a échoué.'), tr('Déplacement terminé.')),
        'copy': (tr('Copie'), tr('La copie a échoué.'), tr('Copie terminée.')),
        'copyas': (tr('Copie'), tr('La copie a échoué.'), tr('Copie terminée.')),
        'moveas': (tr('Déplacement'), tr('Le déplacement a échoué.'), tr('Déplacement terminé.')),
        'trash': (tr('Mise à la corbeille'), tr('La mise à la corbeille a échoué.'), tr('Mise à la corbeille terminée.')),
        'link': (tr('Création de lien'), tr('La création du lien a échoué.'), tr('Lien créé.')),
        'extract': (tr('Extraction'), tr('L’extraction a échoué.'), tr('Extraction terminée.')),
        'restore': (tr('Restauration'), tr('La restauration a échoué.'), tr('Restauration terminée.')),
        'delete': (tr('Suppression définitive'), tr('La suppression définitive a échoué.'), tr('Suppression définitive terminée.')),
    }.get(operation, (tr('Transfert de fichiers'), tr('Le transfert de fichiers a échoué.'), tr('Transfert terminé.')))

def readable_transfer_error(error, fallback):
    """Do not expose internal backend names supplied by the native helper."""
    return error if error and 'KIO' not in error.upper() else fallback

class KioTransferWorker(QThread):
    progress = Signal(int)
    completed = Signal(bool, str)

    def __init__(self, sources, destination, move=False, operation=None):
        super().__init__()
        self.sources = list(sources)
        self.destination = str(destination)
        self.move = move
        self.operation = operation or (tr('move') if move else tr('copy'))
        self.cancelled = False
        self.partial_move = False
        self.partial_transfer = False
        self.requires_copy = False
        self.recovery_id = None
        self.recovery_uncertain = False

    def cancel(self):
        self.cancelled = True

    def run(self):
        from .transfer_recovery import TransferRecoveryJournal, existing_conflict_signature
        journal = TransferRecoveryJournal()
        if self.cancelled:
            self.completed.emit(False, tr('Transfert annulé.'))
            return
        try:
            receipt = journal.begin(self.operation, self.sources, self.destination)
        except (OSError, ValueError, UnicodeError):
            # A covered local transfer must not start if its durable receipt
            # cannot be recorded. Remote operations retain the existing path.
            self.completed.emit(False, tr('Journal local indisponible : transfert non démarré.'))
            return
        if receipt is not None:
            self.recovery_id = receipt['id']
        conflict_before = existing_conflict_signature(receipt)
        try:
            outcome = {}
            ok, error = services.transfer_kio(self.sources, self.destination, self.move, self.progress.emit, lambda: self.cancelled, operation=self.operation, outcome=outcome)
            self.requires_copy = (outcome.get('started') is False and outcome.get('requires_copy') is True
                                  and self.operation in ('move', 'moveas'))
            self.partial_transfer = outcome.get('partial') is True
            if self.partial_transfer:
                ok = False
            if ok and self.operation == 'extract' and outcome.get('partial') is not False:
                # An older native helper may return success after skipping.
                # Do not let an unqualified protocol authorize trashing.
                ok, error = False, tr('Extraction non confirmée : l’archive est conservée.')
            if ok and self.operation in ('move', 'moveas'):
                # KIO removes source directories non-recursively. A new child
                # or a skipped item can leave a source behind without error.
                # Preserve native undo, but never claim a complete move.
                local = [url.toLocalFile() for value in self.sources
                         if (url := QUrl(str(value))).isLocalFile()]
                self.partial_move = any(os.path.lexists(path) for path in local)
        except Exception:
            from .diagnostics import _logger
            _logger().exception('Unexpected KIO transfer failure')
            ok, error = False, tr('Le transfert s’est arrêté de façon inattendue. Vérifiez la source et la destination ; les détails sont dans le journal.')
        if receipt is not None:
            try:
                targets_present = ok and all(os.path.lexists(path) for path in receipt['targets'])
                # Only a job known not to have been dispatched, or a native
                # clean cancellation/skip of one unchanged conflicting file,
                # can clear a failed transfer without a recovery warning.
                no_changes = (not ok and (outcome.get('started') is False or
                              ((outcome.get('cancelled_cleanly') is True or self.partial_transfer)
                               and conflict_before is not None
                               and existing_conflict_signature(receipt) == conflict_before)))
                if no_changes or (ok and not self.partial_move and targets_present and not self.cancelled):
                    journal.discard(receipt['id'])
                    self.recovery_id = None
                else:
                    # An interrupted transfer can have published some data.
                    # Never infer a clean rollback from a non-success response.
                    journal.needs_review(receipt)
                    self.recovery_uncertain = bool(ok and not self.partial_move)
            except OSError:
                # The initial durable pending receipt remains conservative.
                self.recovery_uncertain = bool(ok)
        self.completed.emit(ok, error)

class KioUndoWorker(QThread):
    completed = Signal(bool, str)

    def run(self):
        ok, error = services.undo_kio()
        self.completed.emit(ok, error)

class KioRedoWorker(QThread):
    completed = Signal(bool, str)

    def run(self):
        ok, error = services.redo_kio()
        self.completed.emit(ok, error)

class KioDirectoryWorker(QThread):
    completed = Signal(bool, str, str)

    def __init__(self, parent_url, name, parent=None):
        super().__init__(parent)
        self.parent_url = str(parent_url)
        self.name = str(name)

    def run(self):
        ok, error = services.create_directory(self.parent_url, self.name)
        self.completed.emit(ok, error, self.name)

class KioDirectoryBatchWorker(QThread):
    """Prepare group destinations without waiting for the KIO lock in the GUI."""
    completed = Signal(object, str)

    def __init__(self, parent_url, names, parent=None):
        super().__init__(parent)
        self.parent_url = parent_url
        self.names = tuple(names)

    def run(self):
        created = []
        error = ''
        try:
            for name in self.names:
                if self.isInterruptionRequested():
                    error = tr('Transfert annulé.')
                    break
                ok, error = services.create_directory(self.parent_url, name, require_undo=True)
                if not ok:
                    error = error or tr('Le dossier n’a pas pu être créé.')
                    break
                created.append(name)
        except Exception:
            from .diagnostics import _logger
            _logger().exception('Unexpected KIO directory creation failure')
            error = tr('Le dossier n’a pas pu être créé.')
        self.completed.emit(created, error)


from .background_transfers import BackgroundTransfers

class MovementMixin(BackgroundTransfers):

    def native_drop_completed(self):
        """Reconcile both panes after a Places or breadcrumb KIO drop.

        KIO owns the operation and its choice menu. Observe the actual files
        rather than guessing whether the user chose Copy, Move or Link.
        """
        self.record_main_kio_history()
        self.sync_visible_directories()
        for pane in self.panes:
            if not pane.folder:
                continue
            if (Location.from_value(pane.folder).is_uri or getattr(pane, 'network_folder', None) == pane.folder
                    or network_mount(pane.folder)):
                self.queue_pane_rescan(pane)
            else:
                folder = Path(pane.folder)
                if not folder.is_dir():
                    while not folder.is_dir() and folder != folder.parent:
                        folder = folder.parent
                    self.run_in_pane(pane, self.navigate, str(folder))

    def record_local_renames(self, renamed):
        """Keep every integrated rename in the same chronological undo history."""
        if not renamed:
            return
        self.file_undo_history().append(('rename', (
            dict(renamed), {target: fingerprint(target) for target in renamed.values()}
        )))
        self._file_redo_history = []
        self.update_kio_undo_action(services._kio_undo_available, services._kio_undo_text)
        self.update_kio_redo_action(services._kio_redo_available, services._kio_redo_text)

    def file_undo_history(self):
        if not hasattr(self, '_file_undo_history'):
            self._file_undo_history = []
        return self._file_undo_history

    def file_redo_history(self):
        if not hasattr(self, '_file_redo_history'):
            self._file_redo_history = []
        return self._file_redo_history

    def record_kio_history(self):
        self.file_undo_history().append(('kio', None))
        self._file_redo_history = []
        self.update_kio_undo_action(services._kio_undo_available, services._kio_undo_text)
        self.update_kio_redo_action(services._kio_redo_available, services._kio_redo_text)

    def apply_local_rename_history(self, undo):
        source_history = self.file_undo_history() if undo else self.file_redo_history()
        if not source_history or source_history[-1][0] != 'rename':
            return False
        mapping, signatures = source_history[-1][1]
        reverse = {target: source for source, target in mapping.items()} if undo else mapping
        try:
            if any(fingerprint(source) != signatures[source] for source in reverse):
                raise OSError(tr('Un fichier a changé depuis le renommage.'))
            # apply_renames moves media companions automatically. The history
            # records both files, but must submit each companion only once.
            from .media import companion, AUDIO_EXT, IMAGE_EXT
            from .metadata import EXTENSIONS
            implicit = {companion(source) for source, target in reverse.items()
                        if source.suffix.lower() in EXTENSIONS | AUDIO_EXT | IMAGE_EXT
                        and reverse.get(companion(source)) == companion(target)}
            plans = [Rename(source, target, signatures[source]) for source, target in reverse.items()
                     if source not in implicit]
            completed, errors = apply_renames(plans)
            if errors or len(completed) != len(reverse):
                raise OSError(tr('\n').join(errors) or tr('Le renommage n’a pas pu être annulé.'))
            new_signatures = {target: fingerprint(target) for target in reverse.values()}
        except (OSError, ValueError, KeyError) as error:
            QMessageBox.warning(self, tr('Renommage impossible'), str(error))
            self.refresh_kio_panes()
            return False
        source_history.pop()
        (self.file_redo_history() if undo else self.file_undo_history()).append(
            ('rename', (mapping, new_signatures)))
        self.update_kio_undo_action(services._kio_undo_available, services._kio_undo_text)
        self.update_kio_redo_action(services._kio_redo_available, services._kio_redo_text)
        self.refresh_kio_panes()
        return True

    def undo_remote_transfer(self):
        if self.pending_transfers() or self.directory_batch_active() or getattr(self, 'kio_directory_worker', None) is not None or getattr(self, 'kio_redo_worker', None) is not None:
            return
        if self.file_undo_history() and self.file_undo_history()[-1][0] == "main-kio":
            self.apply_main_kio_history(True)
            return
        if self.file_undo_history() and self.file_undo_history()[-1][0] == 'rename':
            self.apply_local_rename_history(True)
            return
        worker = getattr(self, 'kio_undo_worker', None)
        if worker is not None and worker.isRunning():
            return
        worker = KioUndoWorker(self)
        self.kio_undo_worker = worker
        self.kio_undo_action.setEnabled(False)

        def complete(ok, error):
            # Keep no reference to the QThread wrapper after its work is
            # complete; Qt deletes it below and a later undo must be able to
            # start a fresh worker safely.
            if getattr(self, 'kio_undo_worker', None) is worker:
                self.kio_undo_worker = None
            if self.file_undo_history() and self.file_undo_history()[-1][0] == 'kio':
                if ok:
                    self.file_redo_history().append(self.file_undo_history().pop())
                elif services._kio_history_consumed:
                    self.file_undo_history().pop()  # native command was consumed, not undone
            if not ok:
                # A cancelled/failed history operation may have changed a subset.
                self.show_activity_message(tr('Annulation non confirmée. Vérifiez les fichiers.'), 15000)
                if error and error != tr('Transfert annulé.'):
                    QMessageBox.warning(self, tr('Annulation impossible'), readable_transfer_error(error, tr('La dernière opération de fichiers n’a pas pu être annulée.')))
            self.refresh_kio_panes()
            self.update_kio_undo_action(services._kio_undo_available, services._kio_undo_text)
            self.update_kio_redo_action(services._kio_redo_available, services._kio_redo_text)

        worker.completed.connect(complete)
        worker.finished.connect(lambda: setattr(self, 'kio_undo_worker', None) if getattr(self, 'kio_undo_worker', None) is worker else None)
        worker.finished.connect(worker.deleteLater)
        self.start_runtime_worker(worker, tr('Annulation KIO'))

    def redo_kio_operation(self):
        if self.pending_transfers() or self.directory_batch_active() or getattr(self, 'kio_directory_worker', None) is not None or getattr(self, 'kio_undo_worker', None) is not None:
            return
        if self.file_redo_history() and self.file_redo_history()[-1][0] == "main-kio":
            self.apply_main_kio_history(False)
            return
        if self.file_redo_history() and self.file_redo_history()[-1][0] == 'rename':
            self.apply_local_rename_history(False)
            return
        worker = getattr(self, 'kio_redo_worker', None)
        if worker is not None and worker.isRunning():
            return
        worker = KioRedoWorker(self)
        self.kio_redo_worker = worker
        self.kio_redo_action.setEnabled(False)

        def complete(ok, error):
            if getattr(self, 'kio_redo_worker', None) is worker:
                self.kio_redo_worker = None
            if self.file_redo_history() and self.file_redo_history()[-1][0] == 'kio':
                if ok:
                    self.file_undo_history().append(self.file_redo_history().pop())
                elif services._kio_history_consumed:
                    self.file_redo_history().pop()
            if not ok:
                self.show_activity_message(tr('Rétablissement non confirmé. Vérifiez les fichiers.'), 15000)
                if error and error != tr('Transfert annulé.'):
                    QMessageBox.warning(self, tr('Rétablissement impossible'), readable_transfer_error(error, tr('La dernière opération de fichiers n’a pas pu être rétablie.')))
            self.refresh_kio_panes()
            self.update_kio_undo_action(services._kio_undo_available, services._kio_undo_text)
            self.update_kio_redo_action(services._kio_redo_available, services._kio_redo_text)

        worker.completed.connect(complete)
        worker.finished.connect(lambda: setattr(self, 'kio_redo_worker', None) if getattr(self, 'kio_redo_worker', None) is worker else None)
        worker.finished.connect(worker.deleteLater)
        self.start_runtime_worker(worker, tr('Rétablissement KIO'))

    def directory_batch_active(self):
        # The completed signal, not isRunning(), is the history boundary:
        # queued results must be recorded before another history action starts.
        return getattr(self, 'kio_directory_batch_worker', None) is not None

    def start_kio_directory_batch(self, folder, names, on_success):
        if self.directory_batch_active() or getattr(self, 'kio_directory_worker', None) is not None:
            self.show_activity_message(tr('Attendez la fin de la création de dossier.'), 5000)
            return
        worker = KioDirectoryBatchWorker(folder, names, self)
        self.kio_directory_batch_worker = worker
        self.update_kio_undo_action(services._kio_undo_available, services._kio_undo_text)
        self.update_kio_redo_action(services._kio_redo_available, services._kio_redo_text)

        def complete(created, error):
            # Record each successful native command, including partial batches.
            for _name in created:
                self.record_kio_history()
            self.kio_directory_batch_worker = None
            self.update_kio_undo_action(services._kio_undo_available, services._kio_undo_text)
            self.update_kio_redo_action(services._kio_redo_available, services._kio_redo_text)
            if error or len(created) != len(worker.names):
                self.refresh_kio_panes()
                if not self.quit_requested:
                    QMessageBox.warning(self, tr('Création impossible'), error or tr('Le dossier n’a pas pu être créé.'))
                return
            if not self.quit_requested:
                on_success()

        worker.completed.connect(complete)
        worker.finished.connect(worker.deleteLater)
        self.start_runtime_worker(worker, tr('Création de dossier'))
        return worker

    def create_kio_folder(self, name):
        if self.directory_batch_active() or getattr(self, 'kio_directory_worker', None) is not None:
            return
        pane, folder = self.bound_pane, self.folder
        worker = KioDirectoryWorker(folder, name, self)
        self.kio_directory_worker = worker
        self.new_folder_action.setEnabled(False)

        def complete(ok, error, created_name):
            self.new_folder_action.setEnabled(True)
            if not ok:
                QMessageBox.warning(self, tr('Création impossible'), readable_transfer_error(error, tr('Le dossier n’a pas pu être créé.')))
                return
            self.record_kio_history()
            self.show_activity_message(trf('Dossier « \x1f0\x1f » créé.', created_name), 5000)
            if not getattr(pane, '_closed', False) and pane.folder == folder:
                self.run_in_pane_silent(pane, self.scan)
            self.refresh_other_panes([folder])

        worker.completed.connect(complete)
        def finished():
            if getattr(self, 'kio_directory_worker', None) is worker:
                self.kio_directory_worker = None
            self.new_folder_action.setEnabled(True)

        worker.finished.connect(finished)
        worker.finished.connect(worker.deleteLater)
        self.start_runtime_worker(worker, tr('Création de dossier'))

    def update_kio_undo_action(self, available, text=''):
        action = getattr(self, 'kio_undo_action', None)
        if action is None:
            return
        if self.directory_batch_active():
            action.setEnabled(False)
            return
        if self.file_undo_history() and self.file_undo_history()[-1][0] == 'rename':
            action.setEnabled(True)
            action.setToolTip(tr('Annuler le dernier renommage intégré.'))
            return
        action.setEnabled(bool(available) or bool(self.file_undo_history()))
        action.setToolTip(trf('Annule la dernière opération de fichiers : \x1f0\x1f', text) if available and text and 'KIO' not in text.upper() else tr('Annule la dernière opération de fichiers.'))

    def update_kio_redo_action(self, available, text=''):
        action = getattr(self, 'kio_redo_action', None)
        if action is None:
            return
        if self.directory_batch_active():
            action.setEnabled(False)
            return
        if self.file_redo_history() and self.file_redo_history()[-1][0] == 'rename':
            action.setEnabled(True)
            action.setToolTip(tr('Rétablir le dernier renommage intégré.'))
            return
        action.setEnabled(bool(available) or bool(self.file_redo_history()))
        action.setToolTip(trf('Rétablit la dernière opération de fichiers : \x1f0\x1f', text) if available and text and 'KIO' not in text.upper() else tr('Rétablit la dernière opération de fichiers.'))

    @staticmethod
    def pane_affected_by_deletion(folder, sources, operation):
        """Find listings touched by a delete/trash job, including Trash views."""
        pane_url = QUrl(str(folder))
        source_urls = [QUrl(str(source)) for source in sources]
        if pane_url.scheme().casefold() == 'trash':
            return operation == 'trash' or any(
                url.scheme().casefold() == 'trash' for url in source_urls)
        if not folder:
            return False
        if pane_url.scheme() and not pane_url.isLocalFile():
            pane_location = pane_url.path().rstrip('/') or '/'
            for url in source_urls:
                if url.scheme() != pane_url.scheme() or url.authority() != pane_url.authority():
                    continue
                source_location = url.path().rstrip('/') or '/'
                if (source_location == pane_location
                        or source_location.startswith(pane_location.rstrip('/') + '/')
                        or pane_location.startswith(source_location.rstrip('/') + '/')):
                    return True
            return False
        pane_path = Path(pane_url.toLocalFile() if pane_url.isLocalFile() else folder).absolute()
        for url in source_urls:
            if not url.isLocalFile():
                continue
            source_path = Path(url.toLocalFile()).absolute()
            if (pane_path == source_path.parent or pane_path in source_path.parents
                    or pane_path == source_path or source_path in pane_path.parents):
                return True
        return False

    def refresh_kio_panes(self, sources=None, operation=None):
        """Apply deletions to visible rows; refresh listings with unknown changes."""
        if sources is not None and operation in ('trash', 'delete'):
            self.reconcile_deleted_panes(sources, operation)
            return
        original = self.bound_pane
        for pane in self.panes:
            if not pane.folder:
                continue
            self.queue_pane_rescan(pane)
        if self.bound_pane is not original:
            self.bind_pane(original)

    def reconcile_deleted_panes(self, sources, operation):
        """Remove confirmed missing local entries without resetting either view."""
        self.capture_pane()
        local = [Path(url.toLocalFile()).absolute() for source in sources
                 if (url := QUrl(str(source))).isLocalFile()]
        for pane in self.panes:
            if not pane.folder or not self.pane_affected_by_deletion(pane.folder, sources, operation):
                continue
            location = QUrl(str(pane.folder))
            # KIO chooses Trash entry names and remote listings; only their
            # listing job can tell us exactly which rows to display.
            if (location.scheme() and not location.isLocalFile()) or pane.scanning or pane.search_active or self.recursive.isChecked():
                self.queue_pane_rescan(pane)
                continue
            folder = Path(location.toLocalFile() if location.isLocalFile() else pane.folder).absolute()
            if any(folder == source or source in folder.parents for source in local):
                destination = folder
                while not destination.is_dir() and destination != destination.parent:
                    destination = destination.parent
                self.run_in_pane(pane, self.navigate, str(destination))
                continue
            missing = {source for source in local if source.parent == folder
                       and not source.exists() and not source.is_symlink()}
            if missing:
                pane.model.remove_paths(missing)
                self.run_in_pane_silent(pane, self.update_summary)

    def remember_transfer_selection(self, sources, destination, operation):
        """Keep arrivals selected after KIO's destination listing is rebuilt."""
        if operation in ('trash', 'delete', 'restore'):
            return
        target = QUrl(str(destination))
        named_target = operation in ('copyas', 'moveas')
        parent = QUrl(target)
        if named_target:
            parent.setPath(target.path().rstrip('/').rsplit('/', 1)[0] or '/')
        names = ({target.path().rstrip('/').rsplit('/', 1)[-1]} if named_target else
                 {QUrl(str(source)).path().rstrip('/').rsplit('/', 1)[-1] for source in sources})
        names.discard('')
        if not names:
            return
        for pane in self.panes:
            if not pane.folder:
                continue
            folder = QUrl.fromLocalFile(str(pane.folder)) if not Location.from_value(pane.folder).is_uri else QUrl(str(pane.folder))
            if (folder.scheme(), folder.authority(), folder.path().rstrip('/')) != (parent.scheme(), parent.authority(), parent.path().rstrip('/')):
                continue
            pending = getattr(pane, 'pending_transfer_selection', None)
            if pending is None or pending[0] != pane.folder:
                pending = (pane.folder, set())
                pane.pending_transfer_selection = pending
            pending[1].update(names)

    def update_local_kio_transfer(self, sources, destination, operation, existing_target=False):
        """Patch direct children as they arrive, like Dolphin's item listing."""
        if operation not in ('copy', 'move', 'copyas', 'moveas', 'link') or existing_target:
            return False
        urls = [QUrl(str(source)) for source in sources]
        target_url = QUrl(str(destination))
        if not target_url.isLocalFile() or not all(url.isLocalFile() for url in urls):
            return False
        if self.recursive.isChecked():
            return False
        if any(pane.scanning for pane in self.panes):
            return False
        named = operation in ('copyas', 'moveas')
        destination_path = Path(target_url.toLocalFile())
        moved = {Path(url.toLocalFile()): (destination_path if named else destination_path / Path(url.toLocalFile()).name)
                 for url in urls}
        if not all(target.exists() or target.is_symlink() for target in moved.values()):
            return False
        self.update_transfer_panes(SimpleNamespace(moved=moved, cancelled=False), operation in ('copy', 'copyas', 'link'))
        self.watch_visible_directories()
        return True

    @staticmethod
    def paths_cross_filesystems(paths, destination):
        """Detect transfers that the local rename worker cannot undo."""
        try:
            destination_device = Path(destination).stat().st_dev
            return any(Path(source).parent.stat().st_dev != destination_device for source in paths)
        except OSError:
            return False

    def start_kio_transfer(self, sources, destination, move=False, clipboard_guard=None, operation=None, on_success=None, before_refresh=None, on_copy_required=None):
        """Run a native KIO job and refresh the affected pane listings."""
        label, failure, success = transfer_labels(operation or ('move' if move else 'copy'))
        if not services.tool_path(tr('mirivue-kio-service')):
            QMessageBox.warning(self, label + tr(' impossible'), tr('Le service KIO nécessaire à l’annulation de cette opération est indisponible.'))
            return None
        # Record the collision *before* KIO presents its overwrite dialog.
        had_collision = cancelled_existing_file_conflict(sources, destination, '')
        target_url = QUrl(str(destination))
        existing_target = False
        if target_url.isLocalFile():
            target_path = Path(target_url.toLocalFile())
            named = operation in ('copyas', 'moveas')
            candidates = [target_path if named else target_path / QUrl(str(source)).path().rstrip('/').rsplit('/', 1)[-1]
                          for source in sources]
            existing_target = any(candidate.exists() or candidate.is_symlink() for candidate in candidates)
        worker = KioTransferWorker(sources, destination, move=move, operation=operation)
        job = self.register_kio_transfer(worker, sources, destination, worker.operation, label)

        def complete(ok, error):
            recovery_id = getattr(worker, 'recovery_id', None)
            if recovery_id:
                job['recovery_id'] = recovery_id
            if not ok and getattr(worker, 'requires_copy', False) and not worker.cancelled:
                self.finish_kio_transfer(job, False, tr('Déplacement non démarré.'), True)
                # A native guard rejected the operation before any write.
                # A copy is a distinct, expressly authorised job: never run
                # the move completion callbacks or consume the cut clipboard.
                if worker.operation == 'moveas' and before_refresh is not None:
                    self.show_activity_message(tr('Renommage non démarré : le même volume n’a pas pu être établi.'), 15000)
                    return
                copy_operation = 'copyas' if worker.operation == 'moveas' else 'copy'
                def offer_copy():
                    if self.transfer_quitting:
                        return
                    box = QMessageBox(QMessageBox.Icon.Warning, tr('Copie avec source conservée'),
                                      tr('Le même volume n’a pas pu être établi. Pour éviter une perte de données, Mirivue peut copier les éléments sans supprimer les originaux. Vérifiez la copie avant toute suppression manuelle.'),
                                      QMessageBox.StandardButton.Cancel, self)
                    copy_button = box.addButton(tr('Copier sans supprimer'), QMessageBox.ButtonRole.AcceptRole)
                    box.setDefaultButton(QMessageBox.StandardButton.Cancel)
                    box.exec()
                    if box.clickedButton() is copy_button:
                        if on_copy_required is not None:
                            on_copy_required()
                        else:
                            self.start_kio_transfer(sources, destination, move=False,
                                                    operation=copy_operation)
                # Allow the prior worker to unwind before starting a new one.
                QTimer.singleShot(0, offer_copy)
                return
            if getattr(worker, 'partial_transfer', False):
                message = (tr('Extraction incomplète : des éléments ont été ignorés. L’archive est conservée.')
                           if worker.operation == 'extract' else tr('Transfert incomplet : des éléments ont été ignorés.'))
                self.finish_kio_transfer(job, False, message)
                # Keep native undo for the subset that actually completed.
                self.record_kio_history()
                self.show_activity_message(message, 15000)
                self.refresh_kio_panes(sources, operation)
                return
            if ok and getattr(worker, 'recovery_uncertain', False):
                message = tr('Transfert non confirmé : vérifiez la source et la destination dans Opérations.')
                self.finish_kio_transfer(job, False, message)
                self.record_kio_history()
                self.show_activity_message(message, 15000)
                self.refresh_kio_panes(sources, operation)
                return
            cancelled = not ok and (worker.cancelled or error == tr('Transfert annulé.') or
                        (had_collision and cancelled_existing_file_conflict(sources, destination, error)))
            if ok and getattr(worker, 'partial_move', False):
                message = tr('Déplacement incomplet : des éléments restent à la source. Vérifiez les fichiers.')
                self.finish_kio_transfer(job, False, message)
                # The native operation may still have moved other entries and
                # recorded those in its own undo stack.
                self.record_kio_history()
                self.show_activity_message(message, 15000)
                self.refresh_kio_panes(sources, operation)
                return
            message = tr('Transfert annulé.') if cancelled else success if ok else readable_transfer_error(error, failure)
            self.finish_kio_transfer(job, ok, message, cancelled)
            if not ok:
                if cancelled:
                    self.show_activity_message(tr('Transfert annulé.'), 5000)
                    self.refresh_kio_panes(sources, operation)
                    return
                message = readable_transfer_error(error, failure)
                # The KIO job already has a KDE UI delegate with automatic
                # error handling. Keep the details in the window without
                # raising another dialog or an urgent desktop notification.
                self.show_activity_message(message, 15000)
                self.refresh_kio_panes(sources, operation)
                return
            if clipboard_guard:
                self.clear_cut_clipboard(clipboard_guard)
            if (operation or ('move' if move else 'copy')) not in ('delete', 'restore'):
                self.record_kio_history()
            self.show_activity_message(success, 5000)
            if before_refresh is not None:
                before_refresh()
            transfer_operation = operation or ('move' if move else 'copy')
            if not self.update_local_kio_transfer(sources, destination, transfer_operation, existing_target):
                self.remember_transfer_selection(sources, destination, transfer_operation)
                self.refresh_kio_panes(sources, operation)
            if on_success is not None:
                # Let this worker's completion unwind before starting a
                # possible follow-up KIO job, such as trashing an archive.
                if not self.transfer_quitting and not worker.cancelled:
                    QTimer.singleShot(0, on_success)

        worker.completed.connect(complete)
        worker.finished.connect(worker.deleteLater)
        self.start_runtime_worker(worker, label)
        return worker

    def start_kio_planned_transfers(self, plans, copy_only=False, clipboard_guard=None):
        """Apply explicitly named destinations in order, each with KIO undo."""
        from .media import companion, AUDIO_EXT, IMAGE_EXT
        from .metadata import EXTENSIONS
        expanded = list(plans)
        selected_sources = {source for source, _target in expanded}
        for source, target in plans:
            side = companion(source)
            if (source.is_file() and source.suffix.lower() in EXTENSIONS | AUDIO_EXT | IMAGE_EXT
                    and side.is_file() and not side.is_symlink() and side not in selected_sources):
                expanded.append((side, companion(target)))
                selected_sources.add(side)
        if (len({target for _source, target in expanded}) != len(expanded)
                or any(exists(target) for _source, target in expanded)):
            QMessageBox.warning(self, tr('Destination indisponible'), tr('Un nom de destination existe déjà. Aucun transfert démarré.'))
            return None
        if self.transfers_locked([path for pair in expanded for path in pair]):
            QMessageBox.information(self, tr('Transfert en cours'), tr('Un élément est déjà réservé par un transfert.'))
            return None

        def next_transfer(index, copying=copy_only):
            if index == len(expanded):
                if clipboard_guard and not copying:
                    self.clear_cut_clipboard(clipboard_guard)
                return
            source, target = expanded[index]
            return self.start_kio_transfer(
                [QUrl.fromLocalFile(str(source)).toString()],
                QUrl.fromLocalFile(str(target)).toString(),
                move=not copying, operation='copyas' if copying else 'moveas',
                on_success=lambda: next_transfer(index + 1, copying),
                # If a later explicitly named target is on another volume,
                # finish the remaining batch as copies, not as moves.
                on_copy_required=lambda: next_transfer(index, True),
            )

        return next_transfer(0)

    def allow_drop_destination(self, paths, destination):
        """Validate local, remote and Trash targets without treating URLs as paths."""
        local_paths = [Path(path) for path in paths if not Location.from_value(path).is_uri]
        if self.scanning or not paths or (local_paths and self.movement_locked(local_paths)):
            return False
        location = Location.from_value(destination)
        if location.is_uri:
            scheme = QUrl(str(destination)).scheme().casefold()
            if scheme in {'zip', 'tar', 'sevenz', 'ar', 'recentlyused', 'timeline', 'search'}:
                return False
            return bool(services.tool_path(tr('mirivue-kio-service')) or services.tool_path(tr('mirivue-kio-transfer')))
        if len(local_paths) != len(paths):
            return bool(services.tool_path(tr('mirivue-kio-service')) or services.tool_path(tr('mirivue-kio-transfer')))
        return self.allow_place_drop(local_paths, Path(destination))

    def drop_operation(self, paths, destination, operation):
        """Perform a drop with the same KIO operations exposed by Dolphin."""
        if operation in (tr('link'), tr('trash')):
            sources = [kio_source_url(path) for path in paths]
            target = tr('trash:/') if operation == tr('trash') else Location.from_value(destination).uri
            return self.start_kio_transfer(sources, target, operation=operation)
        return self.move_entries(paths, destination, confirmed=True, copy_only=operation == tr('copy'))

    def selected_entries(self):
        paths = [self.row(i).path for i in self.selected_indexes()]
        local = normalize_sources(path for path in paths if not Location.from_value(path).is_uri)
        remote = dict.fromkeys(str(path) for path in paths if Location.from_value(path).is_uri)
        return [*local, *remote]

    def associated_entries(self, paths):
        tr('Find only low-risk, same-name companion files in the same directory.')
        chosen = set(normalize_sources(paths))
        related = []
        video = {tr('.mkv'), tr('.mp4'), tr('.m4v'), tr('.mov'), tr('.avi'), tr('.webm'), tr('.ogv'), tr('.flv'), tr('.wmv'), tr('.mpeg'), tr('.mpg')}
        images = {tr('.jpg'), tr('.jpeg'), tr('.png'), tr('.tif'), tr('.tiff'), tr('.webp'), tr('.dng'), tr('.cr2'), tr('.cr3'), tr('.nef'), tr('.arw'), tr('.raf'), tr('.orf'), tr('.rw2')}
        raw = {tr('.dng'), tr('.cr2'), tr('.cr3'), tr('.nef'), tr('.arw'), tr('.raf'), tr('.orf'), tr('.rw2')}
        for source in chosen:
            if not source.is_file() or source.suffix.lower() == tr('.xmp'):
                continue
            stem = source.stem
            suffix = source.suffix.lower()
            candidates = []
            if suffix in video:
                candidates += [source.with_name(stem + tail) for tail in (tr('.srt'), tr('.ass'), tr('.ssa'), tr('.vtt'), tr('.sub'), tr('.idx'), tr('.nfo'), tr('.cue'), tr('.chapters.xml'))]
            if suffix in images:
                candidates += [source.with_name(stem + tail) for tail in sorted(images | raw)]
            if suffix in {tr('.mp3'), tr('.flac'), tr('.ogg'), tr('.oga'), tr('.opus'), tr('.m4a'), tr('.m4b'), tr('.wav'), tr('.aif'), tr('.aiff')}:
                candidates += [source.with_name(stem + tail) for tail in (tr('.jpg'), tr('.jpeg'), tr('.png'))]
            for candidate in candidates:
                if candidate not in chosen and candidate not in related and candidate.is_file() and (not candidate.is_symlink()):
                    related.append(candidate)
        return related

    def choose_associated_entries(self, paths, operation, include_xmp=False):
        paths = list(paths)
        if any(Location.from_value(path).is_uri for path in paths):
            # Companion discovery is local. Never turn a KIO URL into a Path.
            return list(dict.fromkeys(paths))
        paths = normalize_sources(paths)
        related = self.associated_entries(paths)
        if include_xmp:
            from .media import companion, AUDIO_EXT, IMAGE_EXT
            from .metadata import EXTENSIONS
            for path in paths:
                if not path.is_file() or path.suffix.lower() not in EXTENSIONS | AUDIO_EXT | IMAGE_EXT:
                    continue
                side = companion(path)
                if side.is_file() and not side.is_symlink() and side not in paths and side not in related:
                    related.append(side)
        if not related:
            return paths
        box = QMessageBox(self)
        box.setWindowTitle(tr('Fichiers associés détectés'))
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(trf('\x1f0\x1f fichier(s) associé(s) ont été trouvé(s). Les inclure dans cette opération de \x1f1\x1f ?', len(related), operation))
        if include_xmp:
            visible = [str(path) for path in related[:8]]
            if len(related) > len(visible):
                visible.append(trf('… et \x1f0\x1f autre(s) dans Détails.', len(related) - len(visible)))
            box.setInformativeText(tr('Fichiers supplémentaires proposés :\n') + tr('\n').join(visible))
        else:
            box.setInformativeText(tr('Les fichiers XMP sont traités automatiquement. Cette proposition concerne notamment les sous-titres, fichiers NFO, chapitres et images RAW/JPEG de même nom.'))
        box.setDetailedText(tr('\n').join((str(path) for path in related)))
        include = box.addButton(tr('Inclure les fichiers associés'), QMessageBox.ButtonRole.AcceptRole)
        only = box.addButton(tr('Fichier(s) sélectionné(s) seulement'), QMessageBox.ButtonRole.ActionRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        cancel.setText(tr('Annuler'))
        box.setDefaultButton(only if include_xmp else include)
        box.exec()
        if box.clickedButton() is include:
            return normalize_sources([*paths, *related])
        if box.clickedButton() is only:
            return paths
        return None

    def select_associated_entries(self, paths):
        from PySide6.QtCore import QItemSelectionModel
        wanted = set(normalize_sources([*paths, *self.associated_entries(paths)]))
        selected = 0
        for row, entry in enumerate(self.model.rows):
            if entry.path not in wanted:
                continue
            index = map_file_index(self.proxy, self.model.index(row, 0))
            if index.isValid():
                self.active_view().selectionModel().select(index, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
                selected += 1
        self.show_activity_message(trf('\x1f0\x1f élément(s) sélectionné(s), y compris les fichiers associés visibles.', selected), 6000)

    def movement_locked(self, paths):
        if getattr(self, tr('move_worker'), None) is not None:
            return True
        if hasattr(self, tr('media_locked')) and self.media_locked(paths):
            return True
        jobs = ([self.active_job] if self.active_job else []) + self.job_queue
        if self.transfers_locked(paths):
            return True
        if not jobs or not paths:
            return False
        requested = set(paths)
        if any((requested & job[tr('paths')] for job in jobs)):
            return True
        indexes = []
        for job in jobs:
            index = job.get(tr('_locks'))
            if index is None:
                if len(job[tr('paths')]) > 64:
                    return True
                used = {Path(p).resolve() for p in job[tr('paths')]}
                index = (used, {parent for p in used for parent in p.parents})
                job[tr('_locks')] = index
            indexes.append(index)
        for path in paths:
            p = Path(path).resolve()
            for used, parents in indexes:
                if p in used or p in parents or any((parent in used for parent in p.parents)):
                    return True
        return False

    def start_file_drag(self, view):
        paths = self.selected_entries()
        if not paths or self.scanning or self.movement_locked(paths):
            return
        mime = QMimeData()
        mime.setUrls([QUrl(str(p)) if Location.from_value(p).is_uri else QUrl.fromLocalFile(str(p)) for p in paths])
        mime.setData(tr('application/x-mirivue-files'), b'1')
        drag = QDrag(view)
        drag.setMimeData(mime)
        self.decorate_drag(drag, paths)
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction, Qt.DropAction.MoveAction)

    def allow_place_drop(self, paths, destination):
        destination = Path(destination)
        if self.scanning or not destination.is_dir() or self.movement_locked(paths):
            return False
        target = destination.resolve()
        return not any((p.resolve() == target or (p.is_dir() and (not p.is_symlink()) and (p.resolve() in target.parents)) for p in paths))

    def group_selected(self):
        paths = self.selected_entries()
        if not paths:
            return
        if self.scanning or self.directory_batch_active() or self.movement_locked(paths):
            QMessageBox.information(self, tr('Opération en cours'), tr('Attendez la fin du traitement des fichiers sélectionnés.'))
            return
        suggestion = suggest_folder(paths)
        while True:
            name, ok = QInputDialog.getText(self, tr('Déplacer vers le nouveau dossier'), trf('Nom du dossier à créer dans :\n\x1f0\x1f\nLes \x1f1\x1f éléments sélectionnés y seront déplacés.', self.folder, len(paths)), text=suggestion)
            if not ok:
                return
            suggestion = name
            if not valid_name(name):
                QMessageBox.warning(self, tr('Nom invalide'), invalid_name_reason(name))
                continue
            target = Path(self.folder) / name
            if target.exists() or target.is_symlink():
                QMessageBox.information(self, tr('Dossier déjà présent'), tr('Choisissez un autre nom. Le dossier existant reste inchangé.'))
                continue
            pane, folder = self.bound_pane, self.folder

            def move_after_creation():
                if getattr(pane, '_closed', False) or pane.folder != folder:
                    self.show_activity_message(tr('Dossier créé. Le déplacement n’a pas été démarré.'), 5000)
                    self.refresh_kio_panes()
                    return
                self.run_in_pane(pane, lambda: self.move_entries(paths, target, confirmed=True))

            # KIO owns mkdir and its undo; use the worker for the lock wait.
            # The directory remains undoable even if the transfer fails.
            return self.start_kio_directory_batch(folder, [name], move_after_creation)

    def plan_moves(self, paths, destination, copy_only=False):
        plans = []
        reserved = {target for job in self.pending_transfers() for _, target in job[tr('plans')]}
        for source in normalize_sources(paths):
            if source.parent.resolve() == destination.resolve() and (not copy_only):
                continue
            target = destination / source.name
            while exists(target) or target in reserved:
                name, ok = QInputDialog.getText(self, tr('Nom déjà utilisé'), trf('« \x1f0\x1f » existe déjà dans la destination.\nSaisissez un autre nom, ou Annuler pour ignorer cet élément.', target.name), text=target.name)
                if not ok:
                    target = None
                    break
                if not valid_name(name):
                    QMessageBox.warning(self, tr('Nom invalide'), invalid_name_reason(name))
                    continue
                target = destination / name
            if target is not None:
                plans.append((source, target))
                reserved.add(target)
        return plans

    def move_entries(self, paths, destination, confirmed=False, copy_only=False, plans_override=None, clipboard_guard=None):
        raw_paths = list(paths or [])
        raw_destination = str(destination)
        if any(Location.from_value(path).is_uri for path in [*raw_paths, raw_destination]):
            if not raw_paths:
                return
            if not confirmed and not copy_only:
                answer = QMessageBox.question(self, tr('Déplacer la sélection'), trf('Déplacer 0 élément(s) vers :\n1', len(raw_paths), raw_destination), QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
            sources = [kio_source_url(path) for path in raw_paths]
            destination_uri = Location.from_value(raw_destination).uri
            return self.start_kio_transfer(sources, destination_uri, move=not copy_only, clipboard_guard=clipboard_guard)
        paths = normalize_sources(paths)
        destination = Path(destination)
        if plans_override is None:
            paths = self.choose_associated_entries(paths, tr('copie') if copy_only else tr('déplacement'))
            if paths is None:
                return
        if not paths or not self.allow_place_drop(paths, destination):
            QMessageBox.warning(self, tr('Déplacement indisponible'), tr('La destination est inaccessible, se trouve dans un dossier sélectionné, ou un élément est utilisé par un traitement.'))
            return
        if not confirmed and (not copy_only) and (QMessageBox.question(self, tr('Déplacer la sélection'), trf('Déplacer \x1f0\x1f élément(s) vers :\n\x1f1\x1f\n\nLes éléments quitteront leur emplacement actuel.', len(paths), destination), QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes):
            return
        if plans_override is None:
            from .media import companion, AUDIO_EXT, IMAGE_EXT
            from .metadata import EXTENSIONS
            sources = list(paths)
            for path in paths:
                side = companion(path)
                if (path.is_file() and path.suffix.lower() in EXTENSIONS | AUDIO_EXT | IMAGE_EXT
                        and side.is_file() and not side.is_symlink() and side not in sources):
                    sources.append(side)
            if self.transfers_locked([*sources, *(destination / source.name for source in sources)]):
                QMessageBox.information(self, tr('Transfert en cours'), tr('Un élément est déjà réservé par un transfert.'))
                return
            return self.start_kio_transfer(
                [QUrl.fromLocalFile(str(source)).toString() for source in sources],
                QUrl.fromLocalFile(str(destination)).toString(),
                move=not copy_only, clipboard_guard=clipboard_guard,
            )
        plans = plans_override if plans_override is not None else self.plan_moves(paths, destination, copy_only)
        if not plans:
            return
        if not self.allow_place_drop(paths, destination):
            return
        return self.start_kio_planned_transfers(plans, copy_only, clipboard_guard)

