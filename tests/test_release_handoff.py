from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from release_handoff import accepted, candidate_tree, read_artifact, git, require
from overlay_policy import OverlayPolicyError
import publish_release as publish


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        subprocess.run(["git", "init", "--object-format=sha1", "-q", str(self.root)], check=True)
        git(self.root, "config", "user.name", "test")
        git(self.root, "config", "user.email", "test@example.invalid")
        git(self.root, "config", "commit.gpgsign", "false")
        self.package = self.root / "media-sound/spotatui"
        self.package.mkdir(parents=True)
        for version in ("1.9.0", "1.10.0"):
            self.add_version(version)
        (self.package / "Manifest").write_text("base\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "base")

    def add_version(self, version):
        (self.package / f"spotatui-{version}.ebuild").write_text("ebuild\n")

    def test_rotation_and_exact_tree(self):
        self.assertEqual(accepted(self.root), ("1.9.0", "1.10.0"))
        self.add_version("1.11.0")
        (self.package / "spotatui-1.9.0.ebuild").unlink()
        (self.package / "Manifest").write_text("candidate\n")
        git(self.root, "add", "-A")
        tree = candidate_tree(self.root, "1.11.0", "1.9.0")
        self.assertEqual(tree, git(self.root, "write-tree").decode().strip())
        self.assertEqual(accepted(self.root), ("1.10.0", "1.11.0"))
        (self.root / "unexpected").write_text("unexpected\n")
        git(self.root, "add", ".")
        with self.assertRaises(OverlayPolicyError):
            candidate_tree(self.root, "1.11.0", "1.9.0")

    def test_stage_candidate_matches_prepared_tree_and_rejects_tampering(self):
        base = git(self.root, "rev-parse", "HEAD").decode().strip()
        self.add_version("1.11.0")
        (self.package / "spotatui-1.9.0.ebuild").unlink()
        (self.package / "Manifest").write_text("candidate\n")
        git(self.root, "add", "-A")
        tree = candidate_tree(self.root, "1.11.0", "1.9.0")
        diff = git(self.root, "diff", "--cached", "--binary", "--full-index", "--no-renames")
        commit = "b" * 40
        evidence = {"base": base, "tree": tree, "run": "10", "attempt": "1",
                    "tag": "v1.11.0", "commit": commit, "archive_mode": "generation",
                    "metadata_sha256": "c" * 64}
        env = {"GITHUB_SHA": base, "GITHUB_RUN_ID": "10", "PREPARE_ATTEMPT": "1",
               "RELEASE_TAG": "v1.11.0"}
        for expected_tree in ("d" * 40, tree):
            git(self.root, "reset", "--hard", base)
            with patch.object(publish, "resolve_tag", return_value=commit), \
                 patch.object(publish, "validate_overlay"), \
                 patch.object(publish.distribution, "verify_rotation_manifest"), \
                 patch.object(publish.distribution.packaging, "archive_ebuild", return_value="ebuild\n"), \
                 patch.object(publish.distribution, "validate_bundle", return_value={"upstream_commit": commit}) as verify:
                if expected_tree != tree:
                    with self.assertRaisesRegex(OverlayPolicyError, "differs from Prepare"):
                        publish.stage_candidate(self.root, {**evidence, "tree": expected_tree}, diff, self.root, env)
                    verify.assert_not_called()
                else:
                    self.assertEqual(publish.stage_candidate(self.root, evidence, diff, self.root, env),
                                     ("v1.11.0", tree))
                    verify.assert_called_once()

    def test_artifact_rejects_extra_files_and_symlinks(self):
        artifact = self.root / "artifact"
        artifact.mkdir()
        (artifact / "release.json").write_text("{}")
        (artifact / "candidate.patch").write_text("patch")
        for suffix in (".tar.xz", ".json"):
            (artifact / ("spotatui-1.11.0-overlay-crates" + suffix)).write_text("data")
        self.assertEqual(read_artifact(artifact, "v1.11.0")[0], {})
        extra = artifact / "extra"
        extra.write_text("extra")
        with self.assertRaises(OverlayPolicyError):
            read_artifact(artifact, "v1.11.0")
        extra.unlink()
        (artifact / "candidate.patch").unlink()
        (artifact / "candidate.patch").symlink_to(self.package / "Manifest")
        with self.assertRaises(OverlayPolicyError):
            read_artifact(artifact, "v1.11.0")


if __name__ == "__main__":
    unittest.main()
