import unittest
from mirivue import __version__
from mirivue.jobs import render_guide_html


class GuideVersionTests(unittest.TestCase):
    def test_both_languages_render_current_version(self):
        for language in ("fr", "en"):
            with self.subTest(language=language):
                document = render_guide_html(language)
                self.assertIn(f"<h1>Mirivue {__version__}</h1>", document)
                self.assertNotIn("{MIRIVUE_VERSION}", document)
                self.assertNotIn("RC181", document)
                self.assertNotIn("RC162", document)
                self.assertNotIn("./Installer.sh --rollback", document)


if __name__ == "__main__":
    unittest.main()
