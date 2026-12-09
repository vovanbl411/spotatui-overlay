#!/usr/bin/env python3
"""Publish the verified rotation using Git and GitHub CLI."""
from __future__ import annotations

import argparse
import base64
import os
import re
import subprocess
import sys
from pathlib import Path

from overlay_policy import OverlayPolicyError, validate_overlay
from prepare_release import resolve_tag
from release_handoff import SHA, DIGEST, MANIFEST, accepted, candidate_tree, git, read_artifact, require, verify_checkout
from watch_release import gh_api
import crates_distribution as distribution
import crates_github as crates
import tempfile

REPOSITORY = "vovanbl411/spotatui-overlay"
REMOTE_URL = f"https://github.com/{REPOSITORY}.git"
MAIN_REF = "refs/heads/main"
WORKFLOW_REFS = {f"{REPOSITORY}/.github/workflows/{name}@{MAIN_REF}"
                 for name in ("release-watcher.yml", "release-update.yml")}


def verify_origin(root: Path, remote_url: str, git_env: dict[str, str] | None) -> None:
    allowed = {remote_url}
    if remote_url == REMOTE_URL:
        allowed.add(REMOTE_URL.removesuffix(".git"))
    configured = git(
        root, "config", "--get-regexp", r"^remote\.origin\.(url|pushurl)$", env=git_env
    ).decode("utf-8").splitlines()
    fetch = [line.removeprefix("remote.origin.url ") for line in configured
             if line.startswith("remote.origin.url ")]
    push = [line.removeprefix("remote.origin.pushurl ") for line in configured
            if line.startswith("remote.origin.pushurl ")]
    if len(fetch) != 1 or fetch[0] not in allowed or len(push) > 1 or any(url not in allowed for url in push):
        raise OverlayPolicyError("Origin is not the intended release publication remote.")
    for args in (("get-url", "--all", "origin"), ("get-url", "--push", "--all", "origin")):
        urls = git(root, "remote", *args, env=git_env).decode("utf-8").splitlines()
        if len(urls) != 1 or urls[0] not in allowed:
            raise OverlayPolicyError("Origin is not the intended release publication remote.")


def remote_ref(root: Path, ref: str, git_env: dict[str, str] | None) -> str | None:
    result = git(root, "ls-remote", "--refs", "origin", ref, env=git_env)
    if not result:
        return None
    match = re.fullmatch(rb"([0-9a-f]{40})\t" + re.escape(ref.encode()) + rb"\n", result)
    if not match:
        raise OverlayPolicyError(f"Remote returned inconclusive state for {ref}.")
    return match[1].decode("ascii")


def verify_remote_base(root: Path, base: str, git_env: dict[str, str] | None) -> None:
    if remote_ref(root, MAIN_REF, git_env) != base:
        raise OverlayPolicyError("Remote main differs from the validated handoff base.")


def authenticated_git_environment(token: str) -> dict[str, str]:
    credentials = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    return {
        **os.environ,
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {credentials}",
    }


def positive_id(value: str) -> bool:
    return re.fullmatch(r"[1-9][0-9]*", value) is not None


