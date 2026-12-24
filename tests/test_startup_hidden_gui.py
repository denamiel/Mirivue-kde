"""Startup hiding wins over saved styles without resetting a live window."""
import json
import os
import subprocess
import sys
import unittest
from mirivue.launch_targets import LaunchRequest
import test_dolphin_parity_gui as parity


class TestStartupHidden(unittest.TestCase):
    def test_local_leaf_rearms_after_navigation_and_service_restart(self):
        from mirivue.ui_contract import _wait_native_contract
        from mirivue.inventory import inventory
        w = self.window
        for recursive, folder in zip((True, False), self.folders[1:3]):
            w.recursive.setChecked(recursive)
            w.navigate(str(folder))
            self.settle()
            def watched():
                fallback = str(folder.resolve()) in w.visible_watcher.directories()
                if recursive:
                    return fallback
                return inventory.watch_ready(w.bound_pane.inventory_changed) and not fallback
            _wait_native_contract(self.app, watched, 'incorrect local watch mode', 5000)
            if not recursive:
                process = inventory.process
                self.assertIsNotNone(process)
                process.kill()
                _wait_native_contract(self.app, lambda: str(folder.resolve()) in w.visible_watcher.directories(),
                                      'Qt fallback not restored after KIO loss', 4000)
                _wait_native_contract(self.app, lambda: inventory.process not in (None, process)
                                      and not w.scanning and watched(), 'missing watch after restart', 8000)
            path = folder / 'external.txt'
            path.touch()
            _wait_native_contract(self.app, lambda: path in [r.path for r in w.model.rows],
                                  'external file not listed', 3000)

    def test_kio_only_shared_watch_preserves_membership_and_hidden_policy(self):
        from mirivue.ui_contract import _wait_native_contract
        from mirivue.inventory import inventory
        w = self.window
        folder = self.folders[0].resolve()
        w.set_split_view(True)
        self.settle()
        for pane in w.panes:
            w.run_in_pane(pane, w.navigate, str(folder))
        self.settle()
        def kio_only():
            return (all(inventory.watch_ready(getattr(p, 'inventory_changed', None))
                        for p in w.panes) and str(folder) not in w.visible_watcher.directories())
        _wait_native_contract(self.app, kio_only, 'two native subscriptions not ready', 7000)
        def seen(path, visible=True):
            return all(any(row.path == path for row in p.model.rows) == visible for p in w.panes)
        source = folder / 'nouveau '
        source.write_text('foo')
        _wait_native_contract(self.app, lambda: seen(source), 'KIO-only add lost', 5000)
        target = folder / 'renommé '
        source.rename(target)
        _wait_native_contract(self.app, lambda: seen(source, False) and seen(target),
                              lambda: f'KIO-only rename lost: rows={[[str(r.path) for r in p.model.rows] for p in w.panes]!r}, snapshots={w._visible_snapshots!r}', 5000)
        marker = folder / '.hidden'
        marker.write_text(target.name + '\n')
        _wait_native_contract(self.app, lambda: seen(target, False), 'hidden policy creation lost', 6000)
        self.assertIn(str(marker), w.visible_watcher.files())
        marker.write_text('')
        _wait_native_contract(self.app, lambda: seen(target), 'hidden policy edit lost', 6000)
        target.unlink()
        _wait_native_contract(self.app, lambda: seen(target, False), 'KIO-only deletion lost', 5000)
        self.assertTrue(kio_only())

    def test_late_metadata_and_palette_notifications_after_window_close(self):
        from unittest.mock import Mock, patch
        from shiboken6 import delete, isValid
        from PySide6.QtCore import QCoreApplication, QEvent
        w = self.window
        self.settle()
        callback = Mock()
        with patch.object(sys, 'excepthook') as exceptions:
            w.inspect_visible_entries([self.folders[0] / 'note.txt'], callback,
                                      show_progress=True, read_metadata=False)
            worker = w._visible_workers[-1]
            self.assertTrue(worker.wait(5000))
            # The worker has signalled completion, but its GUI-thread
            # callback has not necessarily run yet. Reproduce destruction
            # ordering observed on immediate Ctrl+Q after a file move.
            w.quit_requested = True
            w.closing = True
            self.assertTrue(w.close())
            if isValid(worker):
                delete(worker)
            self.assertFalse(isValid(worker))
            QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)
            self.app.processEvents()
            callback.assert_not_called()
            self.assertFalse(w.runtime_tasks.running())
            self.windows.remove(w)
            delete(w)
            # Window owns the QSettings QObject. The shared parity fixture
            # still needs a fresh settings handle for its tearDown.
            from PySide6.QtCore import QSettings
            self.settings = QSettings(str(self.root / 'settings.ini'), QSettings.Format.IniFormat)
            self.assertFalse(isValid(w))
            w.refresh_symbolic_icons()
            self.app.processEvents()
            exceptions.assert_not_called()

    def test_saved_locations_exclude_passwords(self):
        from unittest.mock import patch
        w = self.window
        url = 'sftp://alice:testSecret@host:2222/a%2Fb'
        self.settings.setValue('view/remember-per-folder', True)
        with patch.object(w, 'scan'):
            w.navigate(url)
            w.remember_folder_display(url, 'hidden', True)
            w.change_view(0)
            w.save_tab_session()
        self.assertEqual(w.folder, url)
        self.assertEqual(self.settings.value('folder'), 'sftp://alice@host:2222/a%2Fb')
        for key in self.settings.allKeys():
            self.assertNotIn('testSecret', str(self.settings.value(key)), key)

    def test_inactive_remote_refresh_preserves_active_controls(self):
        from threading import Event
        from unittest.mock import patch
        w = self.window
        w.set_split_view(True)
        self.settle()
        left, right = w.panes
        w.activate_pane(left)
        right.folder = 'sftp://example.invalid/test'
        right.inventory_changed = Event()
        right.inventory_changed.set()
        with patch.object(w, 'start_runtime_worker'):
            w.check_inventory_changes()
            self.assertIs(w.bound_pane, left)
            self.assertTrue(right.scanning)
            self.assertTrue(w.refresh.isEnabled())
            self.assertFalse(w.stop.isEnabled())
            right.scanning = False

    def test_local_delta_refresh_targets_only_notified_children(self):
        from unittest.mock import patch
        from mirivue.directory_listing import directory_snapshot, directory_snapshot_delta
        from mirivue.ui_contract import _wait_native_contract
        w = self.window
        self.settle()
        folder = self.folders[0].resolve()
        w.watch_visible_directories()
        w.visible_watcher.blockSignals(True)
        w.inventory_timer.stop()
        w.visible_timer.stop()
        w._visible_delta_paths.clear()
        baseline = directory_snapshot(folder)
        self.assertIsNotNone(baseline)
        w._visible_snapshots[folder] = baseline
        path = folder / 'nouveau '
        path.write_text('change')
        from PySide6.QtCore import QUrl
        from mirivue.inventory_delta import local_delta_paths
        changes = [{'op': 'add', 'after': {'url': QUrl.fromLocalFile(str(path)).toString(),
                                           'realName': path.name}}]
        with patch('mirivue.directory_listing.directory_snapshot_delta',
                   wraps=directory_snapshot_delta) as partial, patch(
                   'mirivue.directory_listing.directory_snapshot', wraps=directory_snapshot) as full:
            w.queue_visible_folder_refresh(folder, local_delta_paths(folder, changes))
            _wait_native_contract(self.app, lambda: any(row.path == path for row in w.model.rows),
                                  'detailed local notification not applied', 4000)
            partial.assert_called_once()
            full.assert_not_called()
        w.queue_visible_folder_refresh(folder, {path})
        w.queue_visible_folder_refresh(folder)
        w.queue_visible_folder_refresh(folder, {path})
        self.assertIsNone(w._visible_delta_paths[folder])
        w.visible_timer.stop()

    def test_remote_delta_keeps_selection_and_other_rows(self):
        from PySide6.QtCore import QItemSelectionModel
        from mirivue.inventory_delta import remote_delta_row
        from mirivue.item_presentation import map_file_index
        w = self.window
        self.settle()
        pane = w.bound_pane
        folder = 'sftp://example.invalid/test'
        def item(name, size=5, **updates):
            return dict({'url': folder + '/' + name, 'realName': name, 'name': name,
                         'hidden': name.startswith('.'), 'directory': False,
                         'size': size, 'modified': 123, 'accessed': 123}, **updates)
        first, selected = item('first'), item('selected')
        w.folder = pane.folder = folder
        w.model.clear()
        rows = [remote_delta_row(folder, value) for value in (first, selected)]
        w.model.add_preliminary(rows)
        w.model.complete_inventory = True
        indexes = w.model.positions_for_path(selected['url'])
        index = map_file_index(w.proxy, w.model.index(indexes[0], 0))
        self.assertTrue(index.isValid(), "Native presentation must map the selected file")
        w.table.selectionModel().select(index, QItemSelectionModel.SelectionFlag.Select |
                                       QItemSelectionModel.SelectionFlag.Rows)
        self.assertEqual(len(w.table.selectionModel().selectedRows()), 1)
        self.assertEqual(w.row(w.table.selectionModel().selectedRows()[0]).path, selected['url'])
        pane.hidden_state = False
        events = [{'op': 'remove', 'before': first},
                  {'op': 'refresh', 'before': selected, 'after': dict(selected, size=42)},
                  {'op': 'add', 'after': item('.private')}]
        self.assertTrue(w.apply_remote_inventory_delta(pane, events))
        self.assertEqual([r.path for r in w.model.rows], [selected['url']])
        self.assertEqual(w.model.rows[0].sort_values[1], 42)
        self.assertEqual(w.model.hidden_rows[folder + '/.private'].real_name, '.private')
        self.assertEqual(len(w.table.selectionModel().selectedRows()), 1)
        self.assertEqual(w.model.rows[w.proxy.mapToSource(w.table.selectionModel().selectedRows()[0]).row()].path,
                         selected['url'])
        self.assertFalse(w.apply_remote_inventory_delta(pane, [{'op': 'remove', 'before': first}]))
        self.assertEqual(len(w.model.rows), 1)

    def test_late_metadata_survives_hide_and_reveal(self):
        from mirivue.metadata import fingerprint
        from unittest.mock import patch
        w = self.window
        path = self.folders[1] / '.film.mkv'
        path.touch()
        w.navigate(str(path.parent))
        self.settle()
        with patch.object(w, 'start_duration_lookup'):
            w.hidden_action.trigger()
            w.hidden_action.trigger()
            w.apply_quick_metadata(path, fingerprint(path), {'duration': 42})
            self.assertNotIn(path, [row.path for row in w.model.rows])
            w.hidden_action.trigger()
            row = next(row for row in w.model.rows if row.path == path)
            self.assertEqual(row.sort_values[2], 42)

    setUpClass = classmethod(parity.TestDolphinParity.setUpClass.__func__)
    setUp = parity.TestDolphinParity.setUp
    tearDown = parity.TestDolphinParity.tearDown
    new_window = parity.TestDolphinParity.new_window
    settle = parity.TestDolphinParity.settle

    def saved_visible_hidden(self, *, enabled=True, per_folder=False):
        for folder in self.folders:
            (folder / '.secret').write_text('hidden')
        self.settings.setValue('view/hide-hidden-on-startup', enabled)
        self.settings.setValue('view/hidden', True)
        self.settings.setValue('view/remember-per-folder', per_folder)
        self.settings.setValue('view/common-style', {'hidden': True})
        self.settings.setValue('view/folder-styles-v1', {
            str(folder): {'hidden': True} for folder in self.folders})

    def assert_hidden(self, pane):
        self.assertFalse(pane.hidden_state)
        if pane.native_navigator is not None:
            self.assertFalse(pane.native_navigator.shows_hidden_folders())
        self.assertNotIn('.secret', [row.path.name for row in pane.model.rows])

    def test_fresh_start_hides_saved_common_and_folder_styles(self):
        for per_folder in (False, True):
            with self.subTest(per_folder=per_folder):
                self.saved_visible_hidden(per_folder=per_folder)
                window = self.new_window()
                window.prepare_startup_browsing(str(self.folders[0]))
                window.start_browsing()
                self.settle()
                self.assert_hidden(window.bound_pane)
                self.assertEqual([r.path.name for r in window.model.rows], ['note.txt'])
                self.assertFalse(window.hidden.isChecked())
                self.assertFalse(window.hidden_action.isChecked())
                self.assertTrue(self.settings.value('view/common-style')['hidden'])

    def test_disabled_option_preserves_saved_visibility(self):
        self.saved_visible_hidden(enabled=False)
        window = self.new_window()
        window.prepare_startup_browsing(str(self.folders[0]))
        window.start_browsing()
        self.settle()
        self.assertTrue(window.hidden.isChecked())
        self.assertIn('.secret', [r.path.name for r in window.model.rows])

    def test_restored_session_hides_all_panes_including_lazy_tabs(self):
        self.saved_visible_hidden(per_folder=True)
        self.settings.setValue('startup/location', 'session')
        self.settings.setValue('session/tabs-v1', json.dumps(dict(version=1, active=1, tabs=[
            dict(locations=list(map(str, self.folders[:2])), split=True, active=0),
            dict(locations=[str(self.folders[2])], split=False, active=0),
        ])))
        window = self.new_window()
        window.prepare_startup_browsing()
        window.start_browsing()
        self.settle()
        self.assert_hidden(window.bound_pane)
        window.tab_bar.setCurrentIndex(0)
        self.settle()
        for pane in window.panes:
            self.assert_hidden(pane)
            self.assertEqual([r.path.name for r in pane.model.rows], ['note.txt'])

    def test_initial_extra_tabs_hide_before_their_first_listing(self):
        self.saved_visible_hidden()
        self.window.open_external_locations([LaunchRequest(str(self.folders[1]))],
            activate_first=False, across_windows=False, startup=True)
        pane = self.window._tabs[1].bound
        self.assert_hidden(pane)
        self.assertFalse(pane.scanning)
        self.window.tab_bar.setCurrentIndex(1)
        self.settle()
        self.assert_hidden(pane)
        self.assertEqual([r.path.name for r in pane.model.rows], ['note.txt'])

    def test_initial_extra_split_tabs_hide_both_sides(self):
        self.saved_visible_hidden()
        self.window.open_external_locations([
            LaunchRequest(str(folder)) for folder in self.folders[1:3]],
            activate_first=False, across_windows=False, split=True, startup=True)
        self.settle()
        for pane in self.window._tabs[1].panes:
            self.assert_hidden(pane)
            self.assertEqual([r.path.name for r in pane.model.rows], ['note.txt'])

    def test_reactivating_an_existing_window_preserves_visibility(self):
        self.saved_visible_hidden()
        # The fixture changed on disk after the first inventory.
        self.window.scan()
        self.settle()
        self.window.hidden.setChecked(True)
        self.settle()
        self.window.hide()
        self.window.restore_window()
        self.app.processEvents()
        self.assertTrue(self.window.hidden.isChecked())
        self.assertIn('.secret', [r.path.name for r in self.window.model.rows])

    def test_user_can_show_hidden_after_startup(self):
        self.saved_visible_hidden()
        window = self.new_window()
        window.prepare_startup_browsing(str(self.folders[0]))
        window.start_browsing()
        self.settle()
        window.hidden.setChecked(True)
        self.settle()
        self.assertTrue(window.hidden.isChecked())
        self.assertIn('.secret', [r.path.name for r in window.model.rows])

    def test_navigation_and_new_tabs_keep_startup_hiding(self):
        for per_folder in (False, True):
            with self.subTest(per_folder=per_folder):
                self.saved_visible_hidden(per_folder=per_folder)
                window = self.new_window()
                window.prepare_startup_browsing(str(self.folders[0]))
                window.start_browsing()
                self.settle()
                window.navigate(str(self.folders[1]))
                self.settle()
                self.assert_hidden(window.bound_pane)
                window.open_new_tab(str(self.folders[2]))
                self.settle()
                self.assert_hidden(window.bound_pane)
                self.assertTrue(self.settings.value('view/common-style')['hidden'])

    def test_explicit_show_hidden_releases_startup_hiding_for_navigation(self):
        self.saved_visible_hidden()
        window = self.new_window()
        window.prepare_startup_browsing(str(self.folders[0]))
        window.start_browsing()
        self.settle()
        window.hidden.setChecked(True)
        self.settle()
        window.navigate(str(self.folders[1]))
        self.settle()
        self.assertTrue(window.hidden.isChecked())
        self.assertIn('.secret', [r.path.name for r in window.model.rows])

    def test_split_navigation_keeps_hidden_visibility_independent(self):
        for folder in self.folders:
            (folder / '.secret').write_text('hidden')
        window = self.window
        window.set_split_view(True, navigate_new=False)
        left, right = window.panes
        window.run_in_pane(right, window.navigate, str(self.folders[1]))
        self.settle()
        window.activate_pane(left)
        window.hidden_action.trigger()
        self.settle()
        window.activate_pane(right)
        window.navigate(str(self.folders[2]))
        self.settle()
        self.assert_hidden(right)
        self.assertFalse(window.hidden_action.isChecked())
        window.activate_pane(left)
        window.navigate(str(self.folders[3]))
        self.settle()
        self.assertTrue(window.hidden_action.isChecked())
        self.assertIn('.secret', [row.path.name for row in left.model.rows])

    def test_explicit_choice_applies_to_new_tabs_and_splits(self):
        self.saved_visible_hidden()
        w = self.new_window()
        w.prepare_startup_browsing(str(self.folders[0]))
        w.start_browsing()
        self.settle()
        w.hidden_action.trigger()
        w.set_split_view(True)
        self.settle()
        for pane in w.panes:
            self.assertIn('.secret', [r.path.name for r in pane.model.rows])
        w.open_new_tab(str(self.folders[1]))
        self.settle()
        self.assertIn('.secret', [r.path.name for r in w.model.rows])

    def test_hide_in_same_directory_and_navigate_other_side(self):
        self.saved_visible_hidden(enabled=False)
        w = self.new_window()
        w.prepare_startup_browsing(str(self.folders[0]))
        w.start_browsing()
        self.settle()
        w.set_split_view(True)
        self.settle()
        first, second = w.panes
        w.activate_pane(first)
        w.hidden_action.trigger()
        self.assert_hidden(first)
        w.activate_pane(second)
        w.navigate(str(self.folders[1]))
        self.settle()
        self.assertTrue(w.hidden.isChecked())
        self.assertIn('.secret', [r.path.name for r in second.model.rows])
        self.assert_hidden(first)

    def test_toggle_while_loading_uses_latest_choice_without_relisting(self):
        from threading import Event
        from unittest.mock import patch
        from mirivue.platform_services import services
        w = self.window
        folder = self.folders[1]
        (folder / '.secret').touch()
        ready, release = Event(), Event()
        batches = services.inventory_batches

        def delayed(*args):
            ready.set()
            release.wait(5)
            yield from batches(*args)

        with patch.object(services, 'inventory_batches', side_effect=delayed) as calls:
            w.navigate(str(folder))
            try:
                self.assertTrue(ready.wait(3))
                w.hidden_action.trigger()
            finally:
                release.set()
            self.settle()
            self.assertIn('.secret', [r.path.name for r in w.model.rows])
            w.hidden_action.trigger()
            self.assert_hidden(w.bound_pane)
            w.hidden_action.trigger()
            self.assertEqual([r.path.name for r in w.model.rows].count('.secret'), 1)
            self.assertEqual(calls.call_count, 1)

    def test_hidden_media_cache_is_only_read_after_reveal(self):
        from unittest.mock import patch
        from threading import Event
        w = self.window
        folder = self.folders[1]
        (folder / '.film.mkv').touch()
        seen = Event()
        with patch('mirivue.metadata.cached_video', side_effect=lambda *a, **k: seen.set()), \
                patch('mirivue.metadata.cached_quick_metadata', return_value={}):
            w.navigate(str(folder))
            self.settle()
            self.assertFalse(seen.is_set())
            w.hidden_action.trigger()
            self.assertTrue(seen.wait(3))
            self.assertIn('.film.mkv', [r.path.name for r in w.model.rows])

    def test_background_bind_does_not_change_tree_filter(self):
        from unittest.mock import patch
        w = self.window
        w.set_split_view(True)
        self.settle()
        left, right = w.panes
        w.activate_pane(left)
        w.hidden_action.trigger()
        with patch.object(w, 'apply_hidden_filter') as update:
            w.run_in_pane_silent(right, lambda: self.assertFalse(w.hidden.isChecked()))
            update.assert_not_called()
        self.assertTrue(w.hidden.isChecked())

    def test_scope_keeps_explicit_folder_exceptions(self):
        w = self.window
        self.settings.setValue('view/remember-per-folder', True)
        w.hidden_action.trigger()
        w.navigate(str(self.folders[1]))
        self.settle()
        self.assertFalse(w.hidden.isChecked())
        w.navigate(str(self.folders[0]))
        self.settle()
        self.assertTrue(w.hidden.isChecked())
        self.settings.setValue('view/remember-per-folder', False)
        w.restore_visibility_scope()
        self.assertFalse(w.hidden.isChecked())

    def test_toggle_between_remote_batches_filters_both_batches(self):
        from unittest.mock import patch
        from threading import Event
        from mirivue.platform_services import services
        w = self.window
        release = Event()

        def batches(location, cancelled, changed):
            for name in ('first', 'second'):
                yield [dict(name=name, url=location + '/' + name, hidden=True),
                       dict(name=name + '.txt', url=location + '/' + name + '.txt', hidden=False)]
                if name == 'first':
                    release.wait(5)

        with patch.object(services, 'inventory_batches', side_effect=batches) as calls:
            w.navigate('smb://example.invalid/share')
            try:
                from mirivue.ui_contract import _wait_native_contract
                _wait_native_contract(self.app, lambda: len(w.model.rows) == 1, 'premier lot absent')
                self.assertTrue(w.scanning)
                w.hidden_action.trigger()
            finally:
                release.set()
            self.settle()
            self.assertEqual(len(w.model.rows), 4)
            w.hidden_action.trigger()
            self.assertEqual([r.values[0] for r in w.model.rows], ['first.txt', 'second.txt'])
            self.assertEqual(calls.call_count, 1)

    def test_deleted_hidden_entry_is_not_revealed_from_cache(self):
        from mirivue.ui_contract import _wait_native_contract
        w = self.window
        folder = self.folders[1]
        hidden = folder / '.secret'
        hidden.touch()
        w.navigate(str(folder))
        self.settle()
        self.assertIn(hidden, w.model.hidden_rows)
        hidden.unlink()
        w.watch_visible_directories()
        w.sync_visible_directories()
        _wait_native_contract(self.app, lambda: hidden not in w.model.hidden_rows, 'entrée obsolète')
        w.hidden_action.trigger()
        self.assertNotIn(hidden, [r.path for r in w.model.rows])

    def test_real_split_command_line_hides_both_initial_folders(self):
        self.saved_visible_hidden()
        self.settings.sync()
        program = r'''
import sys, time, traceback
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication
import mirivue.app as module
settings = QSettings(sys.argv.pop(1), QSettings.IniFormat)
module.mirivue_settings = lambda: settings
module.Window.show_first_use_help = lambda self: None
original_exec = QApplication.exec
def checked_exec():
    application = QApplication.instance()
    deadline = time.monotonic() + 7
    def inspect():
        try:
            window = next(w for w in application.topLevelWidgets() if isinstance(w, module.Window))
            if any(p.scanning for p in window.panes):
                assert time.monotonic() < deadline, 'startup listing timed out'
                QTimer.singleShot(10, inspect)
                return
            assert window.split_enabled and len(window.panes) == 2
            for pane in window.panes:
                assert not pane.hidden_state, str(pane.folder)
                if pane.native_navigator is not None:
                    assert not pane.native_navigator.shows_hidden_folders(), str(pane.folder)
                assert [r.path.name for r in pane.model.rows] == ['note.txt']
            print('STARTUP_HIDDEN_OK', flush=True)
            window.quit_requested = True
            window.close()
            application.exit(0)
        except BaseException:
            traceback.print_exc()
            application.exit(1)
    QTimer.singleShot(100, inspect)
    return original_exec()
QApplication.exec = staticmethod(checked_exec)
module.main()
'''
        result = subprocess.run([sys.executable, '-c', program, self.settings.fileName(),
            '--new-window', '--split', *map(str, self.folders[:2])],
            env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('STARTUP_HIDDEN_OK', result.stdout)


if __name__ == '__main__':
    unittest.main()
