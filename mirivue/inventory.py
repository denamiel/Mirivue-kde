"""Multiplex cancellable listings and subscriptions over one KIO process."""
import atexit
import itertools
import json
import logging
import queue
import subprocess
import threading
import time


MAX_PENDING_CHANGES = 4096


class Inventory:
    def __init__(self):
        self.lock = threading.Lock()
        self.ids = itertools.count()
        self.process = None
        self.requests = {}
        self.watches = {}
        self.ready_watches = set()
        self.reconcile_watches = set()
        # None means the baseline must be refreshed, never apply a partial delta.
        self.pending_changes = {}
        self.failures = 0
        self.retry_at = 0
        self.started = 0

    def retry_suspended(self):
        with self.lock:
            return self.failures >= 6 and self.process is None

    def subscribed(self, changed):
        with self.lock:
            return changed in self.watches.values()

    def watch_ready(self, changed):
        """A live, completed local subscription has passed the native guard."""
        with self.lock:
            return any(flag is changed and key in self.ready_watches
                       for key, flag in self.watches.items())

    def take_update(self, changed):
        """Atomically drain details and a separate membership safety hint."""
        with self.lock:
            for key, flag in self.watches.items():
                if flag is changed:
                    pending = self.pending_changes.get(key)
                    reconcile = key in self.reconcile_watches
                    self.pending_changes[key] = []
                    self.reconcile_watches.discard(key)
                    flag.clear()
                    return pending, reconcile
            changed.clear()
            return None, True

    def take_changes(self, changed):
        """Return the raw item delta for protocol consumers and tests."""
        return self.take_update(changed)[0]

    @staticmethod
    def _valid_delta(entries):
        if not isinstance(entries, list) or not entries or len(entries) > 256:
            return False
        for row in entries:
            if not isinstance(row, dict):
                return False
            op = row.get('op')
            fields = {'add': ('after',), 'remove': ('before',),
                      'refresh': ('before', 'after')}.get(op) if isinstance(op, str) else None
            if fields is None:
                return False
            for field in fields:
                item = row.get(field)
                if (not isinstance(item, dict) or not isinstance(item.get('url'), str)
                        or not item['url'] or not isinstance(item.get('realName'), str)
                        or item['realName'] in ('', '.', '..', '.hidden')):
                    return False
        return True

    def _notify_change(self, key, entries=None):
        """Called under self.lock. Bound the backlog; overflow is invalidation."""
        flag = self.watches.get(key)
        if flag is None:
            return
        pending = self.pending_changes.get(key)
        if (entries is None or pending is None or not self._valid_delta(entries)
                or len(pending) + len(entries) > MAX_PENDING_CHANGES):
            self.pending_changes[key] = None
        else:
            pending.extend(entries)
        flag.set()

    def _write(self, process, outbox):
        # The GUI can retire a pane even while a remote worker is stalled.
        # Neither the reader nor the UI waits for space in the input pipe.
        try:
            with process.stdin:
                for message in iter(outbox.get, None):
                    process.stdin.write(message)
                    process.stdin.flush()
        except OSError:
            with self.lock:
                if process is self.process:
                    self._stop()

    def _read(self, process):
        try:
            for line in process.stdout:
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    # Never log raw worker output (it may contain credentials).
                    logging.warning('Inventaire KIO : ligne non JSON ignorée')
                    continue
                if not isinstance(event, dict) or not isinstance(event.get('id'), str):
                    continue
                key = event['id']
                kind = event.get('event')
                if kind not in ('changed', 'delta', 'done', 'error', 'items', 'watch-ready', 'reconcile'):
                    continue
                if kind == 'items' and (not isinstance(event.get('entries'), list)
                                        or not all(isinstance(row, dict) for row in event['entries'])):
                    event = {'event': 'error', 'error': 'Lot KIO invalide'}
                with self.lock:
                    if process is not self.process:
                        return
                    if event['event'] in ('changed', 'delta'):
                        self._notify_change(key, event.get('entries') if kind == 'delta' else None)
                    elif kind == 'reconcile':
                        if key in self.watches:
                            self.reconcile_watches.add(key)
                            self.watches[key].set()
                    elif kind == 'watch-ready':
                        if key in self.watches:
                            self.ready_watches.add(key)
                            self.watches[key].set()
                    elif key in self.requests:
                        self.requests[key].put(event)
                    elif event['event'] == 'error' and key in self.watches:
                        self.pending_changes.pop(key, None)
                        self.ready_watches.discard(key)
                        self.reconcile_watches.discard(key)
                        self.watches.pop(key).set()
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            with self.lock:
                if process is self.process:
                    self._stop()
            process.stdout.close()
            process.wait()

    def _stop(self, failed=True):
        process, self.process = self.process, None
        if process:
            if failed:
                now = time.monotonic()
                if now - self.started >= 60:
                    self.failures = 0
                self.failures = min(6, self.failures + 1)
                self.retry_at = now + min(30, 2 ** (self.failures - 1))
            process.kill()
            self.outbox.put(None)
        for inbox in self.requests.values():
            inbox.put({'event': 'error', 'error': 'Service KIO interrompu'})
        self.requests.clear()
        for changed in self.watches.values():
            changed.set()
        self.watches.clear()
        self.ready_watches.clear()
        self.reconcile_watches.clear()
        self.pending_changes.clear()

    def close(self):
        with self.lock:
            self._stop(failed=False)

    def _send(self, **message):
        self.outbox.put((json.dumps(message) + '\n').encode())

    def unsubscribe(self, changed):
        with self.lock:
            for key, flag in list(self.watches.items()):
                if flag is changed:
                    del self.watches[key]
                    self.ready_watches.discard(key)
                    self.reconcile_watches.discard(key)
                    self.pending_changes.pop(key, None)
                    self._send(id=key, cancel=True)

    def batches(self, tool, location, cancelled, changed=None, *, recursive=False, show_hidden=True):
        """Called in a worker. Only the reader thread touches stdout."""
        if cancelled():
            return
        inbox = queue.SimpleQueue()
        # Sleep only in the requesting worker, never under the shared lock.
        while not cancelled():
            with self.lock:
                if self.process is not None and self.process.poll() is not None:
                    self._stop()
                delay = self.retry_at - time.monotonic()
                if delay <= 0:
                    if self.process is None:
                        self.process = subprocess.Popen([tool, '--serve'], stdin=subprocess.PIPE,
                                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                        self.started = time.monotonic()
                        self.outbox = queue.SimpleQueue()
                        threading.Thread(target=self._write, args=(self.process, self.outbox), daemon=True).start()
                        threading.Thread(target=self._read, args=(self.process,), daemon=True).start()
                    key = str(next(self.ids))
                    self.requests[key] = inbox
                    if changed is not None:
                        self.watches[key] = changed
                        self.pending_changes[key] = []
                    self._send(id=key, url=str(location), watch=changed is not None,
                               recursive=recursive, showHidden=show_hidden)
                    break
            time.sleep(min(delay, 0.05))
        else:
            return
        complete = False
        try:
            deadline = time.monotonic() + 120
            while not cancelled():
                try:
                    event = inbox.get(timeout=0.05)
                except queue.Empty:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Délai de réponse KIO dépassé')
                    continue
                if event['event'] == 'done':
                    complete = True
                    return
                if event['event'] != 'items':
                    error_type = PermissionError if event.get('accessDenied') is True else OSError
                    raise error_type(event.get('error') or 'Inventaire KIO incomplet')
                yield event['entries']
                deadline = time.monotonic() + 30
        finally:
            with self.lock:
                if self.requests.pop(key, None) is not None and not complete:
                    self.watches.pop(key, None)
                    self.ready_watches.discard(key)
                    self.reconcile_watches.discard(key)
                    self.pending_changes.pop(key, None)
                    self._send(id=key, cancel=True)


inventory = Inventory()
atexit.register(inventory.close)
