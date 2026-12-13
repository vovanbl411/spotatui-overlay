# CI and security

[Русский](CI_AND_SECURITY.md)

## CI

F07 (Stage 07): keep the repeated unit tests in Prepare until the required CI check is verified to run and block merging on failure or a missing result for automation PRs.

CI runs on PRs into main and pushes to main. Required job: Overlay policy (structure, Manifest, unit tests, shell syntax, pkgcheck). Prepare additionally validates the final candidate including Portage resolver. CI success does not establish build or playback success.

## Permissions and acceptance

Discover and Prepare: contents:read and pull-requests:read; Publish: actions:read, contents:write, pull-requests:write only from trusted main. Checkout does not persist credentials. Base SHA, artifact ID/digest, run/attempt, exact diff and conflicting refs/PRs are checked. Published archives are accessible before the Draft PR.

The owner enables protection against deletion, direct pushes and force-pushes to main, required Overlay policy and manual merge. Verify Actions permissions and actual CI execution for automated PRs. A workflow triggered by a PR created with GITHUB_TOKEN may require approval by a user with write access; approve if required and verify success on the exact head. Missing results are not PASS. Do not enable auto-merge. Accept the exact head after review.

## Runtime and recovery

For a new version separately build, install and launch with ALSA playback and applicable USE flags. On automation failure follow AUTOMATION.en.md; never publish credentials or auth/cache contents.
