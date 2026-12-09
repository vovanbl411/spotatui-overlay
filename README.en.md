# Spotatui for Gentoo

[Русский](README.md)

The overlay provides `media-sound/spotatui`, a terminal Spotify client with playback through librespot. The supported platform is amd64 with glibc. The ebuild excludes musl profiles: upstream selects rodio on musl, while this overlay uses ALSA for Spotify. [Package files](media-sound/spotatui/) · [Upstream](https://github.com/LargeModGames/spotatui)

## Repository and synchronization

As administrator, create `/etc/portage/repos.conf/spotatui-overlay.conf`:

```ini
[spotatui-overlay]
location = /var/db/repos/spotatui-overlay
sync-type = git
sync-uri = https://github.com/vovanbl411/spotatui-overlay.git
auto-sync = yes
```

Keep the main Gentoo repository configured: its eclasses and profiles are required. Run as administrator:

```sh
emaint sync -r spotatui-overlay
```

The `-r` option selects this repository only. Portage clones into `location` on first sync and updates the local tree on subsequent runs. `auto-sync = yes` includes the overlay in general synchronization. Synchronizing updates the repository tree, not installed packages. [Overlay configuration](metadata/layout.conf)

## Installation and KEYWORDS

The ebuild is keyworded `~amd64` (testing). If your profile accepts only stable packages, add the following entry to `/etc/portage/package.accept_keywords`, or to a file named `spotatui` inside that directory:

```text
media-sound/spotatui::spotatui-overlay ~amd64
```

This applies only to the package from this overlay; it does not make other architectures supported. Inspect the plan, then install as administrator:

```sh
emerge -pv media-sound/spotatui::spotatui-overlay
emerge --ask media-sound/spotatui::spotatui-overlay
```

`-p` shows the plan without installing; `-v` shows details including USE flags. The repository suffix selects the package source. Verify the version, repository, USE and dependencies. After confirmation Portage installs the package and planned dependencies; an explicit installation may add it to world.

## USE flags and requirements

Optional flags have no explicit enabled-by-default (`+`) setting in the ebuild; actual defaults depend on your profile and configuration.

| USE flag | Cargo feature | Purpose and requirements |
| --- | --- | --- |
| `cover` | `cover-art` | Cover art in the terminal interface |
| `internet-radio` | `internet-radio` | Internet radio, access to the stream required |
| `local-files` | `local-files` | Playback of supported local audio files |
| `mpris` | `mpris` | MPRIS controls, requires a session D-Bus |
| `qobuz` | `qobuz` | Qobuz source, service access and account required |
| `subsonic` | `subsonic` | Subsonic source, compatible server and account required |
| `visualizer` | `audio-viz` | Audio visualizer, running PipeWire required |
| `youtube` | `youtube` | YouTube search and playback via `yt-dlp` |

For cover art and MPRIS, add to `/etc/portage/package.use` (or its `spotatui` file):

```text
media-sound/spotatui::spotatui-overlay cover mpris
```

Portage shows both flags in the next plan. Spotify playback requires Spotify Premium. `media-libs/alsa-lib` is required at build time and runtime on glibc. ALSA handles Spotify playback even with `visualizer` enabled. Since 0.49.0, enabling `visualizer` adds PipeWire and `llvm-core/clang` to build its bindings. `mpris` adds `sys-apps/dbus` and `youtube` adds `net-misc/yt-dlp`. `ffmpeg` can help with audio processing and remains optional.

The overlay disables Cargo default features and explicitly enables TUI and Spotify streaming. Self-update, telemetry, Discord RPC, scripting, AI DJ/MCP, GUI and Soloist are not enabled. [USE metadata](media-sound/spotatui/metadata.xml) · [Accepted ebuilds](media-sound/spotatui/)

## Update and rollback

After synchronization, repeat `emerge -pv` to inspect the version and dependencies. As administrator:

```sh
emerge --ask --update --newuse media-sound/spotatui::spotatui-overlay
```

`--update` selects updates, `--newuse` accounts for USE changes, and `--ask` requests confirmation. This may update dependencies and rebuild the package.

The overlay normally retains the current and previous ebuild. On a new release, the current ebuild becomes the fallback and the older one is removed. Select the previous version from the synchronized [package directory](media-sound/spotatui/), including the exact `-rN` revision where present:

```sh
emerge -pv '=media-sound/spotatui-<version>::spotatui-overlay'
emerge --ask --oneshot '=media-sound/spotatui-<version>::spotatui-overlay'
```

`=` pins the exact version and revision; `--oneshot` avoids adding the rollback atom to world. Review the plan before confirming. The package uses one slot, so installation replaces the installed version. A subsequent ordinary update may choose the newer release again.

Rollback depends on available ebuilds, distfiles and compatible dependencies. It changes the package, not user configuration, cache or session data. Compatibility with older versions is not guaranteed. Back up important data and verify selected features in a normal session after installation.

## Checks and maintenance

The overlay follows [Gentoo Overlay Standard v0.5](https://github.com/vovanbl411/gentoo-overlay-standard/blob/5a471980b05a351bf57b7b60e6ebf0b2a8aa46c8/STANDARD.md).
Discover → Prepare → Publish creates a Draft PR without automatic merging.
Existing 0.48.0 and 0.49.0 use individual crates; subsequent stable releases use independent crates archives. Fallback Manifest entries and ebuild remain unchanged.

- [Automation](docs/AUTOMATION.en.md)
- [CI and security](docs/CI_AND_SECURITY.en.md)

CI does not perform a full build or runtime acceptance.
