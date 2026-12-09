"""Validate the data-only distribution bundle for a Spotatui crates release."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
from pathlib import Path

import inspect_spotatui_archive as inspector
import prepare_spotatui_release as packaging

VERSION = re.compile(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)')
SHA256 = re.compile(r'[0-9a-f]{64}')
SHA1 = re.compile(r'[0-9a-f]{40}')
LICENSE = re.compile(r'[A-Za-z0-9.+_?()| -]+')


def names(version: str) -> tuple[str, str]:
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError('Invalid Spotatui version')
    base = f'spotatui-{version}-overlay-crates'
    return base + '.tar.xz', base + '.json'


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'Duplicate JSON field: {key}')
        obj[key] = value
    return obj


def sha256(path: Path) -> str:
    return inspector.digest(path, 'sha256')


def regular(path: Path) -> None:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f'Expected regular file: {path}')


def validate_metadata(data: object, version: str) -> dict:
    archive_name, _ = names(version)
    keys = {'schema_version', 'spotatui_version', 'upstream_tag', 'upstream_commit',
            'source_sha256', 'cargo_lock_sha256', 'generator', 'archive', 'licenses'}
    if not isinstance(data, dict) or set(data) != keys:
        raise ValueError('Metadata fields do not match schema')
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise ValueError('Unsupported metadata schema version')
    if data['spotatui_version'] != version or data['upstream_tag'] != f'v{version}':
        raise ValueError('Metadata release identity mismatch')
    for key, pattern in (('upstream_commit', SHA1), ('source_sha256', SHA256), ('cargo_lock_sha256', SHA256)):
        if not isinstance(data[key], str) or not pattern.fullmatch(data[key]):
            raise ValueError(f'Invalid {key}')
    if data['generator'] not in ({'name': 'pycargoebuild', 'version': '0.17.2'},):
        raise ValueError('Unsupported generator')
    archive = data['archive']
    if (not isinstance(archive, dict) or set(archive) != {'filename', 'size', 'sha256'} or
        archive['filename'] != archive_name or type(archive['size']) is not int or archive['size'] <= 0 or
        not isinstance(archive['sha256'], str) or not SHA256.fullmatch(archive['sha256'])):
        raise ValueError('Invalid archive metadata')
    licenses = data['licenses']
    if (not isinstance(licenses, list) or not licenses or
            any(not isinstance(x, str) or len(x) > 10000 or not LICENSE.fullmatch(x)
                or x != ' '.join(x.split()) for x in licenses)
            or licenses != sorted(set(licenses))):
        raise ValueError('Invalid license metadata')
    return data


def read_metadata(path: Path, version: str) -> dict:
    regular(path)
    if path.stat().st_size > 1_000_000:
        raise ValueError('Metadata is too large')
    return validate_metadata(json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_object), version)


def create_metadata(version: str, commit: str, source: Path, source_archive: Path, lock: Path,
                    archive: Path, generated: Path, cache: Path) -> dict:
    archive_name, _ = names(version)
    if archive.name != archive_name:
        raise ValueError('Archive filename mismatch')
    text = generated.read_text(encoding='utf-8')
    data = {'schema_version': 1, 'spotatui_version': version, 'upstream_tag': f'v{version}',
            'upstream_commit': commit, 'source_sha256': sha256(source_archive),
            'cargo_lock_sha256': sha256(lock), 'generator': {'name': 'pycargoebuild', 'version': '0.17.2'},
            'archive': {'filename': archive.name, 'size': archive.stat().st_size, 'sha256': sha256(archive)},
            'licenses': license_expressions(text)}
    return validate_metadata(data, version)


def license_expressions(text: str) -> list[str]:
    """Preserve each generated Gentoo license expression for manual review."""
    values = re.findall(r'^LICENSE\+?="([^"]*)"', text, re.MULTILINE)
    return sorted({' '.join(value.split()) for value in values if value.strip()})


def validate_archive(data: dict, archive: Path) -> None:
    regular(archive)
    if archive.name != data['archive']['filename'] or archive.stat().st_size != data['archive']['size'] or sha256(archive) != data['archive']['sha256']:
        raise ValueError('Archive does not match metadata')


def validate_identity(data: dict, commit: str, source_archive: Path, lock: Path) -> None:
    if (data['upstream_commit'] != commit or data['source_sha256'] != sha256(source_archive) or
            data['cargo_lock_sha256'] != sha256(lock)):
        raise ValueError('Upstream commit, source archive or Cargo.lock mismatch')


def manifest_records(path: Path) -> dict[str, str]:
    records: dict[str, str] = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0] != 'DIST' or parts[1] in records:
            raise ValueError('Malformed or duplicate Manifest entry')
        records[parts[1]] = line
    return records


def distfile_names(ebuild: Path) -> set[str]:
    match = packaging.EBUILD_RE.fullmatch(ebuild.name)
    if not match:
        raise ValueError("Invalid ebuild name")
    version = packaging.Version(*(int(x) for x in match.groups()[:3]))
    return packaging.version_distfiles(packaging.PackagedVersion(version, int(match.group(4) or 0), ebuild))


def verify_rotation_manifest(before: Path, after: Path, fallback: Path, candidate: Path) -> None:
    old, new = manifest_records(before), manifest_records(after)
    retained = distfile_names(fallback)
    if set(new) != retained | distfile_names(candidate):
        raise ValueError('Manifest does not match the two retained ebuilds')
    for name in retained | (old.keys() & new.keys()):
        if name not in old or old[name] != new.get(name):
            raise ValueError(f'Existing Manifest distfile changed: {name}')


def validate_bundle(bundle: Path, version: str, candidate: Path, manifest: Path,
                    metadata_sha256: str) -> dict:
    archive_name, metadata_name = names(version)
    if not stat.S_ISDIR(bundle.lstat().st_mode):
        raise ValueError('Distribution bundle is not a regular directory')
    if not SHA256.fullmatch(metadata_sha256):
        raise ValueError('Invalid expected metadata digest')
    data = read_metadata(bundle / metadata_name, version)
    if sha256(bundle / metadata_name) != metadata_sha256:
        raise ValueError('Metadata digest mismatch')
    validate_archive(data, bundle / archive_name)
    text = candidate.read_text(encoding='utf-8')
    if packaging.archive_ebuild(text) != text or license_expressions(text) != data['licenses']:
        raise ValueError('Candidate distfile or license contract disagrees with metadata')
    inspector.verify_manifest(bundle / archive_name, manifest)
    return data


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action', required=True)
    create = sub.add_parser('create')
    for name in ('version', 'commit', 'source', 'source-archive', 'lock', 'archive', 'generated', 'cache', 'output'):
        create.add_argument('--' + name, required=True)
    identity = sub.add_parser('identity')
    for name in ('version', 'commit', 'source-archive', 'lock', 'archive', 'metadata'):
        identity.add_argument('--' + name, required=True)
    rotate = sub.add_parser('verify-rotation')
    for name in ('before', 'after', 'fallback', 'candidate'):
        rotate.add_argument(name, type=Path)
    args = p.parse_args()
    try:
        if args.action == 'create':
            data = create_metadata(args.version, args.commit, Path(args.source), Path(args.source_archive), Path(args.lock), Path(args.archive), Path(args.generated), Path(args.cache))
            Path(args.output).write_text(json.dumps(data, sort_keys=True, indent=2) + '\n', encoding='utf-8')
        elif args.action == 'identity':
            data = read_metadata(Path(args.metadata), args.version)
            validate_archive(data, Path(args.archive))
            validate_identity(data, args.commit, Path(args.source_archive), Path(args.lock))
        elif args.action == 'verify-rotation':
            verify_rotation_manifest(args.before, args.after, args.fallback, args.candidate)
    except (OSError, ValueError, KeyError, json.JSONDecodeError, packaging.AutomationError) as error:
        print(f'Distribution validation failed: {error}', file=sys.stderr)
        return 1
    print(f'Distribution {args.action}: OK')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