def publication_preflight(root: Path, env: dict, git_env: dict) -> None:
    require(env.get("GITHUB_REPOSITORY") == REPOSITORY and env.get("GITHUB_REF") == MAIN_REF
            and env.get("GITHUB_WORKFLOW_REF") in WORKFLOW_REFS
            and env.get("GITHUB_EVENT_NAME") in {"schedule", "workflow_dispatch"}
            and env.get("DRY_RUN") == "false" and env.get("PREPARE_RESULT") == "success",
            "Untrusted publication context or unsuccessful Prepare.")
    verify_checkout(root, env["GITHUB_SHA"])
    verify_origin(root, REMOTE_URL, git_env)
    verify_remote_base(root, env["GITHUB_SHA"], git_env)
    run, attempt, current = (env[key] for key in ("GITHUB_RUN_ID", "PREPARE_ATTEMPT", "GITHUB_RUN_ATTEMPT"))
    artifact_id, digest = env["ARTIFACT_ID"], env["ARTIFACT_DIGEST"]
    require(all(positive_id(value) for value in (run, attempt, current, artifact_id))
            and int(attempt) <= int(current) and DIGEST.fullmatch(digest) is not None,
            "Invalid Prepare attempt or artifact identity.")
    # The original successful Prepare may belong to an earlier attempt of this run.
    result = gh_api(f"repos/{REPOSITORY}/actions/runs/{run}/attempts/{attempt}/jobs", "per_page=100")
    require(isinstance(result, dict) and isinstance(result.get("jobs"), list)
            and result.get("total_count") == len(result["jobs"]), "Incomplete Prepare job listing.")
    jobs = [job for job in result["jobs"] if job.get("name") in {"Prepare", "Update / Prepare"}]
    require(len(jobs) == 1 and jobs[0].get("conclusion") == "success"
            and jobs[0].get("head_sha") == env["GITHUB_SHA"]
            and str(jobs[0].get("run_id")) == run and str(jobs[0].get("run_attempt")) == attempt, "Original Prepare is not confirmed successful.")
    artifact = gh_api(f"repos/{REPOSITORY}/actions/artifacts/{artifact_id}")
    origin = artifact.get("workflow_run") if isinstance(artifact, dict) else None
    require(isinstance(origin, dict) and str(origin.get("id")) == run
            and origin.get("head_sha") == env["GITHUB_SHA"] and origin.get("head_branch") == "main"
            and str(artifact.get("id")) == artifact_id
            and artifact.get("name") == f"release-handoff-{run}-{attempt}"
            and artifact.get("expired") is False and artifact.get("digest") == f"sha256:{digest}",
            "Artifact does not belong to the successful Prepare attempt.")


def stage_candidate(root: Path, evidence: dict, patch: bytes, bundle: Path, env: dict) -> tuple[str, str]:
    require(isinstance(evidence, dict) and set(evidence) == {"base", "tree", "run", "attempt", "tag", "commit", "archive_mode", "metadata_sha256"},
            "Invalid candidate evidence")
    require((evidence["base"], evidence["run"], evidence["attempt"]) ==
            (env["GITHUB_SHA"], env["GITHUB_RUN_ID"], env["PREPARE_ATTEMPT"]), "Candidate identity mismatch")
    tag = evidence["tag"]
    require(tag == env["RELEASE_TAG"] and resolve_tag(tag) == evidence["commit"], "Upstream release identity changed")
    require(SHA.fullmatch(evidence["tree"]) is not None and DIGEST.fullmatch(evidence["metadata_sha256"]) is not None
            and evidence["archive_mode"] in {"generation", "reuse"}, "Invalid candidate evidence")
    verify_checkout(root, env["GITHUB_SHA"])
    removed, fallback = accepted(root)
    version = tag[1:]
    require(tuple(map(int, version.split("."))) > tuple(map(int, fallback.split("-r")[0].split("."))), "Candidate is not newer")
    base_manifest = git(root, "show", f"HEAD:{MANIFEST}")
    git(root, "apply", "--index", "--whitespace=error", "-", input=patch)
    tree = candidate_tree(root, version, removed)
    require(tree == evidence["tree"] and accepted(root) == (fallback, version), "Candidate differs from Prepare")
    validate_overlay(root)
    require(not git(root, "diff") and not git(root, "ls-files", "--others", "--exclude-standard"), "Unexpected candidate changes")
    package = root / MANIFEST.parent
    candidate = package / f"spotatui-{version}.ebuild"
    with tempfile.TemporaryDirectory() as directory:
        before = Path(directory) / "Manifest"
        before.write_bytes(base_manifest)
        distribution.verify_rotation_manifest(before, root / MANIFEST, package / f"spotatui-{fallback}.ebuild", candidate)
    baseline = package / f"spotatui-{fallback}.ebuild"
    require(candidate.read_text() == distribution.packaging.archive_ebuild(baseline.read_text()),
            "Candidate changes the accepted packaging contract")
    metadata = distribution.validate_bundle(bundle, version, candidate, root / MANIFEST, evidence["metadata_sha256"])
    require(metadata["upstream_commit"] == evidence["commit"], "Crates source differs from Prepare")
    return tag, tree


