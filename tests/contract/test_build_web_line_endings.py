import tempfile
import unittest
from pathlib import Path

from scripts.build_web import collect_assets


class BuildWebLineEndingTests(unittest.TestCase):
    def test_text_asset_hash_ignores_crlf(self):
        with tempfile.TemporaryDirectory(prefix="lc150-web-hash-") as directory:
            web = Path(directory)
            asset = web / "app.js"
            asset.write_bytes(b"const value = 1;\n")
            lf_hash = collect_assets(web)["app.js"]
            asset.write_bytes(b"const value = 1;\r\n")
            self.assertEqual(collect_assets(web)["app.js"], lf_hash)

    def test_binary_asset_hash_keeps_original_bytes(self):
        with tempfile.TemporaryDirectory(prefix="lc150-web-hash-") as directory:
            web = Path(directory)
            asset = web / "icon.png"
            asset.write_bytes(b"\x89PNG\r\n")
            first = collect_assets(web)["icon.png"]
            asset.write_bytes(b"\x89PNG\n")
            self.assertNotEqual(collect_assets(web)["icon.png"], first)


if __name__ == "__main__":
    unittest.main()