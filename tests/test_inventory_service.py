"""Integration with the same persistent KCoreDirLister executable as the GUI."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import threading
import time
import unittest

from mirivue.inventory import Inventory
from mirivue.platform_services import services


class TestInventory(unittest.TestCase):
    def setUp(self):
        self.tool = os.getenv('MIRIVUE_TEST_KIO_LIST_EXECUTABLE') or services.tool_path('mirivue-kio-list')
        if not self.tool:
            if os.getenv('MIRIVUE_TEST_KIO_LIST_EXECUTABLE') is not None or os.getenv('MIRIVUE_TEST_DESKTOP_WORKER'):
                self.fail('Missing native mirivue-kio-list during qualification')
            self.skipTest('Build mirivue-kio-list to exercise the native protocol')
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = Inventory()
        self.addCleanup(self.service.close)

    def batches(self, folder, flag=None):
        return self.service.batches(self.tool, folder, lambda: False, flag)

    def test_isolation_and_reuse(self):
        def read(index):
            folder = self.root / str(index)
            folder.mkdir()
            (folder / f'{index}.txt').touch()
            return [item['name'] for batch in self.batches(folder) for item in batch]
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(list(pool.map(read, range(8))), [[f'{i}.txt'] for i in range(8)])
        process = self.service.process
        self.assertEqual(read(9), ['9.txt'])
        self.assertIs(process, self.service.process)
        self.assertFalse(self.service.requests)

    def test_progress_cancel_and_restart(self):
        for i in range(600):
            (self.root / str(i)).touch()
        stream = self.batches(self.root)
        self.assertLessEqual(len(next(stream)), 256)
        stream.close()
        self.assertFalse(self.service.requests)
        process = self.service.process
        process.kill()
        process.wait(timeout=5)
        rows = [item for batch in self.batches(self.root) for item in batch]
        self.assertEqual(len({r['url'] for r in rows}), 600)
        self.assertIsNot(self.service.process, process)

    def test_independent_snapshot_preserves_hidden_names_and_exact_urls(self):
        (self.root / '.hidden').write_text('private\n')
        (self.root / 'private').touch()
        (self.root / 'visible ').touch()
        (self.root / 'broken').symlink_to(self.root / 'missing')
        rows = [r for batch in self.batches(self.root) for r in batch]
        self.assertCountEqual([(r['name'], r['hidden']) for r in rows],
                              [('.hidden', True), ('private', True),
                               ('visible ', False), ('broken', False)])
        self.assertEqual(len({r['url'] for r in rows}), 4)
        self.assertFalse(self.service.watches)
        self.assertFalse(self.service.requests)

    def test_native_watch_reports_add_and_remove_details(self):
        flag = threading.Event()
        list(self.batches(self.root, flag))
        # Readiness is an explicit protocol event, not an assumed sleep.
        deadline = time.monotonic() + 8
        while not self.service.watch_ready(flag) and time.monotonic() < deadline:
            flag.wait(0.05)
            self.service.take_changes(flag)
        self.assertTrue(self.service.watch_ready(flag))
        self.service.take_changes(flag)
        path = self.root / 'événement '
        def wait_for_detail(op, key):
            deadline = time.monotonic() + 8
            observed = []
            while time.monotonic() < deadline:
                if not flag.wait(max(0, deadline - time.monotonic())):
                    break
                rows, _reconcile = self.service.take_update(flag)
                if rows is not None:
                    observed.extend(rows)
                    if any(row['op'] == op and row[key]['realName'] == path.name for row in rows):
                        return
            self.fail(f'Missing exact {op} event: {observed!r}')
        path.touch()
        wait_for_detail('add', 'after')
        path.unlink()
        wait_for_detail('remove', 'before')

    def test_watch_and_release(self):
        changed = threading.Event()
        list(self.batches(self.root, changed))
        (self.root / 'arrivée').touch()
        self.assertTrue(changed.wait(6))
        self.service.unsubscribe(changed)
        self.assertFalse(self.service.watch_ready(changed))
        self.assertFalse(self.service.watches)

    def test_two_views_of_one_folder_get_fresh_unique_rows(self):
        (self.root / 'before').touch()
        first = threading.Event()
        list(self.batches(self.root, first))
        (self.root / 'before').unlink()
        (self.root / '.after').touch()
        second = threading.Event()
        items = [item for batch in self.batches(self.root, second) for item in batch]
        self.assertEqual([(i['name'], i['hidden']) for i in items], [('.after', True)])
        self.service.unsubscribe(first)
        self.assertEqual(list(self.service.watches.values()), [second])
        self.service.unsubscribe(second)

    def test_recursive_kio_search_reuses_service_and_skips_hidden_trees(self):
        from unittest.mock import patch
        from mirivue.background_listing import KioRemoteSearchWorker
        for name in ('public', '.private'):
            folder = self.root / name
            folder.mkdir()
            (folder / 'match.txt').touch()
        worker = KioRemoteSearchWorker(self.root.as_uri(), 'match')
        rows = []
        worker.listed.connect(rows.extend)
        with patch('mirivue.inventory.inventory', self.service), patch.object(services, 'tool_path', return_value=self.tool):
            worker.run()
        self.assertEqual([str(r.path) for r in rows], [(self.root / 'public/match.txt').as_uri()])
        self.assertFalse(self.service.requests)

    def test_shared_snapshots_follow_mutations_and_hidden_file(self):
        flag = threading.Event()
        list(self.batches(self.root, flag))
        (self.root / '.hidden').write_text('private\n')
        (self.root / 'private').touch()
        for i in range(10):
            path = self.root / str(i)
            path.touch()
            other = threading.Event() if i % 2 else None
            rows = [r for batch in self.batches(self.root, other) for r in batch]
            self.assertCountEqual([(r['name'], r['hidden']) for r in rows],
                                  [('.hidden', True), ('private', True), (str(i), False)])
            if other:
                self.service.unsubscribe(other)
            path.unlink()

    def test_restart_reestablishes_local_watch(self):
        flag = threading.Event()
        list(self.batches(self.root, flag))
        self.service.process.kill()
        self.assertTrue(flag.wait(5))
        self.assertFalse(self.service.subscribed(flag))
        flag.clear()
        list(self.batches(self.root, flag))
        self.assertTrue(self.service.subscribed(flag))
        (self.root / 'new').touch()
        self.assertTrue(flag.wait(6))


class TestProtocol(unittest.TestCase):
    def test_delta_backlog_is_atomic_and_invalidates_on_loss(self):
        from mirivue.inventory import MAX_PENDING_CHANGES
        service = Inventory()
        first, second = threading.Event(), threading.Event()
        service.watches = {'first': first, 'second': second}
        service.pending_changes = {'first': [], 'second': []}
        item = {'url': 'file:///tmp/exact%20', 'realName': 'exact '}
        event = {'op': 'add', 'after': item}
        with service.lock:
            service._notify_change('first', [event])
        self.assertTrue(first.is_set())
        self.assertFalse(second.is_set())
        with service.lock:
            service.reconcile_watches.add('first')
        self.assertEqual(service.take_update(first), ([event], True))
        self.assertNotIn('first', service.reconcile_watches)
        self.assertFalse(first.is_set())
        self.assertEqual(service.take_changes(second), [])
        with service.lock:
            service._notify_change('first', [event])
            service._notify_change('first')  # .hidden, redirection or guard
            service._notify_change('first', [event])
        self.assertIsNone(service.take_changes(first))
        with service.lock:
            for _ in range(MAX_PENDING_CHANGES // 256 + 1):
                service._notify_change('first', [event] * 256)
        self.assertIsNone(service.take_changes(first))
        with service.lock:
            service._notify_change('first', [{'op': 'refresh', 'before': item}])
        self.assertIsNone(service.take_changes(first))
        service.close()
        self.assertTrue(second.is_set())
        self.assertIsNone(service.take_changes(second))

    def test_noise_between_batches_does_not_break_subscription(self):
        with TemporaryDirectory() as tmp:
            tool = Path(tmp) / 'service'
            tool.write_text("""#!/usr/bin/env python3
