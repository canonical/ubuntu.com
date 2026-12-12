#!/usr/bin/env bash
# install-lychee.sh — install the pinned lychee release, checking its checksum.
#
# Usage: install-lychee.sh [DIRECTORY]
#
# Installs lychee into DIRECTORY (default ~/.local/bin) and, on GitHub
# Actions, adds that directory to the PATH of the later steps.

set -euo pipefail

VERSION="0.24.2"
SHA256="1f4e0ef7f6554a6ed33dd7ac144fb2e1bbed98598e7af973042fc5cd43951c9a"
ARCHIVE="lychee-x86_64-unknown-linux-gnu.tar.gz"
URL="https://github.com/lycheeverse/lychee/releases/download/lychee-v${VERSION}/${ARCHIVE}"

directory="${1:-$HOME/.local/bin}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

curl --fail --silent --show-error --location --output "$work/$ARCHIVE" "$URL"
echo "$SHA256  $work/$ARCHIVE" | sha256sum --check --quiet
tar -xzf "$work/$ARCHIVE" -C "$work"
mkdir -p "$directory"
install -m 755 "$(find "$work" -type f -name lychee | head -n 1)" "$directory/lychee"

if [ -n "${GITHUB_PATH:-}" ]; then
  echo "$directory" >> "$GITHUB_PATH"
fi
"$directory/lychee" --version
