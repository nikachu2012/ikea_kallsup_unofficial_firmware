#!/usr/bin/env bash
# Build the KALLSUP yobikomi firmware image.
#
#   scripts/build.sh --dump DUMP --sound1 FILE --sound2 FILE [options]
#
#   --dump DUMP        1 MiB flash dump of the unit to be written (its boot area, chip key and
#                      Bluetooth/calibration data are kept as they are; see tools/pack.py)
#   --sound1 FILE      played after power-on (WAV, AIFF or MP3) -> tone/no4.mp3
#   --sound2 FILE      chosen by a long press of the Sound button -> tone/no2.mp3
#   --kbps N           MP3 bit rate of the two sounds (default 32)
#   --rate KHZ         their sample rate in kHz: 16, 22.05 or 24 (default 24)
#   --sdk DIR          use this checkout of the SDK repository instead of cloning it
#   --toolchain FILE   use this toolchain archive instead of downloading it
#   --out DIR          output directory (default build/out)
#
# Needs git, curl, tar, docker (runs linux/amd64 containers). Everything else runs in the container.
# Output: OUT/kallsup_yobikomi_dec.bin (decrypted, as flashing tools that encrypt take it) and
#         OUT/kallsup_yobikomi_raw.bin (encrypted with the unit's chip key, as it is in the flash).
#         Write only 0x2000-0xFDFFF of it.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
. "$root/sdk.lock"
build=$root/build
out=$build/out
dump= sound1= sound2= sdk= toolchain= kbps=32 rate=24
while (($#)); do
  case $1 in
    --dump) dump=$2; shift 2 ;;
    --sound1) sound1=$2; shift 2 ;;
    --sound2) sound2=$2; shift 2 ;;
    --kbps) kbps=$2; shift 2 ;;
    --rate) rate=$2; shift 2 ;;
    --sdk) sdk=$2; shift 2 ;;
    --toolchain) toolchain=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[[ -n $dump && -n $sound1 && -n $sound2 ]] || { sed -n '2,20p' "$0"; exit 2; }
for f in "$dump" "$sound1" "$sound2"; do [[ -f $f ]] || { echo "no such file: $f" >&2; exit 1; }; done
abspath() { (cd "$(dirname "$1")" && echo "$PWD/$(basename "$1")"); }
dump=$(abspath "$dump"); sound1=$(abspath "$sound1"); sound2=$(abspath "$sound2")
mkdir -p "$build" "$out"; out=$(cd "$out" && pwd)
sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }

echo "=== SDK $SDK_COMMIT ==="
if [[ -z $sdk ]]; then
  sdk=$build/sdk-src
  if [[ $(git -C "$sdk" rev-parse HEAD 2>/dev/null) != "$SDK_COMMIT" ]]; then
    rm -rf "$sdk"
    git init --quiet "$sdk"
    echo "fetching the pinned commit only (a few minutes)"
    git -C "$sdk" fetch --quiet --depth 1 "$SDK_REPO" "$SDK_COMMIT"
    git -C "$sdk" checkout --quiet FETCH_HEAD
  fi
fi
head=$(git -C "$sdk" rev-parse HEAD)
[[ $head == "$SDK_COMMIT" ]] || { echo "$sdk is at $head, not $SDK_COMMIT" >&2; exit 1; }
[[ -z $(git -C "$sdk" status --porcelain --untracked-files=no) ]] || { echo "$sdk has local changes" >&2; exit 1; }

echo "=== toolchain $TOOLCHAIN_NAME ==="
tc=$build/toolchain/$TOOLCHAIN_NAME
if [[ ! -x $tc/pi32v2/bin/clang ]]; then
  mkdir -p "$build/toolchain"
  if [[ -z $toolchain ]]; then
    toolchain=$build/toolchain/$TOOLCHAIN_NAME.tar.xz
    [[ -f $toolchain ]] || curl -fL -o "$toolchain" "$TOOLCHAIN_URL"
  fi
  got=$(sha256 "$toolchain")
  if [[ $got != "$TOOLCHAIN_SHA256" ]]; then
    echo "toolchain archive sha256 $got, expected $TOOLCHAIN_SHA256" >&2
    echo "(the download link may now give a newer version: get $TOOLCHAIN_NAME.tar.xz and pass --toolchain)" >&2
    exit 1
  fi
  tar -xJf "$toolchain" -C "$build/toolchain"
fi

echo "=== source tree ==="
work=$build/work
rm -rf "$work"
cp -R "$sdk/$SDK_SUBDIR" "$work"
patch -p1 --quiet -d "$work" < "$root/patches/0001-kallsup-yobikomi.patch"
mkdir -p "$work/apps/soundbox/task_manager/yobikomi"
cp "$root/src/yobikomi.c" "$work/apps/soundbox/task_manager/yobikomi/"

echo "=== container ==="
image=kallsup-yobikomi-build
docker build --quiet --platform linux/amd64 -t $image "$root/docker" >/dev/null
docker run --rm --platform linux/amd64 \
  -v "$tc":/opt/jieli:ro -v "$work":/w -v "$root":/src:ro -v "$out":/out \
  -v "$dump":/in/dump.bin:ro -v "$sound1":/in/sound1:ro -v "$sound2":/in/sound2:ro \
  -e KBPS="$kbps" -e RATE="$rate" \
  $image bash /src/scripts/in-container.sh
