from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import publish_release as publish
from overlay_policy import OverlayPolicyError


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("/unused")
        self.base = "a" * 40
        self.tree = "b" * 40
        self.head = "c" * 40
        self.commit = "d" * 40
        self.digest = "e" * 64
        self.tag = "v1.11.0"
        self.env = {"GITHUB_REPOSITORY": publish.REPOSITORY, "GITHUB_REF": publish.MAIN_REF,
                    "GITHUB_WORKFLOW_REF": f"{publish.REPOSITORY}/.github/workflows/release-update.yml@refs/heads/main",
                    "GITHUB_EVENT_NAME": "workflow_dispatch", "DRY_RUN": "false", "PREPARE_RESULT": "success",
                    "GITHUB_SHA": self.base, "GITHUB_RUN_ID": "10", "GITHUB_RUN_ATTEMPT": "2",
                    "PREPARE_ATTEMPT": "1", "ARTIFACT_ID": "20", "ARTIFACT_DIGEST": self.digest}
        self.evidence = {"base": self.base, "tree": self.tree, "run": "10", "attempt": "1",
                         "tag": self.tag, "commit": self.commit, "metadata_sha256": self.digest,
                         "archive_mode": "generation"}
        self.git_env = {}

    def test_untrusted_or_dry_run_context_stops_before_api(self):
        for key, value in (("DRY_RUN", "true"), ("GITHUB_REF", "refs/heads/topic"),
                           ("PREPARE_RESULT", "failure"), ("GITHUB_WORKFLOW_REF", "other")):
            with self.subTest(key=key), patch.object(publish, "verify_checkout") as checkout, \
                 patch.object(publish, "gh_api") as api:
                with self.assertRaises(OverlayPolicyError):
                    publish.publication_preflight(self.root, {**self.env, key: value}, self.git_env)
                checkout.assert_not_called()
                api.assert_not_called()

    def test_exact_artifact_attempt_digest_and_successful_prepare(self):
        jobs = {"total_count": 1, "jobs": [{"name": "Prepare", "conclusion": "success",
                 "head_sha": self.base, "run_id": 10, "run_attempt": 1}]}
        artifact = {"id": 20, "name": "release-handoff-10-1", "expired": False,
                    "digest": "sha256:" + self.digest,
                    "workflow_run": {"id": 10, "head_sha": self.base, "head_branch": "main"}}
        with patch.object(publish, "verify_checkout"), patch.object(publish, "verify_origin"), \
             patch.object(publish, "verify_remote_base"):
            for changed in ({}, {"digest": "sha256:" + "f" * 64}, {"name": "release-handoff-10-2"}):
                with self.subTest(changed=changed), patch.object(publish, "gh_api", side_effect=[jobs, {**artifact, **changed}]):
                    if changed:
                        with self.assertRaisesRegex(OverlayPolicyError, "Artifact does not belong"):
                            publish.publication_preflight(self.root, self.env, self.git_env)
                    else:
                        publish.publication_preflight(self.root, self.env, self.git_env)

    def test_conflicting_pr_and_wrong_branch_stop_before_crates(self):
        with patch.object(publish, "verify_remote_base"), \
             patch.object(publish, "remote_ref", return_value=self.head), \
             patch.object(publish, "git", return_value=b"wrong\n"), \
             patch.object(publish.crates, "publish") as crates:
            for conflicts in ([{"title": "other"}], []):
                with self.subTest(conflicts=conflicts), patch.object(publish, "pull_requests", return_value=([], conflicts)):
                    with self.assertRaises(OverlayPolicyError):
                        publish.publish_candidate(self.root, self.tag, self.tree, self.evidence, self.root, self.git_env)
            crates.assert_not_called()

    def test_exact_existing_draft_reused_only_after_crates_verification(self):
        pull = {"state": "open", "draft": True, "html_url": "https://example.invalid/pr",
                "head": {"sha": self.head}, "base": {"sha": self.base, "ref": "main",
                "repo": {"full_name": publish.REPOSITORY}}}
        with patch.object(publish, "verify_remote_base"), \
             patch.object(publish, "remote_ref", return_value=self.head), \
             patch.object(publish, "pull_requests", return_value=([pull], [])), \
             patch.object(publish, "resolve_tag", return_value=self.commit), \
             patch.object(publish, "git", side_effect=[b"", f"{self.head}\n{self.tree}\n".encode(),
                                                       f"{self.head} {self.base}\n".encode()]) as git, \
             patch.dict(os.environ, {"GH_TOKEN": "test-token"}), \
             patch.object(publish.crates, "publish", return_value="reuse") as crates, \
             patch.object(publish.subprocess, "run") as command:
            result = publish.publish_candidate(self.root, self.tag, self.tree, self.evidence, self.root, self.git_env)
            self.assertEqual(result, pull["html_url"])
            crates.assert_called_once()
            self.assertEqual(git.call_count, 3)
            command.assert_not_called()

    def test_crates_failure_never_pushes_or_opens_pr(self):
        with patch.object(publish, "verify_remote_base"), \
             patch.object(publish, "remote_ref", return_value=None), \
             patch.object(publish, "pull_requests", return_value=([], [])), \
             patch.object(publish, "resolve_tag", return_value=self.commit), \
             patch.dict(os.environ, {"GH_TOKEN": "test-token"}), \
             patch.object(publish.crates, "publish", side_effect=publish.crates.GitHubError("public download failed")), \
             patch.object(publish, "git") as git, patch.object(publish.subprocess, "run") as command:
            with self.assertRaisesRegex(publish.crates.GitHubError, "public download failed"):
                publish.publish_candidate(self.root, self.tag, self.tree, self.evidence, self.root, self.git_env)
            git.assert_not_called()
            command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
