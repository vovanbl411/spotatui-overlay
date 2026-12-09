import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import prepare_spotatui_release as p

class MixedManifestTests(unittest.TestCase):
    def test_legacy_and_archive_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / p.PACKAGE_DIR
            package.mkdir(parents=True)
            template = 'CRATES="\n\tserde@1.0.0\n"\n' + p.SOURCE_DECLARATION + '\nLICENSE="MIT"\n'
            (package / "spotatui-1.0.0-r1.ebuild").write_text(template)
            new = p.archive_ebuild(template)
            self.assertEqual(p.archive_ebuild(new), new)
            (package / "spotatui-1.1.0.ebuild").write_text(new)
            names = {"serde-1.0.0.crate", "spotatui-1.0.0.tar.gz", "spotatui-1.1.0.tar.gz",
                     "spotatui-1.1.0-overlay-crates.tar.xz"}
            manifest = "".join(f"DIST {name} 1 BLAKE2B {'a'*128} SHA512 {'b'*128}\n" for name in sorted(names))
            (package / "Manifest").write_text(manifest)
            self.assertEqual(p.check_manifest(root), 4)
            (package / "Manifest").write_text(manifest.replace("serde-1.0.0.crate", "wrong.crate"))
            with self.assertRaises(p.AutomationError):
                p.check_manifest(root)
