# Automation

[Русский](AUTOMATION.md)

## Update path

`release-watcher.yml` (daily at 05:23 UTC or manually) invokes `watch_release.py`. Discover selects the numeric stable release, checks tag SHA and open PRs. Closed PRs do not prevent preparation. `release-update.yml` also supports manual dispatch with an exact tag.

Prepare: `prepare_release.py` creates an isolated checkout of the exact base; `prepare_spotatui_release.py` verifies sources, Cargo contract and licenses. `scripts/ci/independent-crates.sh` uses pinned pycargoebuild, pkgdev, pkgcheck and Gentoo images and validates Manifest and resolver. Handoff includes patch, tree, base, run, attempt, upstream SHA and crates metadata/archive.

Publish: `publish_release.py` verifies handoff origin and exact diff; `crates_github.py` publishes or verifies already published assets, then creates a branch and Draft PR. Only main, successful Prepare and trusted workflows are allowed. Dry-run performs no remote writes.

## Distfiles

New stable releases use `crates-v<VERSION>`, assets `spotatui-<VERSION>-overlay-crates.tar.xz` and matching JSON. Existing individual crates are retained for fallback. Cargo.lock, SHA and Manifest are checked. In both modes the archive file inventory, SHA-256 and modes are compared with local `.crate` files verified against Cargo.lock before acceptance. Assets are never overwritten. Git dependencies require a manual decision.

## Retry and recovery

On failure stop publication and inspect summary, logs, remote main, branch, PR, release/tag and assets. Never automatically delete or overwrite data. Retry only after confirming identity or resolving conflicts manually. Full build and playback are separate checks.
