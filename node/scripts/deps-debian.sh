#!/bin/sh
# Packages needed to build and run an OMI node on Debian, Ubuntu or Raspberry Pi OS (64-bit).
# The same list is used by the Linux CI jobs, which install it into clean containers.
#
#   sh node/scripts/deps-debian.sh            # print the apt command
#   sh node/scripts/deps-debian.sh --list     # print only the package names
#   sudo sh node/scripts/deps-debian.sh --install
#
# Build (strfry): git g++ make perl libssl-dev zlib1g-dev liblmdb-dev libflatbuffers-dev
#                 libsecp256k1-dev libzstd-dev, plus ca-certificates for the https clone.
# Run (omi): python3 (3.8 or newer, standard library only), curl to fetch nak.
set -eu
PKGS="ca-certificates curl git g++ make perl python3 libssl-dev zlib1g-dev liblmdb-dev libflatbuffers-dev libsecp256k1-dev libzstd-dev"
case "${1:-}" in
  --list) echo "$PKGS" ;;
  --install)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    # shellcheck disable=SC2086
    apt-get install -y -q --no-install-recommends $PKGS ;;
  "") echo "sudo apt-get install -y --no-install-recommends $PKGS" ;;
  *) echo "usage: $0 [--list|--install]" >&2; exit 1 ;;
esac
