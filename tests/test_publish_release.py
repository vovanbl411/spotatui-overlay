from __future__ import annotations

import os
import io
import subprocess
from contextlib import ExitStack, contextmanager, redirect_stdout, redirect_stderr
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


    @contextmanager
    def new_branch_scenario(self):
        ref = f"refs/heads/automation/spotatui-{self.tag}"
        self.branch_ref = ref
        self.local_commit = "f" * 40
        self.draft = {"state": "open", "draft": True, "html_url": "https://example.invalid/pr",
                      "head": {"sha": self.local_commit}, "base": {"sha": self.base, "ref": "main",
                      "repo": {"full_name": publish.REPOSITORY}}}
        with ExitStack() as stack:
            mocks = {}
            for name in ("verify_remote_base", "remote_ref", "pull_requests", "resolve_tag", "git"):
                mocks[name] = stack.enter_context(patch.object(publish, name))
            mocks["crates"] = stack.enter_context(patch.object(publish.crates, "publish", return_value="generation"))
            mocks["command"] = stack.enter_context(patch.object(publish.subprocess, "run"))
            stack.enter_context(patch.dict(os.environ, {"GH_TOKEN": "test-token"}))
            mocks["remote_ref"].side_effect = [None, None, None, self.local_commit]
            mocks["pull_requests"].side_effect = [([], [])] * 5 + [([self.draft], [])]
            mocks["resolve_tag"].return_value = self.commit
            mocks["git"].side_effect = [b"", (self.local_commit + "\n").encode(),
                                        f"{self.tree}\n{self.base}\n".encode(),
                                        f"*\tHEAD:{ref}\t[new branch]\n".encode()]
            yield mocks

    def publish(self):
        return publish.publish_candidate(self.root, self.tag, self.tree, self.evidence, self.root, self.git_env)

    def test_new_branch_success(self):
        with self.new_branch_scenario() as m:
            self.assertEqual(self.publish(), self.draft["html_url"])
            m["crates"].assert_called_once()
            m["command"].assert_called_once()
            self.assertEqual(m["git"].call_count, 4)
            self.assertIn(f"--force-with-lease={self.branch_ref}:", m["git"].call_args.args)
            self.assertIn("--draft", m["command"].call_args.args[0])

    def test_stale_main_before_first_write(self):
        with self.new_branch_scenario() as m:
            m["verify_remote_base"].side_effect = OverlayPolicyError("Remote main differs")
            with self.assertRaisesRegex(OverlayPolicyError, "Remote main differs"):
                self.publish()
            m["crates"].assert_not_called()
            m["git"].assert_not_called()
            m["command"].assert_not_called()

    def test_branch_race_before_crates(self):
        with self.new_branch_scenario() as m:
            m["remote_ref"].side_effect = [None, self.head]
            with self.assertRaisesRegex(OverlayPolicyError, "Remote state changed before crates publication"):
                self.publish()
            m["crates"].assert_not_called()
            m["git"].assert_not_called()
            m["command"].assert_not_called()

    def test_state_changes_after_crates_publication_stop_before_push(self):
        for changed in ("main", "branch", "pr"):
            with self.subTest(changed=changed), self.new_branch_scenario() as m:
                if changed == "main":
                    m["verify_remote_base"].side_effect = [None, None, OverlayPolicyError("Remote main differs")]
                elif changed == "branch":
                    m["remote_ref"].side_effect = [None, None, self.head]
                else:
                    m["pull_requests"].side_effect = [([], []), ([], []), ([], [{"title": "other"}])]
                with self.assertRaises(OverlayPolicyError):
                    self.publish()
                m["crates"].assert_called_once()
                m["git"].assert_not_called()
                m["command"].assert_not_called()

    def test_pr_race_before_push(self):
        with self.new_branch_scenario() as m:
            m["pull_requests"].side_effect = [([], [])] * 3 + [([], [{"title": "other"}])]
            with self.assertRaisesRegex(OverlayPolicyError, "PR state changed before push"):
                self.publish()
            self.assertEqual(m["git"].call_count, 3)
            m["command"].assert_not_called()

    def test_unconfirmed_or_failed_push_never_creates_pr(self):
        for result in (b"Everything up-to-date\n", OverlayPolicyError("Git push failed")):
            with self.subTest(result=result), self.new_branch_scenario() as m:
                m["git"].side_effect = [b"", (self.local_commit + "\n").encode(),
                                        f"{self.tree}\n{self.base}\n".encode(), result]
                with self.assertRaises(OverlayPolicyError):
                    self.publish()
                self.assertEqual(m["git"].call_count, 4)
                m["command"].assert_not_called()

    def test_branch_or_pr_changes_after_push_stop_pr_creation(self):
        for changed in ("branch", "pr"):
            with self.subTest(changed=changed), self.new_branch_scenario() as m:
                if changed == "branch":
                    m["remote_ref"].side_effect = [None, None, None, self.head]
                else:
                    m["pull_requests"].side_effect = [([], [])] * 4 + [([], [{"title": "other"}])]
                with self.assertRaises(OverlayPolicyError):
                    self.publish()
                self.assertEqual(m["git"].call_count, 4)
                m["command"].assert_not_called()

    def test_ambiguous_pr_creation_is_not_success(self):
        for kind in ("missing", "ready", "wrong-head"):
            with self.subTest(kind=kind), self.new_branch_scenario() as m:
                result = [] if kind == "missing" else [{**self.draft, "draft": False}] if kind == "ready" else [{**self.draft, "head": {"sha": self.head}}]
                m["pull_requests"].side_effect = [([], [])] * 5 + [(result, [])]
                with self.assertRaisesRegex(OverlayPolicyError, "Draft PR could not be confirmed"):
                    self.publish()
                m["command"].assert_called_once()

    def test_retry_after_branch_creation_reuses_exact_branch_without_push(self):
        with self.new_branch_scenario() as m:
            m["remote_ref"].side_effect = None
            m["remote_ref"].return_value = self.local_commit
            m["pull_requests"].side_effect = [([], [])] * 4 + [([self.draft], [])]
            m["git"].side_effect = [b"", f"{self.local_commit}\n{self.tree}\n".encode(),
                                    f"{self.local_commit} {self.base}\n".encode()]
            m["crates"].return_value = "reuse"
            self.assertEqual(self.publish(), self.draft["html_url"])
            self.assertEqual(m["git"].call_count, 3)
            m["crates"].assert_called_once()
            m["command"].assert_called_once()

    def test_failed_pr_creation_reports_remote_state_without_retry_or_cleanup(self):
        with self.new_branch_scenario() as m:
            m["command"].side_effect = subprocess.TimeoutExpired("gh pr create", 60)
            m["remote_ref"].side_effect = [None, None, None, self.local_commit, self.local_commit]
            m["pull_requests"].side_effect = [([], [])] * 5 + [([self.draft], [])]
            with patch.object(publish, "publication_preflight"), \
                 patch.object(publish, "read_artifact", return_value=(self.evidence, b"patch", self.root)), \
                 patch.object(publish, "stage_candidate", return_value=(self.tag, self.tree)), \
                 patch.dict(os.environ, {**self.env, "RELEASE_TAG": self.tag}), \
                 patch.object(sys, "argv", ["publish_release.py", "--download", str(self.root)]), \
                 redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()):
                self.assertEqual(publish.main(), 1)
            self.assertIn(self.local_commit, output.getvalue())
            self.assertIn(self.draft["html_url"], output.getvalue())
            self.assertEqual(m["git"].call_count, 4)
            m["command"].assert_called_once()
            m["crates"].assert_called_once()


if __name__ == "__main__":
    unittest.main()
