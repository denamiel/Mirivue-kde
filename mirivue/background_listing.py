"""Background directory search, media row discovery, and folder size tasks."""
import os
import fnmatch
import codecs
from collections import deque
from pathlib import Path
from PySide6.QtCore import QThread, Signal, QUrl
from .duration_queue import DurationQueue
from .i18n import tr, trf
from .metadata import EXTENSIONS, basic_entry, update_modification
from .file_visibility import hidden_names, local_is_hidden, kio_is_hidden

class RecursiveSearchWorker(QThread):
    """Search names below one local folder without blocking the interface."""
    listed = Signal(object)
    progress = Signal(int, int, str)
    notice = Signal(str)

    def __init__(self, folder, query, recursive=True, show_hidden=False, kind='all', content=False):
        super().__init__()
        self.folder = Path(folder)
        self.query = str(query).casefold().strip()
        self.recursive = bool(recursive)
        self.show_hidden = bool(show_hidden)
        self.kind = str(kind or 'all')
        self.content = bool(content)
        self.cancelled = False
        self.scanned = 0
        self.found = 0

    def cancel(self):
        self.cancelled = True
        self.requestInterruption()

    def accepts(self, path, is_dir):
        if self.query:
            name = path.name.casefold()
            name_matches = (fnmatch.fnmatchcase(name, self.query) if any(c in self.query for c in '*?[')
                            else self.query in name)
            if self.content:
                if is_dir or not self.content_matches(path):
                    return False
            elif not name_matches:
                return False
        if self.kind == 'folders':
            return is_dir
        if self.kind == 'files':
            return not is_dir
        if is_dir:
            return self.kind == 'all'
        if self.kind == 'all':
            return True
        from .media import expected_kind
        media_kind = expected_kind(path)
        if self.kind in ('video', 'audio', 'image'):
            return media_kind == tr(self.kind)
        return self.kind == 'other' and media_kind == tr('other')

    def content_matches(self, path):
        """Search bounded, readable local files without loading them into memory."""
        try:
            if path.stat().st_size > 16 * 1024 * 1024:
                return False
            needle = self.query
            decoder = codecs.getincrementaldecoder('utf-8')('strict')
            with path.open('rb') as stream:
                previous = ''
                while not self.isInterruptionRequested():
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    if b'\0' in chunk:
                        return False
                    data = previous + decoder.decode(chunk).casefold()
                    if needle in data:
                        return True
                    previous = data[-(len(needle) - 1):] if len(needle) > 1 else ''
        except (OSError, UnicodeError):
            return False
        return False

    def run(self):
        batch = []

        def send():
            nonlocal batch
            if batch:
                self.listed.emit(batch)
                batch = []

        def walk_error(error):
            self.notice.emit(str(error))

        try:
            for root, dirs, files in os.walk(self.folder, onerror=walk_error, followlinks=False):
                if self.isInterruptionRequested():
                    return
                hidden = hidden_names(root)
                if not self.show_hidden:
                    dirs[:] = [name for name in dirs if not local_is_hidden(Path(root) / name, hidden)]
                    files = [name for name in files if not local_is_hidden(Path(root) / name, hidden)]
                entries = [(name, True) for name in dirs] + [(name, False) for name in files]
                for name, is_dir in entries:
                    if self.isInterruptionRequested():
                        return
                    path = Path(root) / name
                    self.scanned += 1
                    if not self.accepts(path, is_dir):
                        continue
                    try:
                        row = (basic_entry(path, True, hidden=local_is_hidden(path, hidden)) if is_dir
                               else listed_media_entry(path, self.isInterruptionRequested, hidden=local_is_hidden(path, hidden)))
                        update_modification(row)
                        relative_parent = path.parent.relative_to(self.folder)
                        location = tr('.') if not relative_parent.parts else str(relative_parent)
                        row.values[12] = location
                        row.sort_values[12] = location.casefold()
                        batch.append(row)
                        self.found += 1
                    except (OSError, ValueError, TimeoutError):
                        continue
                    if len(batch) >= 128:
                        send()
                    if self.scanned % 256 == 0:
                        self.progress.emit(self.scanned, self.found, str(path.parent))
                if not self.recursive:
                    break
            send()
            self.progress.emit(self.scanned, self.found, str(self.folder))
        except Exception as error:
            self.notice.emit(str(error))


