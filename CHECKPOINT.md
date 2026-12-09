# Checkpoint: Gentoo Overlay Standard v0.5

## Accepted implementation

Migration merged in PR #13 at `a79c4c0c3932cab40c01bd3c7d5666d7c122babc`. Original base: `0baee29344fcfe38657c141e23f7f3ad79ee9871`. Standard reference: `5a47198`; Zed reference: `e0ec13d`.

The retained ebuilds are 0.48.0 and 0.49.0. Existing package files, Manifest, metadata and profiles were unchanged by the migration. New stable releases use overlay-owned registry archives; mixed retention is supported.

## Verified evidence (2026-12-10)

- Independent follow-up review of the merged implementation: PASS; SECURITY (archive content comparison in generation and reuse) and DRIFT (publication regression coverage) resolved by `05f854638fca76a11ecf59b931e0a5aff96b447b`.
- Full migration `git diff --check`, overlay policy, shell syntax and 59 Python unit tests: PASS.
- [Pre-merge CI](https://github.com/vovanbl411/spotatui-overlay/actions/runs/48427140317) and [post-merge CI](https://github.com/vovanbl411/spotatui-overlay/actions/runs/48427638164): PASS, including Gentoo metadata checks.
- Repository description is configured. The release watcher is active; a post-migration run has not yet been observed.
- Upstream latest stable release is v0.49.0, matching the latest retained ebuild.

## Remaining acceptance gates

- Repository configuration: at the last public API check main was reported unprotected and no rulesets were listed. Owner must verify protection, required Overlay policy check, Actions permissions and manual merge policy. Actions permissions were not observable through the available integration.
- Run the watcher on main in dry-run mode and verify Discover reports up-to-date with no publication.
- On the next real stable upstream release, verify Prepare, resolver results for candidate and fallback, asset publication/reuse and the automation-created Draft PR and its CI. Full Gentoo build, installation and runtime playback acceptance are separate gates.

Implementation review is complete. Do not reopen the migration or change the accepted packaging contract without new material evidence. See [automation](docs/AUTOMATION.en.md) and [CI and security](docs/CI_AND_SECURITY.en.md).
