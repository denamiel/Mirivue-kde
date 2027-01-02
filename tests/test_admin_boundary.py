"""Qualification of admin URL encoding and refusal of implicit entry."""
import os
import subprocess
import unittest
from PySide6.QtCore import QUrl
from mirivue.locations import is_administrative_location
from mirivue.launch_targets import is_browsable_location, parse_launch_requests
from mirivue.platform_services import services

class TestAdminBoundary(unittest.TestCase):
    def test_explicit_native_target_encodes_local_path(self):
        helper=services.tool_path('mirivue-kio-open')
        if not helper:
            if os.environ.get('MIRIVUE_TEST_UNPRIVILEGED'):
                self.fail('Native KIO helper missing')
            self.skipTest('Native KIO helper missing')
        raw='/tmp/nom #?%é / fichier :'
        result=subprocess.run([helper,'--admin-target',raw],capture_output=True,check=True)
        uri=QUrl.fromEncoded(result.stdout.strip())
        self.assertEqual(uri.scheme(),'admin')
        self.assertEqual(uri.path(),raw)
        self.assertFalse(uri.hasQuery())
        self.assertFalse(uri.hasFragment())
        self.assertEqual(uri.host(),'')
        for wrong in ('admin:///tmp','smb://server/share','relative','//server/path',':/resource'):
            bad=subprocess.run([helper,'--admin-target',wrong],capture_output=True)
            self.assertNotEqual(bad.returncode,0)
        # Ordinary open must never trigger the admin worker or default handler.
        refused=subprocess.run([helper,'admin:///tmp'],capture_output=True,timeout=10)
        self.assertNotEqual(refused.returncode,0)

    def test_isolated_admin_reader_rejects_malformed_requests_before_gui(self):
        helper=services.tool_path('mirivue-kio-open')
        if not helper:
            if os.environ.get('MIRIVUE_TEST_UNPRIVILEGED'):
                self.fail('Native KIO helper missing')
            self.skipTest('Native KIO helper missing')
        bad=(b'',b'/',b'admin:///tmp',b'//server/path',b'/tmp/../home',
             b'/tmp/./folder',b'/tmp/folder/',b'/tmp/a\x00b',b'/tmp/a\nb',
             b'/tmp/\xff',b'/'+b'x'*4096)
        for payload in bad:
            with self.subTest(payload=payload[:40]):
                result=subprocess.run([helper,'--admin-read-only'],input=payload,
                                      capture_output=True,timeout=10)
                self.assertEqual(result.returncode,2)
                self.assertEqual(result.stdout,b'')
        # A supplied argv path is never a substitute for the private stdin.
        bad_argv=subprocess.run([helper,'--admin-read-only','/tmp'],capture_output=True,timeout=10)
        self.assertNotEqual(bad_argv.returncode,0)

    def test_external_and_generic_kio_requests_cannot_enter_admin(self):
        uri='admin:///tmp/protected'
        self.assertTrue(is_administrative_location(uri))
        self.assertTrue(is_administrative_location('ADMIN:/tmp'))
        self.assertFalse(is_administrative_location('/tmp/admin:local'))
        self.assertFalse(is_browsable_location(uri))
        self.assertEqual(parse_launch_requests([uri]),())
        with self.assertRaises(OSError):
            list(services.inventory_batches(uri,lambda:False))
        self.assertFalse(services.open_kio_location(uri))
        ok, message=services.transfer_kio([uri],'/tmp',move=False)
        self.assertFalse(ok)

if __name__=='__main__':
    unittest.main()
