#!/bin/sh
# Install an OMI pilot node (draft 0.2) into a self-contained prefix.
# Never uses sudo and never touches system directories.
#
#   ./install.sh                         # prefix ~/.local/omi, builds strfry, downloads nak
#   ./install.sh --prefix /opt/omi       # any writable directory
#   ./install.sh --strfry-binary PATH    # reuse an existing strfry built at the pinned commit
#   ./install.sh --nak-binary PATH       # reuse an existing nak of the pinned version
#   ./install.sh --link-dir ~/.local/bin # also symlink `omi` there
#   ./install.sh --jobs N                # parallel compile jobs for strfry (default: by CPU and memory)
#
# Build dependencies for strfry (install them yourself first; see TESTING.md):
#   Debian/Ubuntu/Raspberry Pi OS: sh scripts/deps-debian.sh   (prints the apt command; --install runs it)
#   macOS (Homebrew): brew install pkg-config libtool openssl zlib lmdb flatbuffers secp256k1 zstd libuv perl
set -eu

SRC="$(cd "$(dirname "$0")" && pwd)"
. "$SRC/VERSIONS"
PREFIX="$HOME/.local/omi"
STRFRY_BIN=""
NAK_BIN=""
LINK_DIR=""
JOBS="${OMI_BUILD_JOBS:-}"

while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2 ;;
    --strfry-binary) STRFRY_BIN="$2"; shift 2 ;;
    --nak-binary) NAK_BIN="$2"; shift 2 ;;
    --link-dir) LINK_DIR="$2"; shift 2 ;;
    --jobs) JOBS="$2"; shift 2 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "install.sh: unknown option $1" >&2; exit 1 ;;
  esac
done

say() { printf '%s\n' "install: $*"; }
fail() { printf '%s\n' "install: ERROR: $*" >&2; exit 1; }

