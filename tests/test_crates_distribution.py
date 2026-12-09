import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import crates_distribution as d
import prepare_spotatui_release as p


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.version = "1.2.4"
        archive, metadata = d.names(self.version)
        self.archive = self.root / archive
        self.metadata = self.root / metadata
        self.archive.write_bytes(b"archive bytes")
        self.candidate = self.root / f"spotatui-{self.version}.ebuild"
        self.candidate.write_text(p.archive_ebuild('CRATES="\n\tserde@1.0.0\n"\n' + p.SOURCE_DECLARATION + '\nLICENSE="MIT"\n'))
        self.source = self.root / "source.tar.gz"
        self.source.write_bytes(b"source")
        self.lock = self.root / "Cargo.lock"
        self.lock.write_bytes(b"lock")
        self.data = d.create_metadata(self.version, "a"*40, self.root, self.source, self.lock, self.archive, self.candidate, self.root)
        self.metadata.write_text(json.dumps(self.data))
        self.manifest = self.root / "Manifest"
        data = self.archive.read_bytes()
        self.manifest.write_text(f"DIST {archive} {len(data)} BLAKE2B {hashlib.blake2b(data).hexdigest()} SHA512 {hashlib.sha512(data).hexdigest()}\n")

    def test_bundle_and_source_identity(self):
        self.assertEqual(d.validate_bundle(self.root, self.version, self.candidate, self.manifest, d.sha256(self.metadata)), self.data)
        d.validate_identity(self.data, "a"*40, self.source, self.lock)
        self.lock.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            d.validate_identity(self.data, "a"*40, self.source, self.lock)

    def test_bundle_rejects_changed_archive_or_license(self):
        digest = d.sha256(self.metadata)
        original = self.candidate.read_text()
        self.candidate.write_text(original.replace('LICENSE="MIT"', 'LICENSE="BSD"'))
        with self.assertRaises(ValueError):
            d.validate_bundle(self.root, self.version, self.candidate, self.manifest, digest)
        self.candidate.write_text(original)
        self.archive.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            d.validate_bundle(self.root, self.version, self.candidate, self.manifest, digest)

    def test_rejects_duplicate_metadata_field(self):
        self.metadata.write_text('{"schema_version":1,"schema_version":1}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            d.read_metadata(self.metadata, self.version)