def pull_requests(branch: str, title: str) -> tuple[list, list]:
    # gh paginates the real REST collection; no search-index lag or custom HTTP client.
    def list_pulls(*fields: str) -> list:
        pages = gh_api(f"repos/{REPOSITORY}/pulls", "per_page=100", *fields, paginate=True)
        require(isinstance(pages, list) and all(isinstance(page, list) for page in pages), "Incomplete PR listing.")
        return [pull for page in pages for pull in page]
    exact = list_pulls("state=open", f"head={REPOSITORY.split('/')[0]}:{branch}")
    conflicts = [pull for pull in list_pulls("state=open")
                 if (pull["title"] == title or
                     pull["head"]["ref"].startswith("automation/spotatui-")
                     and pull["head"].get("repo") is not None
                     and pull["head"]["repo"]["full_name"] == REPOSITORY)
                 and (pull["head"]["ref"] != branch or pull["head"].get("repo") is None
                      or pull["head"]["repo"]["full_name"] != REPOSITORY)]
    require(all(pull["head"]["ref"] == branch and pull["head"]["repo"] is not None
                and pull["head"]["repo"]["full_name"] == REPOSITORY for pull in exact), "Inconclusive exact-head PR lookup.")
    return exact, conflicts


def matches_pr(pull: dict, commit: str, base: str) -> bool:
    return (pull.get("state") == "open" and pull.get("draft") is True
            and pull["head"]["sha"] == commit and pull["base"]["ref"] == "main"
            and pull["base"]["sha"] == base and pull["base"]["repo"]["full_name"] == REPOSITORY)


