#!/usr/bin/env bash
# Generate registry distfiles and validate the final candidate using native tools.
set -euo pipefail
version="$1"
candidate="$2"
overlay="$3"
source="$4"
archive="$5"
cache="$6"
mode="$7"
fallback="$8"
work="$RUNNER_TEMP/spotatui-independent"
summary() { printf '%s\n' "$*" | tee -a "$GITHUB_STEP_SUMMARY"; }
cleanup() { docker rm -f spotatui-independent-portage >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker create --name spotatui-independent-portage "$GENTOO_PORTAGE_IMAGE" /bin/true >/dev/null
python3 -m venv "$work/venv"
env -u GH_TOKEN -u GITHUB_TOKEN "$work/venv/bin/python" -m pip install 'pycargoebuild==0.17.2' 'pkgcore==0.12.51' 'pkgdev==0.2.19' 'pkgcheck==0.10.49'
docker run --rm --network none --volumes-from spotatui-independent-portage:ro \
  --entrypoint cat "$GENTOO_STAGE3_IMAGE" /var/db/repos/gentoo/metadata/license-mapping.conf > "$work/license-mapping.conf"
test -s "$work/license-mapping.conf"
cp "$candidate" "$work/generated.ebuild"
printf '\n# Dependent crate licenses\nLICENSE+=""\n' >> "$work/generated.ebuild"
case "$mode" in
  generation) option=--write-crate-tarball ;;
  reuse) option=--use-crate-tarball ;;
  *) exit 1 ;;
esac
(
  cd "$source"
  env -u GH_TOKEN -u GITHUB_TOKEN HOME="$work" "$work/venv/bin/pycargoebuild" \
    --no-config "$option" --crate-tarball-path "$archive" --distdir "$cache" \
    --license-mapping "$work/license-mapping.conf" --inplace "$work/generated.ebuild" --no-manifest .
) 2>&1 | tee "$work/logs/generator.log"
python3 "$overlay/scripts/inspect_spotatui_archive.py" --archive "$archive" --lock "$source/Cargo.lock" --cache "$cache"
(
  cd "$overlay"
  env -u GH_TOKEN -u GITHUB_TOKEN "$work/venv/bin/pmaint" sync --import-masters .
  env -u GH_TOKEN -u GITHUB_TOKEN "$work/venv/bin/pkgdev" manifest --distdir "$work/dist" media-sound/spotatui
  env -u GH_TOKEN -u GITHUB_TOKEN "$work/venv/bin/pkgcheck" scan --profile default/linux/amd64/23.0 --exit
) 2>&1 | tee "$work/logs/pkgcore.log"
docker run --rm --network none --volumes-from spotatui-independent-portage:ro \
  --mount "type=bind,src=$overlay,dst=/overlay,readonly" \
  --workdir /overlay --env CANDIDATE_VERSION="$version" --env FALLBACK_VERSION="$fallback" \
  "$GENTOO_STAGE3_IMAGE" /bin/bash -euo pipefail -c '
    mkdir -p /etc/portage/repos.conf /etc/portage/package.accept_keywords
    printf "%s\n" "[DEFAULT]" "main-repo = gentoo" "[gentoo]" "location = /var/db/repos/gentoo" "auto-sync = no" "[spotatui-overlay]" "location = /overlay" "masters = gentoo" "auto-sync = no" > /etc/portage/repos.conf/spotatui-overlay.conf
    printf "=media-sound/spotatui-%s::spotatui-overlay ~amd64\n" "$CANDIDATE_VERSION" "$FALLBACK_VERSION" > /etc/portage/package.accept_keywords/spotatui
    for version in "$CANDIDATE_VERSION" "$FALLBACK_VERSION"; do
      emerge -pv --with-bdeps=y --autounmask=n --oneshot "=media-sound/spotatui-$version::spotatui-overlay"
    done
  ' 2>&1 | tee "$work/logs/portage.log"
summary "Registry archive, pkgdev Manifest, pkgcheck and Portage resolver completed."
