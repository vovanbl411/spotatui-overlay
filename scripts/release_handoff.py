"""Shared Git and handoff checks for the two-version Spotatui release rotation."""
from __future__ import annotations

import json
import re
import stat
import subprocess
from pathlib import Path

import prepare_spotatui_release as packaging
from overlay_policy import OverlayPolicyError

MANIFEST = Path("media-sound/spotatui/Manifest")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")

def require(condition: bool, message: str) -> None:
    if not condition:
        raise OverlayPolicyError(message)


def git(root: Path, *args: str, env: dict | None = None, input: bytes | None = None) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *args], env=env, input=input, capture_output=True)
    if result.returncode:
        message = f"Git {args[0]} failed (exit {result.returncode})"
        if env is None and args[0] not in {"fetch", "push", "ls-remote", "clone", "pull", "remote", "config"}:
            output = (result.stdout + b"\n" + result.stderr).decode("utf-8", errors="replace").strip()
            if output:
                message += f": {output}"
        else:
            message += ": authenticated or remote operation; output suppressed"
        raise OverlayPolicyError(message)
    return result.stdout


def verify_checkout(root: Path, sha: str) -> None:
    require(bool(SHA.fullmatch(sha)), "Invalid base SHA.")
    require(git(root, "rev-parse", "HEAD").decode().strip() == sha, "Checkout differs from base.")
    require(not git(root, "status", "--porcelain", "--untracked-files=all"), "Checkout is not clean.")


def accepted(root: Path) -> tuple[str, str]:
    ebuilds = packaging.packaged_versions(root)
    require(len(ebuilds) == 2 and len(list((root / packaging.PACKAGE_DIR).glob("*.ebuild"))) == 2,
            "Expected exactly two stable ebuilds")
    require(ebuilds[0].version < ebuilds[1].version, "Expected distinct stable versions")
    return tuple(item.path.stem.removeprefix("spotatui-") for item in ebuilds)


def candidate_tree(root: Path, version: str, removed: str) -> str:
    expected = {(b"M", b"media-sound/spotatui/Manifest"),
                (b"A", f"media-sound/spotatui/spotatui-{version}.ebuild".encode()),
                (b"D", f"media-sound/spotatui/spotatui-{removed}.ebuild".encode())}
    entries = git(root, "diff", "--cached", "--no-renames", "--name-status", "-z").split(b"\0")
    require(entries[-1] == b"" and len(entries) == 2 * len(expected) + 1
            and set(zip(entries[::2], entries[1::2])) == expected, "Unexpected staged release changes")
    git(root, "diff", "--cached", "--check")
    for action, path in expected:
        mode = git(root, "ls-tree", "HEAD", "--", path.decode()) if action == b"D" else git(root, "ls-files", "--stage", "--", path.decode())
        require(mode.startswith(b"100644 "), f"Unexpected mode: {path!r}")
    return git(root, "write-tree").decode().strip()


def read_artifact(download: Path, tag: str) -> tuple[dict, bytes, Path]:
    require(stat.S_ISDIR(download.lstat().st_mode), "Artifact is not a regular directory")
    version = tag.removeprefix("v")
    require(re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", version) is not None
            and tag == f"v{version}", "Invalid release tag")
    stem = f"spotatui-{version}-overlay-crates"
    expected = {"release.json", "candidate.patch", stem + ".tar.xz", stem + ".json"}
    require({path.name for path in download.iterdir()} == expected, "Unexpected artifact paths")
    for path in download.iterdir():
        require(stat.S_ISREG(path.lstat().st_mode) and path.stat().st_size > 0, "Invalid artifact file")
        if path.suffix != ".xz":
            require(path.stat().st_size <= 1024 * 1024, "Handoff data too large")
    return (json.loads((download / "release.json").read_bytes()),
            (download / "candidate.patch").read_bytes(), download)