def publish_candidate(root: Path, tag: str, tree: str, evidence: dict, bundle: Path, git_env: dict) -> str:
    base = evidence["base"]
    branch, title = f"automation/spotatui-{tag}", f"[release-bump] Spotatui {tag}"
    ref = f"refs/heads/{branch}"
    verify_remote_base(root, base, git_env)
    exact, conflicts = pull_requests(branch, title)
    require(not conflicts, "Another open PR conflicts with this release.")
    head = remote_ref(root, ref, git_env)
    # Inspect any existing branch and PR before the first remote write (including crates).
    if head is not None:
        # Never overwrite an existing branch. Only reuse the exact verified tree on the exact base.
        git(root, "fetch", "--no-tags", "--no-recurse-submodules", "origin", ref, env=git_env)
        actual = git(root, "rev-parse", "FETCH_HEAD", "FETCH_HEAD^{tree}").decode().splitlines()
        parents = git(root, "rev-list", "--parents", "-n", "1", "FETCH_HEAD").decode().split()
        require(actual == [head, tree] and parents == [head, base], "Existing branch differs from verified candidate; owner review required.")
        commit = head
        print(f"Reusing verified {ref} at {commit}", flush=True)
        if exact:
            require(len(exact) == 1 and matches_pr(exact[0], commit, base), "Existing PR requires owner review.")
    else:
        require(not exact, "Open PR for candidate branch requires owner review.")

    verify_remote_base(root, base, git_env)
    require(remote_ref(root, ref, git_env) == head and pull_requests(branch, title) == (exact, conflicts),
            "Remote state changed before crates publication")
    require(resolve_tag(tag) == evidence["commit"], "Upstream tag changed before publication")
    version = tag[1:]
    package = root / MANIFEST.parent
    mode = crates.publish(crates.Client(os.environ["GH_TOKEN"]), version, base, bundle,
                          package / f"spotatui-{version}.ebuild", root / MANIFEST,
                          evidence["metadata_sha256"], expected_mode=evidence["archive_mode"])
    print(f"Crates release: {mode}; public download verified", flush=True)
    verify_remote_base(root, base, git_env)
    require(remote_ref(root, ref, git_env) == head and pull_requests(branch, title) == (exact, conflicts),
            "Remote state changed after crates publication")
    if exact:
        return exact[0]["html_url"]
    if head is None:
        git(root, "-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "-m", f"update: Spotatui {tag}")
        commit = git(root, "rev-parse", "HEAD").decode().strip()
        require(git(root, "rev-parse", "HEAD^{tree}", "HEAD^").decode().splitlines() == [tree, base], "Local commit differs from candidate.")
        verify_remote_base(root, base, git_env)
        require(not any(pull_requests(branch, title)), "PR state changed before push.")
        output = git(root, "push", "--porcelain", f"--force-with-lease={ref}:", "origin", f"HEAD:{ref}", env=git_env)
        require([line for line in output.splitlines() if b"\t" in line] == [f"*\tHEAD:{ref}\t[new branch]".encode()],
                "Push did not confirm creation of a new branch.")
        print(f"Created {ref} at {commit}", flush=True)
    verify_remote_base(root, base, git_env)
    require(remote_ref(root, ref, git_env) == commit, "Candidate branch changed before PR creation.")
    require(not any(pull_requests(branch, title)), "PR state changed before creation.")
    body = (f"Upstream: https://github.com/LargeModGames/spotatui/releases/tag/{tag}\n"
            f"Commit: `{evidence['commit']}`; base: `{base}`\n"
            f"Crates: https://github.com/{REPOSITORY}/releases/tag/crates-{tag}\n"
            f"Prepare: https://github.com/{REPOSITORY}/actions/runs/{evidence['run']}/attempts/{evidence['attempt']}\n\n"
            "Source, Cargo contract, registry archive, Manifest, pkgcheck and Portage resolver passed.\n\n"
            "Owner: review dependency and license changes, CI, full Gentoo build and runtime playback acceptance before treating this version as runtime-validated.")
    subprocess.run(["gh", "pr", "create", "--repo", REPOSITORY, "--head", branch, "--base", "main",
                    "--title", title, "--body", body, "--draft"], check=True, capture_output=True, text=True, timeout=60)
    exact, conflicts = pull_requests(branch, title)
    require(not conflicts and len(exact) == 1 and matches_pr(exact[0], commit, base), "Draft PR could not be confirmed; inspect remote state.")
    return exact[0]["html_url"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    parser.add_argument("--download", type=Path, required=True)
    args = parser.parse_args()
    env = dict(os.environ)
    try:
        auth = authenticated_git_environment(env["GH_TOKEN"])
        publication_preflight(args.repository_root, env, auth)
        evidence, candidate_patch, bundle = read_artifact(args.download, env["RELEASE_TAG"])
        tag, tree = stage_candidate(args.repository_root, evidence, candidate_patch, bundle, env)
        try:
            url = publish_candidate(args.repository_root, tag, tree, evidence, bundle, auth)
        except (OverlayPolicyError, distribution.packaging.AutomationError, crates.GitHubError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            # After an inconclusive write, observe rather than guess or delete anything.
            branch = f"automation/spotatui-{tag}"
            try:
                print(f"Remote branch: {remote_ref(args.repository_root, 'refs/heads/' + branch, auth) or 'absent'}")
                exact, conflicts = pull_requests(branch, f"[release-bump] Spotatui {tag}")
                print(f"PRs: {[pull['html_url'] for pull in exact + conflicts] or 'none'}")
            except (OverlayPolicyError, distribution.packaging.AutomationError, crates.GitHubError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                print("Remote state unknown; inspect branch and PRs before retrying.")
            raise
        print(f"Draft PR confirmed: {url}")
        with Path(env["GITHUB_STEP_SUMMARY"]).open("a") as summary:
            print(f"Draft PR confirmed: {url}", file=summary)
        return 0
    except (OverlayPolicyError, distribution.packaging.AutomationError, crates.GitHubError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Publish failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
