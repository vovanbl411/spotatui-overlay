#!/usr/bin/env python3
"""Prepare a Spotatui release in an isolated checkout; never publish from this phase."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import crates_distribution as distribution
import crates_github as crates
import inspect_spotatui_archive as inspector
import overlay_policy
import prepare_spotatui_release as packaging
from release_handoff import accepted, candidate_tree, git, require, verify_checkout

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "LargeModGames/spotatui"
REPOSITORY = "vovanbl411/spotatui-overlay"


def gh_api(endpoint: str) -> dict:
    response = subprocess.run(["gh", "api", endpoint], capture_output=True, check=True, text=True, timeout=60)
    result = json.loads(response.stdout)
    require(isinstance(result, dict), "Invalid GitHub response")
    return result


def resolve_tag(tag: str) -> str:
    require(re.fullmatch(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", tag) is not None, "Invalid stable tag")
    release = gh_api(f"repos/{UPSTREAM}/releases/tags/{tag}")
    require(release.get("tag_name") == tag and release.get("draft") is False
            and release.get("prerelease") is False, "Not a stable release")
    ref = gh_api(f"repos/{UPSTREAM}/git/ref/tags/{tag}")
    require(ref.get("ref") == f"refs/tags/{tag}", "Unexpected tag ref")
    obj = ref["object"]
    sha = obj["sha"]
    require(re.fullmatch(r"[a-f0-9]{40}", sha) is not None, "Invalid tag SHA")
    if obj["type"] == "tag":
        annotated = gh_api(f"repos/{UPSTREAM}/git/tags/{sha}")
        require(annotated.get("sha") == sha and annotated.get("tag") == tag, "Unexpected annotated tag")
        obj = annotated["object"]
    require(obj["type"] == "commit" and re.fullmatch(r"[a-f0-9]{40}", obj["sha"]) is not None,
            "Release tag does not resolve to a commit")
    return obj["sha"]


def prepare(tag: str, expected_commit: str, dry_run: bool) -> None:
    base = os.environ["GITHUB_SHA"]
    verify_checkout(ROOT, base)
    overlay_policy.validate_overlay(ROOT)
    removed, fallback = accepted(ROOT)
    commit = resolve_tag(tag)
    require(not expected_commit or commit == expected_commit, "Upstream tag moved after discovery")
    version = tag[1:]
    require(packaging.Version.parse(version) > packaging.Version.parse(fallback.split("-r")[0]), "Not a newer release")
    print(f"Remove {removed}; retain {fallback}; add {version} ({commit})")
    if dry_run:
        return
    temp = Path(os.environ["RUNNER_TEMP"])
    workspace = temp / "spotatui-overlay"
    subprocess.run(["git", "clone", "--no-local", "--no-checkout", str(ROOT), str(workspace)], check=True)
    git(workspace, "remote", "remove", "origin")
    git(workspace, "checkout", "--detach", base)
    verify_checkout(workspace, base)
    package = workspace / packaging.PACKAGE_DIR
    baseline = package / f"spotatui-{fallback}.ebuild"
    candidate = package / f"spotatui-{version}.ebuild"
    baseline_text = baseline.read_text()
    candidate.write_text(packaging.archive_ebuild(baseline_text))
    (package / f"spotatui-{removed}.ebuild").unlink()
    work = temp / "spotatui-independent"
    work.mkdir()
    dist = work / "dist"
    dist.mkdir()
    cache = work / "cache"
    cache.mkdir()
    (work / "logs").mkdir()
    archive_name, metadata_name = distribution.names(version)
    archive, metadata = dist / archive_name, work / metadata_name
    source_archive = dist / f"spotatui-{version}.tar.gz"
    old_version = packaging.Version.parse(fallback.split("-r")[0])
    old_tag = f"v{old_version}"
    accepted_dist = packaging.manifest_distfiles((ROOT / packaging.PACKAGE_DIR / "Manifest").read_text())
    old_source, _ = packaging.download_source(old_version, resolve_tag(old_tag),
        work / packaging.source_distfile(old_version), work / "current",
        accepted=accepted_dist[packaging.source_distfile(old_version)])
    source, source_evidence = packaging.download_source(packaging.Version.parse(version), commit, source_archive, work / "candidate")
    packaging.check_source_contract(old_source, source, old_version, packaging.Version.parse(version),
                                    packaging.configured_cargo_features(baseline_text))
    if packaging.SOURCE_DECLARATION in baseline_text:
        require(packaging.crates_from_ebuild(baseline_text) == packaging.lock_crates(old_source),
                "Accepted CRATES differ from verified Cargo.lock")
    packaging.lock_crates(source)
    print(f"Source SHA256: {distribution.sha256(source_archive)}; upstream commit: {commit}", flush=True)
    lock = source / "Cargo.lock"
    lock_hash = distribution.sha256(lock)
    cargo_hash = distribution.sha256(source / "Cargo.toml")
    client = crates.Client(os.environ["GH_TOKEN"])
    mode, _ = crates.lookup(client, version)
    if mode == "reuse":
        crates.prepare_reuse(client, version, commit, source_archive, source, archive, metadata)
    # Pinned native generator, pkgdev and pkgcheck; container is used only for Portage resolution.
    subprocess.run(["bash", str(workspace / "scripts/ci/independent-crates.sh"),
                    version, str(candidate), str(workspace), str(source), str(archive), str(cache), mode,
                    fallback], env={key: value for key, value in os.environ.items() if key not in {"GH_TOKEN", "GITHUB_TOKEN"}}, check=True)
    generated = work / "generated.ebuild"
    packaging.check_crate_licenses(baseline_text, generated.read_text())
    require(distribution.sha256(lock) == lock_hash and distribution.sha256(source / "Cargo.toml") == cargo_hash,
            "Generator modified verified Cargo inputs")
    require(packaging.distfile_integrity(source_archive) == source_evidence, "Source archive changed")
    inspector.inspect(archive, lock)
    if mode == "generation":
        data = distribution.create_metadata(version, commit, source, source_archive, lock, archive, candidate, cache)
        metadata.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    else:
        data = distribution.read_metadata(metadata, version)
        distribution.validate_identity(data, commit, source_archive, lock)
    distribution.validate_archive(data, archive)
    require(data["licenses"] == distribution.license_expressions(candidate.read_text()), "Crates license metadata differs")
    distribution.verify_rotation_manifest(ROOT / packaging.PACKAGE_DIR / "Manifest", package / "Manifest", baseline, candidate)
    inspector.verify_manifest(archive, package / "Manifest")
    inspector.verify_manifest(source_archive, package / "Manifest")
    require(candidate.read_text() == packaging.archive_ebuild(baseline_text), "Packaging changed during Prepare")
    git(workspace, "add", "-A", "--", str(packaging.PACKAGE_DIR))
    overlay_policy.validate_overlay(workspace)
    tree = candidate_tree(workspace, version, removed)
    require(accepted(workspace) == (fallback, version), "Unexpected candidate retention")
    require(not git(workspace, "diff") and not git(workspace, "ls-files", "--others", "--exclude-standard"),
            "Unexpected files after candidate preparation")
    handoff = temp / "release-handoff"
    handoff.mkdir()
    evidence = {"base": base, "tree": tree, "run": os.environ["GITHUB_RUN_ID"],
                "attempt": os.environ["GITHUB_RUN_ATTEMPT"], "tag": tag, "commit": commit,
                "archive_mode": mode, "metadata_sha256": distribution.sha256(metadata)}
    (handoff / "release.json").write_text(json.dumps(evidence, sort_keys=True) + "\n")
    (handoff / "candidate.patch").write_bytes(git(workspace, "diff", "--cached", "--binary", "--full-index", "--no-renames", "--no-ext-diff"))
    archive.rename(handoff / archive_name)
    metadata.rename(handoff / metadata_name)
    verify_checkout(ROOT, base)
    require(resolve_tag(tag) == commit, "Upstream tag moved during Prepare")
    print("Prepared release:", json.dumps(evidence))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-tag", required=True)
    parser.add_argument("--commit", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        prepare(args.release_tag, args.commit, args.dry_run)
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Prepare failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
