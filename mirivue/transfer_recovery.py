"""Private write-ahead receipts for unconfirmed native local KIO transfers.

This does not make KIO transactional. It guarantees that Mirivue has a
durable local receipt before dispatching a covered operation. The receipt is
removed only after confirmed completion or explicit dismissal. No replay,
automatic deletion, or recovery of user files is attempted.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import unquote, urlsplit
import uuid

from .diagnostics import state_directory, _boot_id, _process_start, _pid_is_running

_ID = re.compile(r"[0-9a-f]{32}")
_MODES = frozenset(("copy", "move", "copyas", "moveas"))
_MAX_RECEIPT = 16 * 1024 * 1024
_MAX_RECOVERY_BYTES = 32 * 1024 * 1024
_MAX_RECOVERY_RECORDS = 1000


def _local_path(value):
    """Only plain absolute file URLs; never retain remote URLs or credentials."""
    try:
        url = urlsplit(str(value))
    except ValueError:
        return None
    if url.scheme != "file" or url.netloc not in ("", "localhost") or url.query or url.fragment:
        return None
    path = unquote(url.path, errors="strict")
    if not path.startswith("/") or path.startswith("//") or "\x00" in path:
        return None
    return path


def local_transfer(operation, sources, destination):
    if operation not in _MODES or not sources:
        return None
    target = _local_path(destination)
    originals = [_local_path(source) for source in sources]
    if target is None or any(source is None for source in originals):
        return None
    named = operation in ("copyas", "moveas")
    if named and len(originals) != 1:
        return None
    targets = [target if named else os.path.join(target, os.path.basename(source.rstrip("/")))
               for source in originals]
    return {"operation": operation, "sources": originals, "destination": target, "targets": targets}


def existing_conflict_signature(receipt):
    """Evidence for a clean, single regular-file conflict cancellation.

    The native job must also have explicitly cancelled/finished with a skip.
    Compare identities, ctime, contents metadata and parent membership
    timestamps; no recursive walk and no assumptions for directories,
    symlinks, missing entries, renamed targets, or unknown job termination.
    """
    if not receipt or len(receipt['sources']) != 1:
        return None
    source, target = map(Path, (receipt['sources'][0], receipt['targets'][0]))
    if source == target:
        return None
    try:
        identities = [source.lstat(), target.lstat()]
        parents = [source.parent.stat(), target.parent.stat()]
        if not all(stat.S_ISREG(info.st_mode) for info in identities):
            return None
        if not all(stat.S_ISDIR(info.st_mode) for info in parents):
            return None
        return tuple((info.st_dev, info.st_ino, info.st_mode, info.st_size,
                      info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)
                     for info in identities + parents)
    except OSError:
        return None


def _process_matches(receipt):
    try:
        pid = receipt["pid"]
        current_boot = _boot_id()
        if not current_boot or current_boot != receipt["boot_id"] or not _pid_is_running(pid):
            return False
        # A zombie has already stopped, though kill(pid, 0) may succeed.
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (fields[0] not in ("Z", "X") and bool(receipt["process_start"])
                and fields[19] == receipt["process_start"])
    except (OSError, KeyError, TypeError, IndexError, ValueError):
        return False


def _valid_path(value):
    return isinstance(value, str) and value.startswith("/") and not value.startswith("//") and "\x00" not in value


def _valid_receipt(payload, operation_id):
    return (isinstance(payload, dict) and payload.get("version") == 1
            and payload.get("id") == operation_id and payload.get("operation") in _MODES
            and payload.get("status") in ("pending", "needs_review")
            and isinstance(payload.get("pid"), int) and payload["pid"] > 0
            and isinstance(payload.get("boot_id"), str) and isinstance(payload.get("process_start"), str)
            and _valid_path(payload.get("destination"))
            and isinstance(payload.get("sources"), list) and bool(payload["sources"])
            and isinstance(payload.get("targets"), list)
            and len(payload["sources"]) == len(payload["targets"])
            and all(_valid_path(path) for path in payload["sources"] + payload["targets"]))


class TransferRecoveryJournal:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else state_directory() / "unconfirmed-local-transfers"

    @contextmanager
    def _directory(self, create=False):
        if create:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            # The normal application has already created its state directory.
            # Persist the new private subdirectory entry before dispatch.
            parent_fd = os.open(self.root.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise PermissionError("Invalid private transfer journal directory")
            yield fd
        finally:
            os.close(fd)

    def _write(self, receipt):
        data = json.dumps(receipt, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) > _MAX_RECEIPT:
            raise OSError("Transfer receipt is too large")
        name = receipt["id"] + ".json"
        temporary = "." + uuid.uuid4().hex + ".tmp"
        with self._directory(create=True) as directory:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
                os.fsync(directory)
            finally:
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass

    def begin(self, operation, sources, destination):
        payload = local_transfer(operation, sources, destination)
        if payload is None:
            return None
        boot, start = _boot_id(), _process_start(os.getpid())
        if not boot or not start:
            raise OSError("Cannot identify the transfer process")
        receipt = dict(payload, version=1, id=uuid.uuid4().hex, status="pending",
                       pid=os.getpid(), boot_id=boot, process_start=start,
                       started_ns=time.time_ns())
        self._write(receipt)
        return receipt

    def needs_review(self, receipt):
        if receipt is not None:
            self._write(dict(receipt, status="needs_review"))

    def discard(self, operation_id):
        # A filename from a UI selection must never become an arbitrary path.
        if not isinstance(operation_id, str) or not _ID.fullmatch(operation_id):
            raise ValueError("Invalid transfer identifier")
        try:
            with self._directory() as directory:
                try:
                    os.unlink(operation_id + ".json", dir_fd=directory)
                except FileNotFoundError:
                    return
                os.fsync(directory)
        except FileNotFoundError:
            pass

    def recover(self):
        """Return reviewable receipts; malformed/unreadable records are not clean."""
        results = []
        used = 0
        try:
            with self._directory() as directory:
                names = sorted(name for name in os.listdir(directory)
                               if name.endswith(".json") and _ID.fullmatch(name[:-5]))
                for n, name in enumerate(names):
                    if n >= _MAX_RECOVERY_RECORDS or used >= _MAX_RECOVERY_BYTES:
                        results.append({"corrupt": True, "id": None})
                        break
                    operation_id = name[:-5]
                    try:
                        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                        with os.fdopen(fd, "rb") as stream:
                            info = os.fstat(stream.fileno())
                            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                                    or info.st_size > _MAX_RECEIPT):
                                raise OSError("Invalid journal receipt")
                            data = stream.read(_MAX_RECEIPT + 1)
                        used += len(data)
                        payload = json.loads(data)
                        if not _valid_receipt(payload, operation_id):
                            raise ValueError("Invalid transfer receipt")
                    except FileNotFoundError:
                        continue  # another live process completed and removed it
                    except (OSError, ValueError, UnicodeError, TypeError, KeyError):
                        results.append({"corrupt": True, "id": operation_id})
                        continue
                    if payload["status"] == "needs_review" or not _process_matches(payload):
                        results.append(payload)
        except FileNotFoundError:
            pass
        except OSError:
            results.append({"corrupt": True, "id": None})
        return results
