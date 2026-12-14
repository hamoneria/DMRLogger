#!/usr/bin/env bash
# Build the optional, separate mbelib-neo decoder. Inputs may also be supplied offline.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
archives=${NEO_ARCHIVES:-"$work"}
mkdir -p "$archives"
unpack() {
    local project=$1 revision=$2 checksum=$3 file="$archives/$1.tar.gz"
    if [[ ! -f "$file" ]]; then
        curl --fail --location --silent --show-error \
            "https://codeload.github.com/arancormonk/$project/tar.gz/$revision" -o "$work/download"
        mv "$work/download" "$file"
    fi
    echo "$checksum  $file" | sha256sum -c -
    mkdir "$work/$project"
    tar -xzf "$file" --strip-components=1 -C "$work/$project"
}
unpack mbelib-neo 2c67e24173963651e8e237c2032fa6c9714bbd9d 2433e5cea256ae57be4db24014f5da6e191cec03ae77b10683bffe14613f9e45
unpack pffft-neo fd97fd6368c3fbf392b27671140aee0c95d9f587 1bc556eba591b0d69c177e502c94eed0a9604c21fe5702d21e6c93726a6e4221
cmake -S "$work/mbelib-neo" -B "$work/build" -DCMAKE_BUILD_TYPE=Release \
    -DFETCHCONTENT_SOURCE_DIR_MBELIB_PFFFT="$work/pffft-neo"
cmake --build "$work/build" --target mbe-static --parallel "${JOBS:-2}"
"${CC:-cc}" -O2 -Wall -Wextra -DUSE_MBELIB_NEO -I"$work/mbelib-neo/include" \
    dmr_ambe33_to_wav.c "$work/build/libmbe-neo.a" -lm -o dmr_ambe33_to_wav_neo
