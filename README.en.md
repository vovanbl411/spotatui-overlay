# Spotatui for Gentoo

[Русский](README.md)

## Repository and synchronization

Add the repository using Portage repos.conf or eselect-repository as appropriate, with name `spotatui-overlay`, master `gentoo` and Git URL https://github.com/vovanbl411/spotatui-overlay.git. Sync with `emerge --sync spotatui-overlay`.

## Installation and KEYWORDS

Accept `~amd64` for `media-sound/spotatui::spotatui-overlay` in package.accept_keywords and install using `emerge -av media-sound/spotatui::spotatui-overlay`. Supported platform: amd64 glibc.

## USE flags and requirements

The package uses ALSA playback and disables default Cargo features. Optional USE flags: cover (cover-art), internet-radio, local-files, mpris (D-Bus), qobuz, subsonic, visualizer (PipeWire and clang), youtube (yt-dlp). Rust minimum for 0.49.0 is 1.95.0. See the ebuild for exact dependencies.

## Update and rollback

The overlay retains the current and previous stable ebuild. To roll back, select the exact retained version including any Gentoo revision. Existing 0.48.0 and 0.49.0 use individual crates; newly prepared stable releases use independent crates archives. Fallback Manifest entries are preserved.

## Checks and maintenance

The overlay follows [Gentoo Overlay Standard v0.5](https://github.com/vovanbl411/gentoo-overlay-standard/blob/5a471980b05a351bf57b7b60e6ebf0b2a8aa46c8/STANDARD.md). Discover → Prepare → Publish creates a Draft PR, never auto-merges.

- [Automation](docs/AUTOMATION.en.md)
- [CI and security](docs/CI_AND_SECURITY.en.md)

CI does not perform a full build or runtime acceptance.
