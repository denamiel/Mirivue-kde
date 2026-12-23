"""Regression tests for local preferences and disconnected network mounts."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import mock_open, patch

from PySide6.QtCore import QSettings
from mirivue.settings_privacy import saved_location, clean_saved_settings
from mirivue.mounts import network_mount


class TestPreferences(unittest.TestCase):
    def test_location_round_trip(self):
        for value in ('/tmp/a:b@c', '/local/sftp://a:b@host', 'sftp://a@host/x:y@z', 'smb://[::1]:22/share'):
            self.assertEqual(saved_location(value), value)
        self.assertEqual(saved_location('sftp://a:p%40ss:word@[::1]:22/a%2Fb?q=1#x'),
                         'sftp://a@[::1]:22/a%2Fb?q=1#x')
        self.assertEqual(saved_location('smb://:secret@host/share'), 'smb://host/share')

    def test_previous_preferences_are_cleaned_idempotently(self):
        with tempfile.TemporaryDirectory() as tmp:
            filename = str(Path(tmp) / 'settings.ini')
            settings = QSettings(filename, QSettings.IniFormat)
            url = 'sftp://user:dummySecret@host/music'
            for key in ('folder', 'startup/path', 'panes/right-folder'):
                settings.setValue(key, url)
            settings.setValue('session/tabs-v1', json.dumps({'tabs': [{'locations': [url]}]}))
            settings.setValue('view/folder-styles-v1', {url: {'hidden': True}})
            settings.setValue('library-v1/history', json.dumps([{'path': url}]))
            settings.setValue('library-v1/media-profiles', json.dumps({url: 'audio'}))
            settings.setValue('unrelated', 'unchanged')
            settings.sync()
            clean_saved_settings(settings)
            clean_saved_settings(settings)
            saved = QSettings(filename, QSettings.IniFormat)
            for key in saved.allKeys():
                self.assertNotIn('dummySecret', str(saved.value(key)))
            self.assertEqual(saved.value('unrelated'), 'unchanged')
            self.assertTrue(saved.value('view/folder-styles-v1')['sftp://user@host/music']['hidden'])
            self.assertEqual(json.loads(saved.value('session/tabs-v1'))['tabs'][0]['locations'],
                             ['sftp://user@host/music'])

    def test_mount_detection_never_probes_target(self):
        mounts = ('1 0 0:1 / / rw - ext4 /dev/sda rw\n'
                  '2 1 0:2 / /mnt/my\\040share rw - nfs4 server:/x rw\n'
                  '3 2 0:3 / /mnt/my\\040share/local rw - tmpfs none rw\n')
        with patch('builtins.open', mock_open(read_data=mounts)):
            self.assertTrue(network_mount('/mnt/my share/a'))
            self.assertFalse(network_mount('/mnt/my share/local/b'))
            self.assertFalse(network_mount('/mnt/my shared'))