import sys, json
for line in sys.stdin:
    key = json.loads(line)['id']
    for name in ['a', 'b']:
        print(json.dumps(dict(id=key, event='items', entries=[dict(name=name)])))
        print('diagnostic')
        print('null')
    print(json.dumps(dict(id=key, event='done')), flush=True)
""")
            tool.chmod(0o700)
            service = Inventory()
            self.addCleanup(service.close)
            flag = threading.Event()
            with self.assertLogs(level='WARNING'):
                rows = list(service.batches(tool, tmp, lambda: False, flag))
            self.assertEqual(rows, [[{'name': 'a'}], [{'name': 'b'}]])
            self.assertTrue(service.subscribed(flag))
            self.assertFalse(flag.is_set())

    def test_backoff_is_bounded_and_cancellable(self):
        from unittest.mock import Mock, patch
        service = Inventory()
        with patch('mirivue.inventory.time.monotonic', return_value=42):
            for delay in (1, 2, 4, 8, 16, 30, 30):
                service.process = Mock()
                service.outbox = Mock()
                service._stop()
                self.assertEqual(service.retry_at, 42 + delay)
            self.assertTrue(service.retry_suspended())
            cancelled = Mock(side_effect=[False, False, True])
            self.assertEqual(list(service.batches('unused', '/', cancelled)), [])

    def test_remote_errors_and_progress_remove_password(self):
        from unittest.mock import patch
        from mirivue.background_listing import KioRemoteSearchWorker
        worker = KioRemoteSearchWorker('sftp://user:secret@example.invalid/folder', 'a')
        messages = []
        worker.notice.connect(messages.append)
        worker.progress.connect(lambda n, m, url: messages.append(url))
        with patch.object(services, 'recursive_inventory_batches', side_effect=OSError):
            worker.run()
        self.assertEqual(len(messages), 2)
        for message in messages:
            self.assertIn('example.invalid', message)
            self.assertNotIn('secret', message)

    def test_remote_recursive_native_search_keeps_partial_results(self):
        from unittest.mock import patch
        from mirivue.background_listing import KioRemoteSearchWorker
        root = 'sftp://user:secret@example.invalid/folder'
        worker = KioRemoteSearchWorker(root, 'match')
        rows, warnings = [], []
        worker.listed.connect(rows.extend)
        worker.notice.connect(warnings.append)
        def batches(location, cancelled, show_hidden):
            self.assertEqual(location, root)
            self.assertFalse(show_hidden)
            yield [dict(name='match ', realName='match ', url=root + '/nested/match%20',
                        relativeParent='nested', directory=False, hidden=False, size=7)]
            raise OSError('secret')
        with patch.object(services, 'recursive_inventory_batches', side_effect=batches) as native, \
                patch.object(services, 'inventory_batches') as old:
            worker.run()
        native.assert_called_once()
        old.assert_not_called()
        self.assertEqual([(r.path, r.real_name, r.values[12]) for r in rows],
                         [(root + '/nested/match%20', 'match ', 'nested')])
        self.assertEqual(len(warnings), 1)
        self.assertNotIn('secret', warnings[0])

    def test_remote_size_partial_symlinks_and_hardlinks(self):
        from unittest.mock import patch
        from mirivue.background_listing import FolderSizeWorker
        folder = 'smb://example.invalid/share/folder'
        worker = FolderSizeWorker([folder], 'size')
        results = []
        worker.results_ready.connect(lambda rows, mode: results.extend(rows))
        def batches(*args):
            yield [
                dict(directory=False, link=False, sizeKnown=True, size=7, device='1', inode='2'),
                dict(directory=False, link=False, sizeKnown=True, size=7, device='1', inode='2'),
                dict(directory=True, sizeKnown=True, size=2048),
                dict(directory=False, link=True, sizeKnown=True, size=1000),
                dict(directory=False, link=False, sizeKnown=False, size=0),
            ]
            raise OSError('interrupted directory')
        with patch.object(services, 'recursive_inventory_batches', side_effect=batches):
            worker.run()
        self.assertEqual(results, [(folder, 7, False)])


class TestRemoteDeltaPlan(unittest.TestCase):
    folder = 'sftp://example.invalid/test'

    def item(self, name, **updates):
        from PySide6.QtCore import QUrl
        url = QUrl(self.folder)
        url.setPath(url.path() + '/' + name)
        return dict({'url': url.toString(), 'name': name, 'realName': name,
                     'directory': False, 'hidden': name.startswith('.'),
                     'size': 5, 'modified': 123, 'accessed': 123, 'mime': 'text/plain'}, **updates)

    def test_exact_identity_and_whole_batch_validation(self):
        from mirivue.inventory_delta import remote_delta_plan, remote_delta_row
        old, fresh = self.item('ancien '), self.item('nouveau é ')
        row = remote_delta_row(self.folder, old)
        lookup = {row.path: row}.get
        events = [{'op': 'remove', 'before': old}, {'op': 'add', 'after': fresh}]
        plan = remote_delta_plan(self.folder, events, lookup)
        self.assertIsNone(plan[old['url']])
        self.assertEqual(plan[fresh['url']].real_name, 'nouveau é ')
        # A foreign child invalidates the entire batch, not just one event.
        foreign = dict(fresh, url='sftp://example.invalid/elsewhere/nouveau')
        self.assertIsNone(remote_delta_plan(self.folder, events + [{'op': 'add', 'after': foreign}], lookup))
        self.assertIs(lookup(row.path), row)

    def test_refresh_and_invalidation(self):
        from mirivue.inventory_delta import remote_delta_plan, remote_delta_row
        item = self.item('film ')
        row = remote_delta_row(self.folder, item)
        lookup = {row.path: row}.get
        self.assertEqual(remote_delta_plan(self.folder, [{'op': 'refresh', 'before': item, 'after': item}], lookup), {})
        after = dict(item, size=6, modified=124)
        result = remote_delta_plan(self.folder, [{'op': 'refresh', 'before': item, 'after': after}], lookup)
        self.assertEqual(result[row.path].sort_values[1], 6)
        for bad in (dict(item, size=42), dict(item, hidden=True)):
            self.assertIsNone(remote_delta_plan(self.folder, [{'op': 'refresh', 'before': bad, 'after': after}], lookup))
        self.assertIsNone(remote_delta_plan(self.folder, None, lookup))
        self.assertIsNone(remote_delta_plan(self.folder, [{'op': 'refresh', 'before': item, 'after': self.item('rename')}], lookup))
        self.assertIsNone(remote_delta_plan(self.folder, [{'op': 'add', 'after': item}], lookup))


class TestLocalDeltaSnapshot(unittest.TestCase):
    def test_exact_paths_and_targeted_snapshot(self):
        from unittest.mock import patch
        from PySide6.QtCore import QUrl
        from mirivue.inventory_delta import local_delta_paths
        from mirivue.directory_listing import directory_snapshot_delta
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            existing, added, broken = [folder / n for n in ('existing', 'nouveau ', 'broken')]
            existing.write_text('foo')
            baseline = {existing: (False, existing.stat().st_mtime_ns, 3, False)}
            existing.unlink()
            added.write_text('bar')
            broken.symlink_to(folder / 'missing')
            def item(path):
                return {'url': QUrl.fromLocalFile(str(path)).toString(), 'realName': path.name}
            events = [{'op': 'remove', 'before': item(existing)},
                      {'op': 'add', 'after': item(added)},
                      {'op': 'add', 'after': item(broken)}]
            paths = local_delta_paths(folder, events)
            self.assertEqual(paths, {existing, added, broken})
            with patch('mirivue.directory_listing.directory_snapshot') as full:
                updated = directory_snapshot_delta(folder, baseline, paths)
                full.assert_not_called()
            self.assertEqual(set(updated), {added, broken})
            self.assertEqual(updated[added][2:], (3, False))
            self.assertEqual(updated[broken][2], broken.lstat().st_size)
            self.assertEqual(set(baseline), {existing})
            self.assertIsNone(local_delta_paths(folder, events + [{'op': 'add', 'after': item(folder / '.hidden')}]))
            self.assertIsNone(local_delta_paths(folder, [{'op': 'add', 'after': item(folder.parent / 'elsewhere')}]))
            (folder / '.hidden').write_text('nouveau \n')
            with patch('mirivue.directory_listing.directory_snapshot', return_value={}) as full:
                self.assertEqual(directory_snapshot_delta(folder, updated, paths), {})
                full.assert_called_once()
