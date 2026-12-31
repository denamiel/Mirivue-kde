# SPDX-FileCopyrightText: 2026 Mirivue contributors
# SPDX-License-Identifier: MIT
"""One KIO inventory for ordinary local/remote folders and background updates."""
from pathlib import Path
from PySide6.QtCore import QThread, Signal, QUrl
from .platform_services import services
from .file_visibility import kio_is_hidden
from .metadata import entry_stat


def local_entries(folder, cancelled=lambda: False):
    entries = services.list_kio_location(QUrl.fromLocalFile(str(Path(folder).absolute())).toString(),
                                         cancelled=cancelled)
    if entries is None:
        if cancelled(): raise InterruptedError()
        raise OSError(f'Impossible de lire le dossier : {folder}')
    yield from local_items(entries, cancelled)


def local_items(entries, cancelled):
    for item in entries:
        if cancelled(): raise InterruptedError()
        url = QUrl(str(item.get('url', '')))
        if not url.isLocalFile(): continue
        yield Path(url.toLocalFile()), bool(item.get('directory')), kio_is_hidden(item)


def directory_snapshot(folder, cancelled=lambda: False):
    """Keep exact nanosecond signatures; all filesystem reads stay off the GUI."""
    result = {}
    try:
        for path, is_dir, hidden in local_entries(folder, cancelled):
            try:
                info = entry_stat(path)       # keeps dangling symlinks visible
                result[path] = (is_dir, info.st_mtime_ns, info.st_size, hidden)
            except OSError:
                continue
    except OSError:
        return None
    return result


def directory_snapshot_delta(folder, baseline, paths, cancelled=lambda: False):
    """Read only named children; invalidate if the hidden-file policy changed."""
    from .file_visibility import hidden_names, local_is_hidden
    from stat import S_ISDIR
    if baseline is None:
        return directory_snapshot(folder, cancelled)
    marker = Path(folder) / '.hidden'
    names = hidden_names(folder)

    def signature(path):
        try:
            info = entry_stat(path)
        except FileNotFoundError:
            return None
        return (S_ISDIR(info.st_mode), info.st_mtime_ns, info.st_size,
                local_is_hidden(path, names))

    try:
        if signature(marker) != baseline.get(marker):
            return directory_snapshot(folder, cancelled)
        updated = dict(baseline)
        for path in paths:
            if cancelled():
                raise InterruptedError()
            value = signature(path)
            if value is None:
                updated.pop(path, None)
            else:
                updated[path] = value
        # A concurrent .hidden replacement can change visibility for any row.
        if signature(marker) != baseline.get(marker):
            return directory_snapshot(folder, cancelled)
        return updated
    except InterruptedError:
        raise
    except OSError:
        return directory_snapshot(folder, cancelled)


class DirectorySnapshotWorker(QThread):
    def __init__(self, folders, deltas=None):
        super().__init__()
        self.folders = dict(folders)
        self.deltas = dict(deltas or {})
        self.snapshots = {}

    def run(self):
        try:
            for folder in self.folders:
                if self.isInterruptionRequested(): return
                paths = self.deltas.get(folder)
                if paths is None:
                    self.snapshots[folder] = directory_snapshot(folder, self.isInterruptionRequested)
                else:
                    self.snapshots[folder] = directory_snapshot_delta(
                        folder, self.folders[folder], paths, self.isInterruptionRequested)
        except InterruptedError:
            return
