"""Report whether GitHub has a newer stable Spotatui release than this overlay."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import subprocess
from prepare_release import resolve_tag
from release_handoff import accepted


UPSTREAM_REPOSITORY = "LargeModGames/spotatui"
PACKAGE_DIRECTORY = Path("media-sound/spotatui")
EBUILD_PATTERN = re.compile(r"^spotatui-(\d+)\.(\d+)\.(\d+)(?:-r\d+)?\.ebuild$")
TAG_PATTERN = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
Version = tuple[int, int, int]


class WatcherError(RuntimeError):
    """Raised when release discovery cannot produce a trustworthy result."""


@dataclass(frozen=True, order=True)
class StableEbuild:
    """A packaged stable Spotatui ebuild and its parsed version."""

    version: Version
    path: Path


@dataclass(frozen=True)
class Release:
    """One stable upstream GitHub release."""

    tag: str
    version: Version
    url: str


@dataclass(frozen=True)
class WatchResult:
    """The comparison between packaged and latest upstream stable versions."""

    outcome: str
    packaged_version: Version
    upstream_release: Release


def version_text(version: Version) -> str:
    """Return a parsed version in dotted form."""
    return ".".join(map(str, version))


def latest_packaged_ebuild(repository_root: Path) -> StableEbuild:
    """Return the numerically newest stable Spotatui ebuild."""
    ebuilds = []
    for path in (repository_root / PACKAGE_DIRECTORY).glob("spotatui-*.ebuild"):
        match = EBUILD_PATTERN.fullmatch(path.name)
        if match is not None:
            ebuilds.append(StableEbuild(tuple(map(int, match.groups())), path))
    if not ebuilds:
        raise WatcherError("No stable Spotatui ebuild is present in the overlay.")
    return max(ebuilds)


def latest_stable_release(payload: object) -> Release:
    """Select the numerically newest non-draft, non-prerelease stable release."""
    if not isinstance(payload, list):
        raise WatcherError("GitHub API returned an invalid releases response.")

    releases = []
    for release_payload in payload:
        if not isinstance(release_payload, dict):
            raise WatcherError("GitHub API returned an invalid release entry.")
        draft = release_payload.get("draft")
        prerelease = release_payload.get("prerelease")
        if not isinstance(draft, bool) or not isinstance(prerelease, bool):
            raise WatcherError("GitHub API returned an invalid release status.")
        if draft or prerelease:
            continue

        tag = release_payload.get("tag_name")
        if not isinstance(tag, str):
            raise WatcherError("GitHub API returned a release without a tag.")
        match = TAG_PATTERN.fullmatch(tag)
        if match is None:
            continue
        release_url = release_payload.get("html_url")
        if release_url != f"https://github.com/{UPSTREAM_REPOSITORY}/releases/tag/{tag}":
            raise WatcherError("GitHub API returned a stable release without a URL.")
        releases.append(Release(tag, tuple(map(int, match.groups())), release_url))

    if not releases:
        raise WatcherError("GitHub API returned no suitable stable Spotatui releases.")
    # Версия хранится как tuple чисел: сравнение выберет 1.10.0 после 1.9.0,
    # а не ошибочно отсортирует версии как строки.
    return max(releases, key=lambda release: release.version)


def gh_api(endpoint: str, *fields: str, paginate: bool = False) -> object:
    command = ["gh", "api", "--method", "GET", endpoint]
    if paginate:
        command.extend(("--paginate", "--slurp"))
    for field in fields:
        command.extend(("-f", field))
    try:
        return json.loads(subprocess.run(command, check=True, capture_output=True,
                                         text=True, timeout=60).stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise WatcherError(f"GitHub API request failed: {endpoint}") from error


def fetch_releases() -> list:
    pages = gh_api(f"repos/{UPSTREAM_REPOSITORY}/releases", "per_page=100", paginate=True)
    if not isinstance(pages, list) or not pages or not all(isinstance(page, list) for page in pages):
        raise WatcherError("Invalid release listing")
    return [release for page in pages for release in page]


def watch(repository_root: Path, releases: object) -> WatchResult:
    """Compare the latest packaged stable ebuild with upstream stable releases."""
    packaged = latest_packaged_ebuild(repository_root)
    upstream = latest_stable_release(releases)
    outcome = "new-release" if upstream.version > packaged.version else "up-to-date"
    return WatchResult(outcome, packaged.version, upstream)


def result_lines(result: WatchResult) -> tuple[str, ...]:
    """Render the short CLI result without modifying the repository."""
    return (
        f"Result: {result.outcome}",
        f"Packaged version: {version_text(result.packaged_version)}",
        f"Upstream version: {version_text(result.upstream_release.version)}",
        f"Upstream tag: {result.upstream_release.tag}",
        f"Upstream release: {result.upstream_release.url}",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--result-json", required=True, type=Path)
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    try:
        root = Path(__file__).resolve().parents[1]
        accepted(root)
        result = watch(root, fetch_releases())
        tag = result.upstream_release.tag
        commit = resolve_tag(tag)
        outcome = result.outcome
        if outcome == "new-release":
            pages = gh_api("repos/vovanbl411/spotatui-overlay/pulls", "state=open", "per_page=100", paginate=True)
            if not isinstance(pages, list) or not pages or not all(isinstance(page, list) for page in pages):
                raise WatcherError("Incomplete open PR listing")
            if any(pull["title"] == f"[release-bump] Spotatui {tag}" or
                   (pull["head"]["ref"].startswith("automation/spotatui-") and
                    (pull["head"].get("repo") or {}).get("full_name") == "vovanbl411/spotatui-overlay")
                   for page in pages for pull in page):
                outcome = "already-reported"
        evidence = {"outcome": outcome, "release_tag": tag, "commit": commit}
        args.result_json.write_text(json.dumps(evidence) + "\n")
        if args.github_output:
            with args.github_output.open("a") as out:
                print(f"has_update={str(outcome == 'new-release').lower()}\nrelease_tag={tag}\ntarget_commit_sha={commit}", file=out)
        summary = "\n".join((*result_lines(result), f"Watcher result: {outcome}. Commit: {commit}"))
        print(summary)
        if args.summary:
            with args.summary.open("a") as out:
                print(summary, file=out)
        return 0
    except (WatcherError, RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Watcher error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
