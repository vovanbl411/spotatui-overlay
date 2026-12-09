#!/usr/bin/env python3
"""Discover and prepare stable spotatui releases for manual Gentoo review."""

from __future__ import annotations

import gzip
import json
import os
import sys
import hashlib
import re
import stat
import subprocess
import tarfile
import tempfile
import tomllib
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


UPSTREAM = "LargeModGames/spotatui"
API = "https://api.github.com"
PACKAGE_DIR = Path("media-sound/spotatui")
TAG_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
EBUILD_RE = re.compile(r"^spotatui-(\d+)\.(\d+)\.(\d+)(?:-r(\d+))?\.ebuild$")
CRATES_RE = re.compile(r'(?ms)^CRATES="\s*(.*?)\s*"')
CRATE_LICENSE_RE = re.compile(r'(?ms)^# Dependent crate licenses\s*\nLICENSE\+="(.*?)"')
NATIVE_CRATE_RE = re.compile(
    r"(?:^|[-_])(alsa|dbus|libdbus|libpulse|libudev|openssl|pipewire|pkg-config|sdl2)(?:[-_]|$)"
)
NATIVE_CRATES = frozenset(
    {
        "alsa",
        "alsa-sys",
        "dbus",
        "libdbus-sys",
        "libpulse-binding",
        "libpulse-simple-binding",
        "libpulse-simple-sys",
        "libpulse-sys",
        "libudev",
        "libudev-sys",
        "openssl",
        "openssl-sys",
        "pipewire",
        "pipewire-sys",
        "pkg-config",
        "sdl2",
        "sdl2-sys",
    }
)
FULL_SHA = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
PYCARGOEBUILD_VERSION = "0.17.2"
SOURCE_DECLARATION = (
    f'SRC_URI="https://github.com/{UPSTREAM}/archive/refs/tags/v${{PV}}.tar.gz'
    ' -> ${PN}-${PV}.tar.gz\n\t${CARGO_CRATE_URIS}"'
)
PREPARATION_CHECKS = (
    "Source verification",
    "Cargo contract",
    "CRATES generation and integrity",
    "Manifest generation",
    "Manifest verification",
    "pkgcheck",
)


class AutomationError(RuntimeError):
    """Raised when a release requires a manual packaging decision."""


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, value: str) -> Version:
        match = TAG_RE.fullmatch(value.removeprefix("v"))
        if not match:
            raise AutomationError(f"Not a stable X.Y.Z version: {value}.")
        return cls(*(int(part) for part in match.groups()))

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True)
class PackagedVersion:
    version: Version
    revision: int
    path: Path


def stable_release(payload: object) -> dict[str, str] | None:
    """Return a validated stable release, ignoring GitHub drafts and prereleases."""
    if not isinstance(payload, dict):
        raise AutomationError("GitHub returned an invalid release object.")
    if payload.get("draft") is True or payload.get("prerelease") is True:
        return None
    if payload.get("draft") is not False or payload.get("prerelease") is not False:
        raise AutomationError("GitHub release lacks explicit stable-release flags.")
    tag = payload.get("tag_name")
    url = payload.get("html_url")
    if not isinstance(tag, str) or not isinstance(url, str):
        raise AutomationError("GitHub release is missing its tag or URL.")
    version = Version.parse(tag)
    expected = f"https://github.com/{UPSTREAM}/releases/tag/{tag}"
    if tag != f"v{version}" or url != expected:
        raise AutomationError("GitHub release URL does not match the upstream tag.")
    return {"tag": f"v{version}", "version": str(version), "url": url}


def packaged_versions(root: Path) -> list[PackagedVersion]:
    # Версия всегда выводится из имен ebuild-файлов; отдельного state-файла нет.
    versions: list[PackagedVersion] = []
    directory = root / PACKAGE_DIR
    for path in directory.glob("spotatui-*.ebuild"):
        match = EBUILD_RE.fullmatch(path.name)
        if match:
            versions.append(
                PackagedVersion(
                    Version(*(int(part) for part in match.groups()[:3])),
                    int(match.group(4) or 0),
                    path,
                )
            )
    if not versions:
        raise AutomationError(f"No versioned spotatui ebuild found in {directory}.")
    return sorted(versions, key=lambda item: (item.version, item.revision))


