#!/bin/sh
# Installs the pinned Blood for CI (macOS arm64) where the justfile looks for it. The checksum is
# of the release archive; change it together with the version here and in workspace.blood.
set -eu
version=0.0.26
sha256=d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028

archive="$(mktemp -d)/blood.tar.gz"
curl -fsSL --retry 3 -o "$archive" \
    "https://github.com/anomalyco/blood/releases/download/v$version/blood-$version-macos-arm64.tar.gz"
echo "$sha256  $archive" | shasum -a 256 -c -

home="$HOME/.blood/toolchains/v$version"
mkdir -p "$home" "$HOME/.blood/bin"
tar xzf "$archive" -C "$home"
ln -sfn "$home/blood" "$HOME/.blood/bin/blood"
"$HOME/.blood/bin/blood" --version