class KioRemoteSearchWorker(RecursiveSearchWorker):
    """Search remote names using the same KIO listing backend as the folder view."""

    def __init__(self, location, query, **kwargs):
        super().__init__(location, query, **kwargs)
        self.location = str(location)

    def remote_items(self, location):
        from .platform_services import services
        try:
            for batch in services.inventory_batches(location, self.isInterruptionRequested):
                yield from batch
        except OSError:
            if not self.isInterruptionRequested():
                self.notice.emit(trf('Impossible de lire : \x1f0\x1f', QUrl(location).toDisplayString()))

    def search_items(self):
        from .platform_services import services
        from urllib.parse import quote
        if self.recursive and QUrl(self.location).scheme() in ('smb', 'sftp'):
            try:
                for batch in services.recursive_inventory_batches(
                        self.location, self.isInterruptionRequested, self.show_hidden):
                    for item in batch:
                        yield item, str(item.get('relativeParent', '.'))
            except OSError:
                if not self.isInterruptionRequested():
                    self.notice.emit(trf('Impossible de lire : \x1f0\x1f', QUrl(self.location).toDisplayString()))
            return
        # Special KIO URLs and local file:// retain their established visibility
        # policy, including the local .hidden file.
        pending = deque([(self.location, '.')])
        seen = set()
        while pending and not self.isInterruptionRequested():
            location, relative = pending.popleft()
            if location in seen:
                continue
            seen.add(location)
            for item in self.remote_items(location):
                if self.isInterruptionRequested():
                    return
                name = str(item.get('name', ''))
                if not name or (not self.show_hidden and kio_is_hidden(item)):
                    continue
                if not item.get('url'):
                    item = dict(item, url=location.rstrip('/') + '/' + quote(name))
                if item.get('directory') and self.recursive and not item.get('link'):
                    pending.append((item['url'], name if relative == '.' else relative + '/' + name))
                yield item, relative

    def run(self):
        from .metadata import remote_entry
        from .media import AUDIO_EXT, IMAGE_EXT
        batch = []
        for item, relative in self.search_items():
            if self.isInterruptionRequested():
                return
            name = str(item.get('name', ''))
            url = str(item.get('url', ''))
            if not name or not url or (not self.show_hidden and kio_is_hidden(item)):
                continue
            is_dir = bool(item.get('directory'))
            self.scanned += 1
            if self.scanned % 256 == 0:
                self.progress.emit(self.scanned, self.found, QUrl(self.location).toDisplayString())
            matched = (fnmatch.fnmatchcase(name.casefold(), self.query)
                       if any(c in self.query for c in '*?[') else self.query in name.casefold())
            if self.query and not matched:
                continue
            suffix = Path(name).suffix.lower()
            media_kind = ('video' if suffix in EXTENSIONS else 'audio' if suffix in AUDIO_EXT
                          else 'image' if suffix in IMAGE_EXT else 'other')
            if self.kind == 'folders' and not is_dir or self.kind == 'files' and is_dir:
                continue
            if self.kind in ('video', 'audio', 'image', 'other') and (is_dir or media_kind != self.kind):
                continue
            row = remote_entry(url, name, is_dir, item.get('size', 0), item.get('modified', 0), item.get('mime', ''),
                               accessed=item.get('accessed', 0), original_path=item.get('originalPath', ''),
                               deleted=item.get('deleted', ''), local_path=item.get('localPath', ''),
                               hidden=kio_is_hidden(item), real_name=item.get('realName', ''),
                               remote_link=bool(item.get('link')))
            row.values[12] = relative
            row.sort_values[12] = relative.casefold()
            batch.append(row)
            self.found += 1
            if len(batch) >= 128:
                self.listed.emit(batch)
                batch = []
        if batch and not self.isInterruptionRequested():
            self.listed.emit(batch)
        self.progress.emit(self.scanned, self.found, QUrl(self.location).toDisplayString())