def crates_from_ebuild(content: str) -> set[str]:
    match = CRATES_RE.search(content)
    if match is None:
        raise AutomationError("Ebuild does not contain a parseable CRATES variable.")
    crates = {line.strip() for line in match.group(1).splitlines() if line.strip()}
    if not crates or any(not re.fullmatch(r"[A-Za-z0-9_-]+@[A-Za-z0-9.+_-]+", crate) for crate in crates):
        raise AutomationError("Ebuild CRATES contains an invalid or empty entry.")
    return crates


def read_cargo(source_dir: Path) -> tuple[dict, dict, list[dict]]:
    try:
        manifest = tomllib.loads((source_dir / "Cargo.toml").read_text(encoding="utf-8"))
        lock = tomllib.loads((source_dir / "Cargo.lock").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise AutomationError(f"Unable to read Cargo.toml/Cargo.lock: {error}.") from error
    package = manifest.get("package", {})
    if not package and isinstance(manifest.get("workspace"), dict):
        package = manifest.get("workspace", {}).get("package", {})
    if not isinstance(package, dict):
        raise AutomationError("Upstream Cargo.toml has no package metadata.")
    return package, manifest, lock.get("package", [])


def feature_map(manifest: dict) -> dict[str, object]:
    features = manifest.get("features", {})
    return features if isinstance(features, dict) else {}

def reachable_cargo_features(manifest: dict, roots: set[str]) -> set[str]:
    features = feature_map(manifest)
    reachable = set()
    pending = list(roots)

    while pending:
        name = pending.pop()

        if name in reachable or name not in features:
            continue

        dependencies = features[name]
        if not isinstance(dependencies, list) or not all(
            isinstance(item, str) for item in dependencies
        ):
            raise AutomationError(f"Invalid Cargo feature definition: {name}.")

        reachable.add(name)

        for dependency in dependencies:
            if dependency in features and dependency not in reachable:
                pending.append(dependency)

    return reachable

def native_dependency_map(manifest: dict) -> dict[tuple[str, str, str], str]:
    result: dict[tuple[str, str, str], str] = {}

    def visit(target: str, tables: dict) -> None:
        for kind in ("dependencies", "build-dependencies"):
            dependencies = tables.get(kind)
            if not isinstance(dependencies, dict):
                continue
            for name, specification in dependencies.items():
                package = specification.get("package", name) if isinstance(specification, dict) else name
                if any(
                    item in NATIVE_CRATES or NATIVE_CRATE_RE.search(item)
                    for item in (name, package) if isinstance(item, str)
                ):
                    result[target, kind, name] = json.dumps(specification, sort_keys=True)

    visit("", manifest)
    targets = manifest.get("target")
    if isinstance(targets, dict):
        for target, tables in targets.items():
            if isinstance(tables, dict):
                visit(target, tables)
    return result


def configured_cargo_features(ebuild: str) -> set[str]:
    block = re.search(r"myfeatures=\(([^)]*)\)", ebuild, re.DOTALL)
    if block is None:
        raise AutomationError("Cannot identify the ebuild's Cargo feature mapping.")
    features = set(re.findall(r"[A-Za-z0-9_-]+", block.group(1)))
    features.update(re.findall(r"myfeatures\+=\(\s*([A-Za-z0-9_-]+)\s*\)", ebuild))
    return features


def check_source_contract(
    current_source: Path,
    candidate_source: Path,
    current_version: Version,
    expected: Version,
    mapped_features: set[str],
) -> None:
    old_package, old_manifest, _ = read_cargo(current_source)
    new_package, new_manifest, lock_packages = read_cargo(candidate_source)
    new_version = new_package.get("version")
    old_features = feature_map(old_manifest)
    new_features = feature_map(new_manifest)
    if old_package.get("version") != str(current_version):
        raise AutomationError(
            f"Current ebuild version {current_version} does not match packaged upstream Cargo.toml "
            f"version {old_package.get('version')!r}."
        )
    if new_version != str(expected):
        raise AutomationError(
            f"Release tag v{expected} does not match Cargo package.version {new_version!r}."
        )
    check_upstream_license(old_package, new_package, current_source, candidate_source)
    for package, label in ((old_package, "packaged"), (new_package, "candidate")):
        rust_version = package.get("rust-version")
        if rust_version is not None and not isinstance(rust_version, str):
            raise AutomationError(f"The {label} Rust minimum version is invalid.")
    if old_package.get("rust-version") != new_package.get("rust-version"):
        raise AutomationError("Upstream rust-version changed; review the ebuild Rust requirement.")
    missing = sorted(mapped_features - new_features.keys())
    if missing:
        raise AutomationError(
            f"Ebuild enables Cargo features missing upstream: {', '.join(missing)}."
        )
    
    reachable = (
        reachable_cargo_features(old_manifest, mapped_features)
        | reachable_cargo_features(new_manifest, mapped_features)
    )
    
    changed = sorted(
        name for name in reachable
        if old_features.get(name) != new_features.get(name)
    )
    
    if changed:
        raise AutomationError(
            "Upstream Cargo features changed; review the USE mapping manually: "
            + ", ".join(changed) + "."
        )
    old_native, new_native = native_dependency_map(old_manifest), native_dependency_map(new_manifest)
    if old_native != new_native:
        changed_native = [
            f"{target or 'all targets'} / {kind} / {name}"
            for target, kind, name in sorted(old_native.keys() | new_native.keys())
            if old_native.get((target, kind, name)) != new_native.get((target, kind, name))
        ]
        raise AutomationError(
            "Native/system Cargo dependencies changed; review Gentoo dependencies manually: "
            + ", ".join(changed_native) + "."
        )
    git_dependencies = sorted(
        f"{item.get('name')}@{item.get('version')}"
        for item in lock_packages
        if isinstance(item, dict) and str(item.get("source", "")).startswith("git+")
    )
    if git_dependencies:
        raise AutomationError(
            "Cargo.lock contains Git dependencies; determine a Gentoo packaging method: "
            + ", ".join(git_dependencies)
            + "."
        )


def check_upstream_license(
    old_package: dict,
    new_package: dict,
    current_source: Path,
    candidate_source: Path,
) -> None:
    """Stop when the application's declared license or license file changes."""
    old_license = old_package.get("license")
    new_license = new_package.get("license")
    if old_license != new_license:
        raise AutomationError("Upstream package.license changed; review the ebuild LICENSE manually.")

    old_file = old_package.get("license-file")
    new_file = new_package.get("license-file")
    if old_file != new_file:
        raise AutomationError("Upstream package.license-file changed; review the ebuild LICENSE manually.")
    if old_file is None:
        return
    if not isinstance(old_file, str) or not old_file:
        raise AutomationError("Upstream package.license-file is invalid; review the ebuild LICENSE manually.")

    relative = Path(old_file)
    if relative.is_absolute() or ".." in relative.parts:
        raise AutomationError(
            "Upstream package.license-file is unsafe to compare; review the ebuild LICENSE manually."
        )
    try:
        old_path = (current_source / relative).resolve()
        new_path = (candidate_source / relative).resolve()
        old_path.relative_to(current_source.resolve())
        new_path.relative_to(candidate_source.resolve())
        old_content = old_path.read_bytes()
        new_content = new_path.read_bytes()
    except (OSError, RuntimeError, ValueError) as error:
        raise AutomationError(
            "Unable to compare upstream package.license-file; review the ebuild LICENSE manually."
        ) from error
    if old_content != new_content:
        raise AutomationError(
            "Upstream package.license-file contents changed; review the ebuild LICENSE manually."
        )


def lock_crates(source_dir: Path) -> set[str]:
    _, _, packages = read_cargo(source_dir)
    crates: set[str] = set()
    for item in packages:
        if not isinstance(item, dict) or "source" not in item:
            continue
        source = str(item["source"])
        if source.startswith("git+"):
            raise AutomationError(f"Cargo.lock contains an unsupported Git dependency: {item.get('name')}.")
        if source != REGISTRY:
            raise AutomationError(f"Cargo.lock contains an unsupported crate source for {item.get('name')}.")
        name, version = item.get("name"), item.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            raise AutomationError("Cargo.lock contains an invalid registry crate name or version.")
        crate = f"{name}@{version}"
        if not re.fullmatch(r"[A-Za-z0-9_-]+@[A-Za-z0-9.+_-]+", crate) or crate in crates:
            raise AutomationError(f"Cargo.lock contains an invalid or duplicate registry crate: {crate}.")
        crates.add(crate)
    return crates


def replace_crates(ebuild: str, crates: set[str]) -> str:
    if not crates:
        raise AutomationError("Cargo.lock does not contain any registry crates.")
    match = CRATES_RE.search(ebuild)
    if match is None:
        raise AutomationError("Cannot update CRATES in the current ebuild.")
    block = 'CRATES="\n' + "".join(f"\t{crate}\n" for crate in sorted(crates)) + '"'
    return ebuild[: match.start()] + block + ebuild[match.end() :]


def check_crate_licenses(ebuild: str, generated: str) -> None:
    declared = re.search(r'(?m)^LICENSE="([^"]*)"', ebuild)
    crate_licenses = CRATE_LICENSE_RE.search(generated)
    if declared is None or crate_licenses is None:
        raise AutomationError("Unable to compare generated Cargo license requirements with ebuild LICENSE.")
    declared_terms = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9+_.-]*", declared.group(1)))
    generated_terms = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9+_.-]*", crate_licenses.group(1)))
    generated_terms.difference_update({"AND", "OR", "WITH"})
    missing = sorted(generated_terms - declared_terms)
    if missing:
        raise AutomationError(
            "Cargo crate licenses are not covered by the current LICENSE; review manually: "
            + ", ".join(missing)
            + "."
        )


