#!/bin/sh
# Homebrew packages needed to build strfry and run an OMI node on macOS (same list as strfry's README).
#   sh node/scripts/deps-macos.sh            # print the brew command
#   sh node/scripts/deps-macos.sh --install  # run it
set -eu
PKGS="pkg-config libtool openssl zlib lmdb flatbuffers secp256k1 zstd libuv perl"
case "${1:-}" in
  --list) echo "$PKGS" ;;
  --install) # shellcheck disable=SC2086
    brew install --quiet $PKGS ;;
  "") echo "brew install $PKGS" ;;
  *) echo "usage: $0 [--list|--install]" >&2; exit 1 ;;
esac
