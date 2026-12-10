"""提出版の静的配布物が画像に依存せず、ライセンスを同梱することを確認する。"""

import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from scripts.package_artifacts import STATIC_FILES, make_archive, source_files


class PortfolioStaticTests(unittest.TestCase):
    def test_text_dashboard_assets_and_notices_are_packaged(self):
        root = Path(__file__).resolve().parents[1]
        files = [("index.html", root / "static/index.html"), *source_files(root, STATIC_FILES)]
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "static.zip"
            make_archive(archive, files)
            with ZipFile(archive) as output:
                names = set(output.namelist())
                self.assertIn("static/vendor/Chart.js-LICENSE.md", names)
                self.assertIn("static/vendor/kurkle-color-LICENSE.md", names)
                self.assertFalse(any(name.startswith("static/images/ranks/") for name in names))
                self.assertNotIn(b'id="rank-icon"', output.read("index.html"))
                self.assertNotIn(b"/static/images/ranks/", output.read("static/dashboard.js"))