def source_url(tag: str) -> str:
    return f"https://github.com/{UPSTREAM}/archive/refs/tags/{tag}.tar.gz"


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def distfile_integrity(path: Path) -> dict[str, int | str]:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise AutomationError(f"Distfile is not a regular file: {path.name}.")
    hashes = {"BLAKE2B": hashlib.blake2b(), "SHA512": hashlib.sha512()}
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(block)
            for digest in hashes.values():
                digest.update(block)
    return {"size": size, **{key: digest.hexdigest() for key, digest in hashes.items()}}


def valid_distfile_evidence(entry: object) -> bool:
    return (
        isinstance(entry, dict)
        and entry.keys() == {"size", "BLAKE2B", "SHA512"}
        and type(entry["size"]) is int
        and entry["size"] > 0
        and all(isinstance(entry[key], str) and re.fullmatch(r"[0-9a-f]{128}", entry[key])
                for key in ("BLAKE2B", "SHA512"))
    )


def manifest_distfiles(text: str) -> dict[str, dict[str, int | str]]:
    entries = {}
    for line in text.splitlines():
        fields = line.split()
        if (len(fields) != 7 or fields[0] != "DIST"
                or re.fullmatch(r"[A-Za-z0-9_.+-]+", fields[1]) is None
                or fields[1] in entries or re.fullmatch(r"[0-9]{1,20}", fields[2]) is None):
            raise AutomationError("Invalid or duplicate DIST entry in thin Manifest.")
        entry = {
            "size": int(fields[2]),
            fields[3]: fields[4].lower(),
            fields[5]: fields[6].lower(),
        }
        if not valid_distfile_evidence(entry):
            raise AutomationError(f"Invalid Gentoo Manifest digests for {fields[1]}.")
        entries[fields[1]] = entry
    return entries


