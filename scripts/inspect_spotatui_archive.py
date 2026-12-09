"""Inspect a generated registry archive or compare it with a Portage Manifest."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path


def digest(path: Path, algorithm: str) -> str:
    h = hashlib.new(algorithm)
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def member_identity(tar: tarfile.TarFile, member: tarfile.TarInfo) -> tuple[int, str]:
    stream = tar.extractfile(member)
    if stream is None:
        raise ValueError(f'Cannot read archive member: {member.name}')
    with stream:
        return member.mode & 0o7777, hashlib.file_digest(stream, 'sha256').hexdigest()


def verified_contents(cache: Path, expected: dict[str, str]) -> dict[str, tuple[int, str]]:
    """Compare the archive to registry crates independently verified against Cargo.lock."""
    prefix = 'cargo_home/gentoo/'
    contents = {}
    for crate, checksum in expected.items():
        if not re.fullmatch(r'[A-Za-z0-9_-]+-[A-Za-z0-9.+_-]+', crate) or not re.fullmatch(r'[0-9a-f]{64}', checksum):
            raise ValueError(f'Invalid registry crate identity: {crate}')
        path = cache / f'{crate}.crate'
        if not stat.S_ISREG(path.lstat().st_mode) or digest(path, 'sha256') != checksum:
            raise ValueError(f'Cached crate does not match Cargo.lock: {crate}')
        with tarfile.open(path, 'r|gz') as tar:
            for member in tar:
                parts = member.name.split('/')
                name = prefix + member.name
                if (len(parts) < 2 or parts[0] != crate or
                        any(part in ('', '.', '..') for part in parts) or
                        '\\' in member.name or not member.isfile() or name in contents):
                    raise ValueError(f'Unsafe or duplicate registry crate member: {member.name}')
                contents[name] = member_identity(tar, member)
        checksum_name = f'{prefix}{crate}/.cargo-checksum.json'
        if checksum_name in contents:
            raise ValueError(f'Unexpected checksum file in original crate: {crate}')
        # The pinned generator adds this file, absent from the registry crate.
        checksum_bytes = json.dumps({'package': checksum, 'files': {}}).encode()
        contents[checksum_name] = (0o644, hashlib.sha256(checksum_bytes).hexdigest())
    return contents


def inspect(archive: Path, lock: Path, *, cache: Path | None = None) -> int:
    subprocess.run(['xz', '-t', str(archive)], check=True)
    with lock.open('rb') as f:
        packages = tomllib.load(f)['package']
    expected = {f"{p['name']}-{p['version']}": p['checksum'] for p in packages
                if p.get('source', '').startswith('registry+')}
    contents = verified_contents(cache, expected) if cache is not None else None
    found: set[str] = set()
    checks: dict[str, str] = {}
    with tarfile.open(archive, 'r|xz') as tar:
        for member in tar:
            parts = member.name.split('/')
            if (len(parts) < 4 or parts[:2] != ['cargo_home', 'gentoo'] or
                    any(part in ('', '.', '..') for part in parts) or not member.isfile() or
                    member.name in found):
                raise ValueError(f'Unsafe or duplicate archive member: {member.name}')
            found.add(member.name)
            if contents is not None:
                if member.name not in contents:
                    raise ValueError(f'Unexpected archive file: {member.name}')
                if parts[-1] != '.cargo-checksum.json' and member_identity(tar, member) != contents[member.name]:
                    raise ValueError(f'Archive file differs from verified crate: {member.name}')
            if parts[-1] == '.cargo-checksum.json':
                if len(parts) != 4 or parts[2] in checks or member.size > 100_000:
                    raise ValueError(f'Invalid crate checksum record: {member.name}')
                f = tar.extractfile(member)
                assert f is not None
                with f:
                    data = f.read()
                if contents is not None and (member.mode & 0o7777, hashlib.sha256(data).hexdigest()) != contents[member.name]:
                    raise ValueError(f'Archive checksum file differs from verified crate: {member.name}')
                checks[parts[2]] = json.loads(data)['package']
    if contents is not None and found != contents.keys():
        raise ValueError('Archive file inventory differs from verified crates')
    if contents is not None:
        print('Archive file contents and modes match Cargo.lock-verified crates: OK')
    crates = {name.split('/')[2] for name in found}
    if crates != expected.keys() or checks != expected:
        raise ValueError('Archive registry crate names or package checksums differ from Cargo.lock')
    print(f'Registry crate count: {len(crates)}')
    print(f'Archive size: {archive.stat().st_size} bytes')
    print(f'Archive SHA256: {digest(archive, "sha256")}')
    return len(crates)


def verify_manifest(archive: Path, manifest: Path) -> None:
    records = [line.split() for line in manifest.read_text().splitlines()
               if line.startswith(f'DIST {archive.name} ')]
    if len(records) != 1:
        raise ValueError('Manifest must contain exactly one generated archive record')
    record = records[0]
    if len(record) != 7 or int(record[2]) != archive.stat().st_size:
        raise ValueError('Manifest size or digest fields are invalid')
    checks = dict(zip(record[3::2], record[4::2]))
    if set(checks) != {'BLAKE2B', 'SHA512'}:
        raise ValueError('Manifest must contain BLAKE2B and SHA512 digests')
    for name, expected in checks.items():
        if digest(archive, name.lower()) != expected.lower():
            raise ValueError(f'Manifest {name} mismatch')
    print('Generated archive Manifest digests: OK')


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive', type=Path, required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--lock', type=Path)
    group.add_argument('--manifest', type=Path)
    p.add_argument('--cache', type=Path, help='Compare files with verified registry .crate files; requires --lock')
    args = p.parse_args()
    if args.cache is not None and args.lock is None:
        p.error('--cache requires --lock')
    try:
        if args.lock:
            inspect(args.archive, args.lock, cache=args.cache)
        else:
            verify_manifest(args.archive, args.manifest)
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as e:
        print(f'Archive validation failed: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
