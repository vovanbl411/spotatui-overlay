# Repository instructions

- This repository is authoritative for Spotatui packaging. Follow [Gentoo Overlay Standard v0.5](https://github.com/vovanbl411/gentoo-overlay-standard/blob/5a471980b05a351bf57b7b60e6ebf0b2a8aa46c8/STANDARD.md). README and docs describe maintenance; CHECKPOINT.md records validation.
- Retain the current and previous stable ebuild, including exact fallback revision and its Manifest records. Existing individual crates remain valid; new stable releases use overlay-owned registry archives. Do not remove historical published assets.
- Preserve amd64 glibc, ALSA playback, disabled default Cargo features, USE mapping, dependencies and licensing. A changed upstream feature graph, native dependency, Rust minimum, license or Git dependency requires owner review, not automatic adaptation.
- Discover and Prepare are read-only; Publish accepts only the verified candidate from main. Do not overwrite assets or bypass conflicts. Owner merges manually after reviewing the exact head, diff and required CI.
- Run `python3 scripts/overlay_policy.py`, `python3 -m unittest discover -s tests -v`, shell syntax checks and applicable Gentoo metadata checks. Full build and runtime playback are separate acceptance gates. Do not commit generated md5-cache or unrelated changes.
- Do not change ebuilds, infrastructure or repository settings outside the requested scope.