def source_distfile(version: str | Version) -> str:
    return f"spotatui-{version}.tar.gz"


def extract_source(archive: Path, destination: Path, version: Version, commit: str) -> Path:
    prefix = f"spotatui-{version}"
    try:
        with tempfile.TemporaryFile(dir=destination.parent) as raw, gzip.open(archive, "rb") as compressed:
            for block in iter(lambda: compressed.read(1024 * 1024), b""):
                if raw.tell() + len(block) > 256 * 1024 * 1024:
                    raise AutomationError(f"Source tar for v{version} is too large.")
                raw.write(block)
            raw.seek(0)
            with tarfile.open(fileobj=raw, mode="r:") as bundle:
                if bundle.pax_headers.get("comment") != commit:
                    raise AutomationError(f"Source archive commit does not match v{version} ({commit}).")
                paths = set()
                for member in bundle:
                    parts = member.name.split("/")
                    if (parts[0] != prefix or set(parts) & {"", ".", ".."}
                            or member.name in paths
                            or member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE)
                            or "\\" in member.name or (len(parts) == 1 and not member.isdir())):
                        raise AutomationError(f"Unexpected path or type in source archive v{version}: {member.name!r}.")
                    paths.add(member.name)
                raw.seek(bundle.offset)
                if raw.read(1024) != bytes(1024) or any(
                    any(block) for block in iter(lambda: raw.read(65536), b"")
                ):
                    raise AutomationError(f"Source tar for v{version} has an invalid terminator or trailing data.")
                if bundle.pax_headers.get("comment") != commit:
                    raise AutomationError(f"Source archive commit changed within v{version}.")
                for name in ("Cargo.toml", "Cargo.lock"):
                    if not bundle.getmember(f"{prefix}/{name}").isfile():
                        raise AutomationError(f"Source archive v{version} does not contain a regular {name}.")
                bundle.extractall(destination, filter="data")
    except (EOFError, KeyError, OSError, tarfile.TarError, zlib.error) as error:
        raise AutomationError(f"Source archive v{version} failed gzip/tar verification: {error}.") from error
    return destination / prefix