case "$PREFIX" in /*) ;; *) PREFIX="$(pwd)/$PREFIX" ;; esac
case "$PREFIX" in /|/usr|/usr/local|/etc|/bin|/sbin|"$HOME") fail "refusing prefix $PREFIX; use a dedicated directory" ;; esac

OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) ARCH=amd64 ;;
  aarch64|arm64) ARCH=arm64 ;;
  armv7l|armv6l|armhf|i386|i686) fail "unsupported architecture $ARCH: the node needs a 64-bit system (strfry maps a 64 GiB LMDB file); on a Raspberry Pi install the 64-bit Raspberry Pi OS" ;;
  *) fail "unsupported architecture $ARCH" ;;
esac
case "$OS" in linux|darwin) ;; *) fail "unsupported OS $OS" ;; esac

command -v python3 >/dev/null || fail "python3 (3.8 or newer) is required"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || fail "python3 3.8 or newer is required"

sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

# Parallel compile jobs. strfry's larger C++ files need up to about 1.3 GiB each to compile (measured in CI), so the
# default is the smaller of the CPUs available to us and the memory available divided by 1.5 GiB.
# Both read the cgroup limits on Linux (containers, systemd slices), not just the host totals.
default_jobs() {
  cpus="$( (getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2) | tr -d ' ')"
  cg=/sys/fs/cgroup
  if [ -r /proc/self/cgroup ]; then
    rel="$(sed -n 's/^0:://p' /proc/self/cgroup | head -n 1)"
    [ -n "$rel" ] && [ -d "$cg$rel" ] && cg="$cg$rel"
  fi
  if [ -r "$cg/cpu.max" ]; then
    q="$(cut -d' ' -f1 "$cg/cpu.max")"; p="$(cut -d' ' -f2 "$cg/cpu.max")"
    if [ "$q" != max ] && [ -n "$p" ] && [ "$p" -gt 0 ]; then
      c=$(( (q + p - 1) / p )); [ "$c" -lt "$cpus" ] && cpus=$c
    fi
  fi
  mem_kib=""
  [ -r /proc/meminfo ] && mem_kib="$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)"
  if [ -r "$cg/memory.max" ]; then
    m="$(cat "$cg/memory.max")"
    if [ "$m" != max ]; then
      cur="$(cat "$cg/memory.current" 2>/dev/null || echo 0)"
      cg_kib=$(( (m - cur) / 1024 ))
      if [ -z "$mem_kib" ] || [ "$cg_kib" -lt "$mem_kib" ]; then mem_kib=$cg_kib; fi
    fi
  fi
  j=$cpus
  if [ -n "$mem_kib" ]; then
    by_mem=$(( mem_kib / 1572864 )); [ "$by_mem" -lt 1 ] && by_mem=1
    [ "$by_mem" -lt "$j" ] && j=$by_mem
  fi
  [ "$j" -lt 1 ] && j=1
  echo "$j"
}
[ -n "$JOBS" ] || JOBS="$(default_jobs)"
case "$JOBS" in ''|*[!0-9]*|0) fail "--jobs needs a positive number (got '$JOBS')" ;; esac

mkdir -p "$PREFIX/bin" "$PREFIX/lib/omi" "$PREFIX/share/omi" "$PREFIX/src"
SHORT="$(printf '%s' "$STRFRY_COMMIT" | cut -c1-7)"

# --- strfry -------------------------------------------------------------------
if [ -n "$STRFRY_BIN" ]; then
  say "using provided strfry: $STRFRY_BIN"
  cp "$STRFRY_BIN" "$PREFIX/bin/strfry.new"
else
  command -v git >/dev/null || fail "git is required to build strfry"
  command -v make >/dev/null || fail "make is required to build strfry"
  command -v perl >/dev/null || fail "perl is required to build strfry"
  DIR="$PREFIX/src/strfry"
  if [ ! -d "$DIR/.git" ]; then
    say "cloning strfry"
    git clone --quiet "$STRFRY_REPO" "$DIR" || fail "could not clone $STRFRY_REPO"
  fi
  ( cd "$DIR" && git fetch --quiet origin && git checkout --quiet "$STRFRY_COMMIT" && git submodule update --init --quiet ) \
    || fail "could not check out strfry $STRFRY_COMMIT"
  say "building strfry $SHORT with $JOBS parallel jobs (several minutes; log: $PREFIX/src/strfry-build.log)"
  ( cd "$DIR" && make setup-golpe && make -j"$JOBS" ) > "$PREFIX/src/strfry-build.log" 2>&1 \
    || { tail -n 15 "$PREFIX/src/strfry-build.log" >&2
         fail "strfry build failed; install the build dependencies (see the top of install.sh), try --jobs 1 on machines with little memory, and see $PREFIX/src/strfry-build.log"; }
  cp "$DIR/strfry" "$PREFIX/bin/strfry.new"
fi
chmod 755 "$PREFIX/bin/strfry.new"
"$PREFIX/bin/strfry.new" --version 2>/dev/null | grep -q "g$SHORT" \
  || fail "strfry binary is not the pinned commit $SHORT (got: $("$PREFIX/bin/strfry.new" --version 2>&1 | head -n 3))"
mv "$PREFIX/bin/strfry.new" "$PREFIX/bin/strfry"

# --- nak ----------------------------------------------------------------------
eval "WANT=\${NAK_SHA256_${OS}_${ARCH}:-}"
if [ -n "$NAK_BIN" ]; then
  say "using provided nak: $NAK_BIN"
  cp "$NAK_BIN" "$PREFIX/bin/nak.new"
else
  [ -n "$WANT" ] || fail "no pinned nak checksum for $OS/$ARCH"
  URL="https://github.com/fiatjaf/nak/releases/download/$NAK_VERSION/nak-nodb-$NAK_VERSION-$OS-$ARCH"
  say "downloading nak $NAK_VERSION"
  if command -v curl >/dev/null; then curl -fsSL --retry 3 -o "$PREFIX/bin/nak.new" "$URL"
  elif command -v wget >/dev/null; then wget -q -O "$PREFIX/bin/nak.new" "$URL"
  else fail "curl or wget is required to download nak"; fi \
    || fail "could not download $URL"
  GOT="$(sha256 "$PREFIX/bin/nak.new")"
  [ "$GOT" = "$WANT" ] || { rm -f "$PREFIX/bin/nak.new"; fail "nak checksum mismatch (got $GOT, want $WANT)"; }
fi
chmod 755 "$PREFIX/bin/nak.new"
"$PREFIX/bin/nak.new" --version 2>/dev/null </dev/null | grep -q "$NAK_VERSION" \
  || fail "nak binary is not $NAK_VERSION"
mv "$PREFIX/bin/nak.new" "$PREFIX/bin/nak"

# --- OMI files ----------------------------------------------------------------
cp "$SRC/lib/omi_cli.py" "$SRC/lib/omi_validate.py" "$SRC/lib/omi-policy" "$PREFIX/lib/omi/"
chmod 755 "$PREFIX/lib/omi/omi-policy"
cp "$SRC/bin/omi" "$PREFIX/bin/omi"
chmod 755 "$PREFIX/bin/omi"
cp "$SRC/VERSIONS" "$SRC/README.md" "$PREFIX/share/omi/"
cp -R "$SRC/systemd" "$SRC/fixtures" "$PREFIX/share/omi/" 2>/dev/null || true
[ -f "$SRC/../LICENSE" ] && cp "$SRC/../LICENSE" "$PREFIX/share/omi/LICENSE"
[ -f "$SRC/LICENSE" ] && cp "$SRC/LICENSE" "$PREFIX/share/omi/LICENSE"
cat > "$PREFIX/share/omi/THIRD-PARTY.txt" <<EOF
strfry $STRFRY_COMMIT, GPL-3.0, source: $STRFRY_REPO (copy in src/strfry when built here)
nak $NAK_VERSION, Unlicense (public domain), source: https://github.com/fiatjaf/nak
OMI files: MIT, see LICENSE
EOF

if [ -n "$LINK_DIR" ]; then
  mkdir -p "$LINK_DIR"
  ln -sf "$PREFIX/bin/omi" "$LINK_DIR/omi"
  say "linked $LINK_DIR/omi"
fi

"$PREFIX/bin/omi" --version >/dev/null || fail "installed omi does not run"
say "installed OMI node tools in $PREFIX"
say "  strfry $("$PREFIX/bin/strfry" --version 2>/dev/null | awk '{print $2}'), nak $NAK_VERSION, $(python3 --version)"
say "next: $PREFIX/bin/omi init && $PREFIX/bin/omi start   (see $PREFIX/share/omi/README.md)"