def listed_media_entry(path, cancelled=lambda: False, *, hidden=None, defer_cache=False):
    """Use validated cache data and repair only legacy missing durations."""
    from .media import AUDIO_EXT, IMAGE_EXT, cached_media, expected_kind
    from .metadata import is_dangling_symlink
    if is_dangling_symlink(path):
        return basic_entry(path, hidden=hidden)   # nothing to read behind the link
    suffix = path.suffix.lower()
    if defer_cache:
        cached = None
    elif suffix in EXTENSIONS:
        from .metadata import cached_video
        cached = cached_video(path, cancelled=cancelled)
    elif suffix in AUDIO_EXT | IMAGE_EXT:
        cached = cached_media(path, cancelled=cancelled)
    else:
        cached = None
    if cached is not None:
        cached.metadata_loaded = True
        cached.is_hidden = local_is_hidden(path) if hidden is None else hidden
        return cached
    row = basic_entry(path, hidden=hidden)
    row.is_video = suffix in EXTENSIONS
    row.media_type = expected_kind(path)
    row.values[10] = row.sort_values[10] = tr('Informations détaillées non lues')
    return row

class DurationLookupWorker(QThread):
    """Resolve only immediately useful media properties in the background."""
    found = Signal(object, object, object)

    def __init__(self, paths, pane_id, visible=(), parent=None):
        super().__init__(parent)
        self.queue = DurationQueue()
        self.queue.add(paths, visible)
        self.avoid_baloo = len(paths) > 8
        self.pane_id = pane_id

    def run(self):
        from .metadata import cached_quick_metadata, fingerprint
        while not self.isInterruptionRequested():
            path = self.queue.take()
            if path is None:
                return
            if self.isInterruptionRequested():
                return
            try:
                signature = fingerprint(path)
                if self.queue.needs_cache(path):
                    row = listed_media_entry(path, self.isInterruptionRequested, hidden=True)
                    if row.metadata_loaded and row.file_signature == signature:
                        self.found.emit(path, signature, {'cached_row': row})
                values = cached_quick_metadata(path, self.isInterruptionRequested,
                                               consult_baloo=not self.avoid_baloo)
                if values and fingerprint(path) == signature and not self.isInterruptionRequested():
                    self.found.emit(path, signature, values)
            except (OSError, ValueError, TimeoutError, TypeError, InterruptedError):
                if self.isInterruptionRequested():
                    return

class FolderSizeWorker(QThread):
    tr('Folder counts or recursive sizes are deliberately deferred until navigation ends.')
    results_ready = Signal(object, str)

    def __init__(self, folders, mode='count'):
        super().__init__()
        self.folders = tuple(folders)
        self.mode = mode if mode in ('count', 'size') else 'count'

    def cancel(self):
        self.requestInterruption()

    def remote_size(self, folder):
        from .platform_services import services
        total, complete = 0, True
        seen_inodes = set()
        try:
            batches = (services.inventory_batches(folder, self.isInterruptionRequested)
                       if self.mode == 'count' else
                       services.recursive_inventory_batches(folder, self.isInterruptionRequested))
            for batch in batches:
                for item in batch:
                    if self.isInterruptionRequested():
                        return total, False
                    if self.mode == 'count':
                        total += 1
                    elif not item.get('directory') and not item.get('link'):
                        identity = (item.get('device'), item.get('inode'))
                        if all(value and value != '0' for value in identity):
                            if identity in seen_inodes:
                                continue
                            seen_inodes.add(identity)
                        size = item.get('size')
                        if not item.get('sizeKnown') or not isinstance(size, int) or size < 0:
                            complete = False
                        else:
                            total += size
        except OSError:
            complete = False
        return total, complete

    def run(self):
        results = []
        for folder in self.folders:
            if self.isInterruptionRequested():
                return
            if isinstance(folder, str):
                value, complete = self.remote_size(folder)
                results.append((folder, value, complete))
                continue
            if folder.is_symlink():
                results.append((folder, 0, False))
                continue
            if self.mode == 'count':
                try:
                    count = sum(1 for _entry in folder.iterdir())
                    results.append((folder, count, True))
                except OSError:
                    results.append((folder, 0, False))
                continue
            total, complete = (0, True)

            def size_error(_error):
                nonlocal complete
                complete = False
            for root, _dirs, files in os.walk(folder, onerror=size_error, followlinks=False):
                if self.isInterruptionRequested():
                    return
                for name in files:
                    if self.isInterruptionRequested():
                        return
                    try:
                        candidate = Path(root) / name
                        if not candidate.is_symlink():
                            total += candidate.stat().st_size
                    except OSError:
                        complete = False
            results.append((folder, total, complete))
        if not self.isInterruptionRequested():
            self.results_ready.emit(results, self.mode)