def download_source(
    version: Version, commit: str, archive: Path, destination: Path, *, accepted: dict | None = None,
) -> tuple[Path, dict[str, int | str]]:
    tag = f"v{version}"
    url = source_url(tag)
    effective = run_checked(
        f"Download upstream {tag}",
        ["curl", "--disable", "--fail", "--silent", "--show-error", "--location", "--max-redirs", "3",
         "--proto", "=https", "--proto-redir", "=https", "--max-time", "180", "--max-filesize", "67108864",
         "--output", str(archive), "--write-out", "%{url_effective}", url],
        capture_output=True,
    ).stdout
    if effective not in {
        url, f"https://codeload.github.com/{UPSTREAM}/tar.gz/refs/tags/{tag}",
        f"https://codeload.github.com/{UPSTREAM}/tar.gz/{tag}",
    }:
        raise AutomationError(f"Noncanonical GitHub archive URL for {tag}.")
    evidence = distfile_integrity(archive)
    if accepted is not None and evidence != accepted:
        raise AutomationError(f"Packaged source {tag} does not match the accepted Manifest.")
    return extract_source(archive, destination, version, commit), evidence


def run_checked(operation: str, command: list[str], **kwargs) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, check=True, text=True, **kwargs)
    except FileNotFoundError as error:
        raise AutomationError(f"{operation}: {command[0]} is unavailable.") from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "").strip()
        context = f": {detail[-2000:]}" if detail else "."
        raise AutomationError(f"{operation} failed (exit {error.returncode}){context}") from error


def summarize(summary: Path | None, message: str) -> None:
    print(message, flush=True)
    if summary is not None:
        with summary.open("a", encoding="utf-8") as stream:
            stream.write(f"- {message}\n")


@contextmanager
def preparation_check(summary: Path | None, name: str):
    print(f"{name}: starting", flush=True)
    try:
        yield
    except (AutomationError, OSError) as error:
        summarize(summary, f"{name}: failed ({error})")
        raise
    summarize(summary, f"{name}: passed")


