from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import stat
import tarfile
import tempfile
import unittest
import zipfile
from email.message import Message
from pathlib import Path
from unittest.mock import call, patch
from urllib.response import addinfourl

import sys
sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import prepare_spotatui_release as automation


class ReleaseAutomationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.package = self.root / automation.PACKAGE_DIR
        self.package.mkdir(parents=True)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def ebuild(self, name: str, version: str, crates: set[str] | None = None) -> Path:
        path = self.package / name
        crate_entries = sorted(crates or {"serde@1.0.0"})
        crates_block = "\n".join(f"\t{crate}" for crate in crate_entries)
        path.write_text(
            f'EAPI=8\nCRATES="\n{crates_block}\n"\nIUSE="mpris"\n'
            f'{automation.SOURCE_DECLARATION}\nLICENSE="MIT"\n'
            f'RDEPEND="mpris? ( sys-apps/dbus )"\n'
            f'src_configure() {{\n local -a myfeatures=( tui streaming )\n'
            f' use mpris && myfeatures+=( mpris )\n}}\n# {version}\n',
            encoding="utf-8",
        )
        return path

    def release(self, version: str) -> dict[str, str]:
        return {
            "tag": f"v{version}",
            "version": version,
            "url": f"https://github.com/{automation.UPSTREAM}/releases/tag/v{version}",
        }

    def cargo_source(
        self,
        path: Path,
        version: str,
        *,
        features: str | None = None,
        native: bool = False,
        package_fields: str = "",
        license_file_content: str | None = None,
    ) -> Path:
        path.mkdir(parents=True)
        path.joinpath("Cargo.toml").write_text(
            f'[package]\nname="spotatui"\nversion="{version}"\nrust-version="1.91"\n'
            + package_fields
            + f'[features]\ntui=[]\nstreaming=[]\ncover-art=[]\ninternet-radio=[]\n'
            f'local-files=[]\nmpris=[]\nqobuz=[]\nsubsonic=[]\naudio-viz=[]\nyoutube=[]\n'
            + ('[dependencies]\nalsa-sys="0.3"\n' if native else "")
            + (features or ""),
            encoding="utf-8",
        )
        path.joinpath("Cargo.lock").write_text(
            'version = 3\n\n[[package]]\nname = "spotatui"\nversion = "'
            + version
            + '"\n\n[[package]]\nname = "serde"\nversion = "1.0.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n',
            encoding="utf-8",
        )
        if license_file_content is not None:
            path.joinpath("LICENSE.txt").write_text(license_file_content, encoding="utf-8")
        return path

    def test_release_tag_parser_rejects_prerelease_and_non_semver(self) -> None:
        release = {
            "tag_name": "v1.2.3-rc.1",
            "html_url": f"https://github.com/{automation.UPSTREAM}/releases/tag/v1.2.3-rc.1",
            "draft": False,
            "prerelease": True,
        }
        self.assertIsNone(automation.stable_release(release))
        release["tag_name"] = "v1.2.4"
        release["html_url"] = f"https://github.com/{automation.UPSTREAM}/releases/tag/v1.2.4"
        release["draft"] = True
        release["prerelease"] = False
        self.assertIsNone(automation.stable_release(release))
        with self.assertRaises(automation.AutomationError):
            automation.Version.parse("1.2.3-rc.1")

    def test_stable_release_and_latest_version_are_recognized(self) -> None:
        release = {
            "tag_name": "v1.2.4",
            "html_url": f"https://github.com/{automation.UPSTREAM}/releases/tag/v1.2.4",
            "draft": False,
            "prerelease": False,
        }
        parsed = automation.stable_release(release)
        self.assertEqual(parsed["version"], "1.2.4")
        self.ebuild("spotatui-1.2.4.ebuild", "1.2.4")
        self.assertEqual(automation.candidate_plan(self.root, parsed)["outcome"], "up-to-date")

    def test_new_release_creates_candidate_plan(self) -> None:
        self.ebuild("spotatui-1.2.3.ebuild", "1.2.3")
        plan = automation.candidate_plan(self.root, self.release("1.2.4"))
        self.assertEqual(plan["outcome"], "release-available")
        self.assertEqual(plan["candidate"], "spotatui-1.2.4.ebuild")

    def test_first_rotation_keeps_only_existing_revision_as_fallback(self) -> None:
        self.ebuild("spotatui-0.47.0-r1.ebuild", "0.47.0")
        plan = automation.candidate_plan(self.root, self.release("0.48.0"))
        self.assertIsNone(plan["removed"])
        self.assertEqual(plan["fallback"], "spotatui-0.47.0-r1.ebuild")

    def test_rotation_discards_old_fallback_and_keeps_current_revision(self) -> None:
        self.ebuild("spotatui-0.46.0.ebuild", "0.46.0")
        self.ebuild("spotatui-0.47.0-r1.ebuild", "0.47.0")
        plan = automation.candidate_plan(self.root, self.release("0.48.0"))
        self.assertEqual(plan["fallback"], "spotatui-0.47.0-r1.ebuild")
        self.assertEqual(plan["removed"], "spotatui-0.46.0.ebuild")

    def test_crates_are_replaced_from_cargo_lock_without_changing_contract(self) -> None:
        ebuild = self.ebuild("spotatui-1.2.3.ebuild", "1.2.3").read_text()
        updated = automation.replace_crates(ebuild, {"serde@1.0.1", "tokio@1.2.3"})
        self.assertEqual(automation.crates_from_ebuild(updated), {"serde@1.0.1", "tokio@1.2.3"})
        self.assertIn('IUSE="mpris"', updated)
        self.assertIn('RDEPEND="mpris? ( sys-apps/dbus )"', updated)

    def test_new_crate_license_requires_manual_packaging_review(self) -> None:
        current = 'LICENSE="MIT BSD-2"\n'
        generated = current + '\n# Dependent crate licenses\nLICENSE+="\n\tMIT Apache-2.0\n"\n'
        with self.assertRaisesRegex(automation.AutomationError, "not covered by the current LICENSE"):
            automation.check_crate_licenses(current, generated)

    def test_unrelated_upstream_feature_change_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            old = self.cargo_source(base / "old", "1.2.3")
            new = self.cargo_source(
                base / "new", "1.2.4", features="new-source=[]\n"
            )
    
            automation.check_source_contract(
                old, new,
                automation.Version(1, 2, 3),
                automation.Version(1, 2, 4),
                {"tui", "streaming"},
            )

    def test_transitive_feature_change_stops_preparation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
    
            old = self.cargo_source(
                base / "old", "1.2.3", features="helper=[]\n"
            )
            new = self.cargo_source(
                base / "new", "1.2.4",
                features='helper=["streaming"]\n'
            )
    
            for source in (old, new):
                cargo = source / "Cargo.toml"
                cargo.write_text(
                    cargo.read_text().replace(
                        "tui=[]", 'tui=["helper"]'
                    )
                )

            with self.assertRaisesRegex(
                automation.AutomationError, "Cargo features changed"
            ):
                automation.check_source_contract(
                    old, new,
                    automation.Version(1, 2, 3),
                    automation.Version(1, 2, 4),
                    {"tui", "streaming"},
                )

    def test_changed_application_license_stops_preparation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            old = self.cargo_source(base / "old", "1.2.3", package_fields='license="MIT"\n')
            new = self.cargo_source(base / "new", "1.2.4", package_fields='license="GPL-3.0-only"\n')
            with self.assertRaisesRegex(automation.AutomationError, "package.license changed"):
                automation.check_source_contract(
                    old, new, automation.Version(1, 2, 3), automation.Version(1, 2, 4), {"tui", "streaming"}
                )

    def test_changed_application_license_file_stops_preparation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            fields = 'license-file="LICENSE.txt"\n'
            old = self.cargo_source(
                base / "old", "1.2.3", package_fields=fields, license_file_content="MIT License\n"
            )
            new = self.cargo_source(
                base / "new", "1.2.4", package_fields=fields, license_file_content="GPL License\n"
            )
            with self.assertRaisesRegex(automation.AutomationError, "license-file contents changed"):
                automation.check_source_contract(
                    old, new, automation.Version(1, 2, 3), automation.Version(1, 2, 4), {"tui", "streaming"}
                )

    def test_native_dependency_change_stops_preparation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            old = self.cargo_source(base / "old", "1.2.3")
            new = self.cargo_source(base / "new", "1.2.4", native=True)
            with self.assertRaisesRegex(automation.AutomationError, "Native/system Cargo dependencies changed"):
                automation.check_source_contract(
                    old, new, automation.Version(1, 2, 3), automation.Version(1, 2, 4), {"tui"}
                )

    def test_native_dependency_change_cannot_be_hidden_by_another_target_or_kind(self) -> None:
        for other_header in ('target."cfg(windows)".dependencies', 'target."cfg(unix)".build-dependencies'):
            with self.subTest(other_header=other_header), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                old = self.cargo_source(base / "old", "1.2.3")
                new = self.cargo_source(base / "new", "1.2.4")
                for source, version in ((old, "0.3"), (new, "0.4")):
                    with (source / "Cargo.toml").open("a", encoding="utf-8") as cargo:
                        cargo.write(
                            f'\n[target."cfg(unix)".dependencies]\nalsa-sys="{version}"\n'
                            f'[{other_header}]\nalsa-sys="0.5"\n'
                        )
                with self.assertRaisesRegex(automation.AutomationError, "Native/system Cargo"):
                    automation.check_source_contract(
                        old, new, automation.Version(1, 2, 3), automation.Version(1, 2, 4), {"tui"}
                    )

    def test_tag_and_package_version_must_match(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            old = self.cargo_source(base / "old", "1.2.3")
            new = self.cargo_source(base / "new", "1.2.5")
            with self.assertRaisesRegex(automation.AutomationError, "does not match Cargo"):
                automation.check_source_contract(
                    old, new, automation.Version(1, 2, 3), automation.Version(1, 2, 4), {"tui", "streaming"}
                )

    def test_missing_mapped_cargo_feature_stops_preparation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            old = self.cargo_source(base / "old", "1.2.3")
            new = self.cargo_source(base / "new", "1.2.4")
            with self.assertRaisesRegex(automation.AutomationError, "features missing upstream"):
                automation.check_source_contract(
                    old, new, automation.Version(1, 2, 3), automation.Version(1, 2, 4), {"tui", "required-future"}
                )

    def test_git_cargo_dependency_requires_packaging_decision(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            old = self.cargo_source(base / "old", "1.2.3")
            new = self.cargo_source(base / "new", "1.2.4")
            lock = new / "Cargo.lock"
            lock.write_text(
                lock.read_text().replace(
                    "registry+https://github.com/rust-lang/crates.io-index",
                    "git+https://github.com/example/custom-crate?rev=abc123#abc123",
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(automation.AutomationError, "Git dependencies"):
                automation.check_source_contract(
                    old, new, automation.Version(1, 2, 3), automation.Version(1, 2, 4), {"tui"}
                )

    def source_tar(self, extra: tarfile.TarInfo | None = None) -> bytes:
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w", pax_headers={"comment": "a" * 40}) as archive:
            for name in ("Cargo.toml", "Cargo.lock"):
                data = b"test"
                member = tarfile.TarInfo(f"spotatui-1.2.4/{name}")
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
            if extra is not None:
                archive.addfile(extra)
        return raw.getvalue()

    def test_source_archive_checks_commit_and_entire_stream(self) -> None:
        version = automation.Version.parse("1.2.4")
        archive = self.root / "source.tar.gz"
        raw = self.source_tar()
        compressed = gzip.compress(raw, mtime=0)
        archive.write_bytes(compressed)
        source = automation.extract_source(archive, self.root / "valid", version, "a" * 40)
        self.assertEqual((source / "Cargo.lock").read_bytes(), b"test")
        for data, commit, message in (
            (compressed, "b" * 40, "commit"),
            (compressed[:-4], "a" * 40, "gzip/tar"),
            (gzip.compress(raw[:-1024] + b"X" * 1024), "a" * 40, "terminator or trailing data"),
        ):
            with self.subTest(message=message):
                archive.write_bytes(data)
                with self.assertRaisesRegex(automation.AutomationError, message):
                    automation.extract_source(archive, self.root / "invalid", version, commit)
                self.assertFalse((self.root / "invalid").exists())

    def test_source_archive_rejects_unexpected_paths_and_file_types(self) -> None:
        version = automation.Version.parse("1.2.4")
        archive = self.root / "source.tar.gz"
        link = tarfile.TarInfo("spotatui-1.2.4/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "Cargo.toml"
        for entry in (tarfile.TarInfo("spotatui-1.2.4/../outside"), link,
                      tarfile.TarInfo("spotatui-1.2.4/Cargo.lock")):
            with self.subTest(name=entry.name):
                archive.write_bytes(gzip.compress(self.source_tar(entry), mtime=0))
                with self.assertRaisesRegex(automation.AutomationError, "Unexpected path or type"):
                    automation.extract_source(archive, self.root / "invalid", version, "a" * 40)
                self.assertFalse((self.root / "invalid").exists())

    def test_baseline_archive_must_match_accepted_manifest_before_extraction(self) -> None:
        archive = self.root / "source.tar.gz"
        archive.write_bytes(gzip.compress(self.source_tar(), mtime=0))
        result = type("Download", (), {"stdout": automation.source_url("v1.2.4")})()
        with patch.object(automation, "run_checked", return_value=result):
            with self.assertRaisesRegex(automation.AutomationError, "accepted Manifest"):
                automation.download_source(
                    automation.Version.parse("1.2.4"), "a" * 40, archive, self.root / "extract",
                    accepted=self.distfile_evidence(b"different"),
                )
        self.assertFalse((self.root / "extract").exists())

    def test_manifest_verifies_retained_candidate_and_shared_distfiles(self) -> None:
        old_source = self.distfile_evidence(b"old source")
        new_source = self.distfile_evidence(b"new source")
        shared = self.distfile_evidence(b"shared crate")
        retained = {"spotatui-1.2.3.tar.gz", "shared.crate"}
        candidate = {"spotatui-1.2.4.tar.gz", "shared.crate"}
        accepted = {"spotatui-1.2.3.tar.gz": old_source, "shared.crate": shared,
                    "spotatui-1.2.2.tar.gz": old_source}
        entries = {"spotatui-1.2.3.tar.gz": old_source, "shared.crate": shared,
                   "spotatui-1.2.4.tar.gz": new_source}
        automation.check_candidate_manifest(entries, accepted, retained, candidate, "spotatui-1.2.4.tar.gz", new_source)
        for changed, error in (
            ({**entries, "spotatui-1.2.2.tar.gz": old_source}, "unexpected or missing"),
            ({**entries, "shared.crate": new_source}, "accepted fallback"),
            ({**entries, "spotatui-1.2.4.tar.gz": old_source}, "verified source archive"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(automation.AutomationError, error):
                automation.check_candidate_manifest(changed, accepted, retained, candidate, "spotatui-1.2.4.tar.gz", new_source)
        (self.root / "shared.crate").write_bytes(b"shared crate")
        automation.verify_candidate_distfiles(self.root, entries, {"shared.crate": shared})
        (self.root / "shared.crate").write_bytes(b"shared cratE")
        with self.assertRaisesRegex(automation.AutomationError, "changed during Manifest generation"):
            automation.verify_candidate_distfiles(self.root, entries, {"shared.crate": shared})

    def test_cargo_lock_registry_entries_feed_crates_update(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = self.cargo_source(Path(temporary) / "source", "1.2.3")
            self.assertEqual(automation.lock_crates(source), {"serde@1.0.0"})
            original = self.ebuild("spotatui-1.2.3.ebuild", "1.2.3").read_text()
            updated = automation.replace_crates(original, automation.lock_crates(source))
            self.assertEqual(automation.crates_from_ebuild(updated), {"serde@1.0.0"})


    @staticmethod
    def distfile_evidence(data: bytes) -> dict:
        return {"size": len(data), "BLAKE2B": hashlib.blake2b(data).hexdigest(), "SHA512": hashlib.sha512(data).hexdigest()}

    @staticmethod
    def manifest(entries: dict) -> str:
        return "".join(
            f"DIST {name} {entry['size']} BLAKE2B {entry['BLAKE2B']} SHA512 {entry['SHA512']}\n"
            for name, entry in sorted(entries.items())
        )


if __name__ == "__main__":
    unittest.main()