def candidate_plan(root: Path, release: dict[str, str]) -> dict[str, object]:
    version = Version.parse(release["version"])
    if release.get("tag") != f"v{version}" or release.get("url") != f"https://github.com/{UPSTREAM}/releases/tag/v{version}":
        raise AutomationError("Release tag, version and upstream URL do not agree.")
    existing = packaged_versions(root)
    if len(existing) > 2:
        raise AutomationError("Found more than two packaged ebuilds; resolve the existing rotation manually.")
    latest = existing[-1]
    if version <= latest.version:
        return {"outcome": "up-to-date", "version": str(version), "current": str(latest.version)}
    # При первом переходе с единственного 0.47.0-r1 он остаётся точным fallback.
    if len(existing) > 1:
        removed = existing[-2]
    else:
        removed = None
    return {
        "outcome": "release-available",
        "version": str(version),
        "fallback": latest.path.name,
        "removed": removed.path.name if removed else None,
        "candidate": f"spotatui-{version}.ebuild",
    }


def crate_distfiles(crates: set[str]) -> set[str]:
    names = {f"{crate.replace('@', '-')}.crate" for crate in crates}
    if len(crates) != len(names):
        raise AutomationError("Cargo crate entries collide on a distfile name.")
    return names


OVERLAY_URI = "https://github.com/vovanbl411/spotatui-overlay/releases/download/crates-v${PV}/${PN}-${PV}-overlay-crates.tar.xz"
ARCHIVE_DECLARATION = SOURCE_DECLARATION.replace("\n\t", "\n\t" + OVERLAY_URI + "\n\t")


def archive_ebuild(content: str) -> str:
    """Change only the registry distfile representation, never the build contract."""
    declarations = re.findall(r'^SRC_URI="[^"]*"', content, re.MULTILINE)
    if declarations == [SOURCE_DECLARATION]:
        crates_from_ebuild(content)
        content = CRATES_RE.sub('CRATES=""', content, count=1)
        return content.replace(SOURCE_DECLARATION, ARCHIVE_DECLARATION)
    if declarations == [ARCHIVE_DECLARATION] and CRATES_RE.search(content) and not CRATES_RE.search(content).group(1).strip():
        return content
    raise AutomationError("Unsupported registry distfile declaration.")


def version_distfiles(version: PackagedVersion) -> set[str]:
    content = version.path.read_text(encoding="utf-8")
    names = {source_distfile(version.version)}
    declarations = re.findall(r'^SRC_URI="[^"]*"', content, re.MULTILINE)
    if declarations == [SOURCE_DECLARATION]:
        return names | crate_distfiles(crates_from_ebuild(content))
    if declarations == [ARCHIVE_DECLARATION] and archive_ebuild(content) == content:
        return names | {f"spotatui-{version.version}-overlay-crates.tar.xz"}
    raise AutomationError(f"{version.path.name}: unexpected source URL or distfile declaration.")


def check_manifest(root: Path) -> int:
    expected = set().union(*(version_distfiles(v) for v in packaged_versions(root)))
    actual = manifest_distfiles((root / PACKAGE_DIR / "Manifest").read_text())
    if actual.keys() != expected:
        raise AutomationError(f"Manifest distfiles differ: {sorted(actual.keys() ^ expected)[:8]}")
    return len(expected)


def check_candidate_manifest(
    entries: dict, accepted: dict, retained: set[str], candidate: set[str], archive: str, archive_evidence: dict,
) -> None:
    expected_names = retained | candidate
    if entries.keys() != expected_names:
        raise AutomationError(f"Candidate Manifest has unexpected or missing distfiles: {sorted(entries.keys() ^ expected_names)[:8]}.")
    for name in sorted(retained):
        if name not in accepted or entries[name] != accepted[name]:
            raise AutomationError(f"Candidate Manifest changed the accepted fallback digest for {name}.")
    if entries.get(archive) != archive_evidence:
        raise AutomationError(f"Candidate Manifest does not match the verified source archive {archive}.")


def verify_candidate_distfiles(distdir: Path, entries: dict, verified: dict) -> None:
    for name, evidence in verified.items():
        if entries.get(name) != evidence or distfile_integrity(distdir / name) != evidence:
            raise AutomationError(f"Candidate distfile changed during Manifest generation: {name}.")


