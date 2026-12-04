#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build only from a locally fetched and verified upstream Git object.
set -euo pipefail
umask 077
export LC_ALL=C
export PATH=/usr/bin
unset LD_LIBRARY_PATH LD_PRELOAD LD_AUDIT PKG_CONFIG_PATH PKG_CONFIG_LIBDIR CMAKE_PREFIX_PATH
ulimit -c 0

if [[ $# != 1 || $EUID == 0 ]]; then
    printf 'Usage (unprivileged): bash %s /path/to/aquamarine-git-checkout\n' "$0" >&2
    exit 2
fi

experiment=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
upstream=$(realpath -e -- "$1")
revision=f31c47a1b9d300847d8fc3108ad959448103dfc1
soname=libaquamarine.so.14
system_library=/usr/lib/$soname
loader=/lib64/ld-linux-x86-64.so.2
hyprland=/usr/bin/Hyprland

for command in git cmake ninja c++ hyprwayland-scanner wayland-scanner pkg-config readelf nm tar; do
    command -v "$command" >/dev/null || { printf 'Missing build tool %s\n' "$command" >&2; exit 2; }
done
[[ $(git -C "$upstream" rev-parse --verify 'refs/tags/v0.15.1^{commit}') == "$revision" ]]
[[ $(pacman -Q aquamarine hyprland) == $'aquamarine 0.15.1-1\nhyprland 0.56.2-4' ]]
pkg-config --print-errors --exists 'libseat >= 0.8.0' 'libinput >= 1.26.0' \
    'hyprutils >= 0.8.0' wayland-client wayland-protocols wayland-scanner pixman-1 \
    libdrm gbm libudev libdisplay-info hwdata egl glesv2

work=$(mktemp -d /tmp/oe-aquamarine-private.XXXXXXXX)
printf 'Private build directory %s\n' "$work"
mkdir -- "$work/source"
git -C "$upstream" archive --format=tar "$revision" | tar -xf - -C "$work/source"
test "$(cat "$work/source/VERSION")" = 0.15.1
cmp -- "$work/source/LICENSE" "$experiment/AQUAMARINE-LICENSE"
patch_file=$experiment/aquamarine-v0.15.1-render-node.patch
git -C "$work/source" apply --check "$patch_file"
git -C "$work/source" apply "$patch_file"
printf 'AQUAMARINE_SOURCE_REVISION=%s\n' "$revision"
sha256sum -- "$patch_file"

cmake -S "$work/source" -B "$work/build" -G Ninja \
    -DCMAKE_BUILD_TYPE=RelWithDebInfo \
    -DCMAKE_INSTALL_PREFIX="$work/prefix" -DCMAKE_INSTALL_LIBDIR=lib \
    -DFETCHCONTENT_FULLY_DISCONNECTED=ON
cmake --build "$work/build" --target aquamarine --parallel 2
cmake --install "$work/build"
cp -- "$experiment/AQUAMARINE-LICENSE" "$work/prefix/AQUAMARINE-LICENSE"

private_library=$(realpath -e -- "$work/prefix/lib/$soname")
[[ $private_library == "$work/prefix/lib/"* ]]
for library in "$system_library" "$private_library"; do
    readelf -dW "$library" | awk -v name="[$soname]" '
        $2 == "(SONAME)" && $NF == name { present = 1 }
        END { exit !present }'
done
readelf -dW "$hyprland" | awk -v name="[$soname]" '
    $2 == "(NEEDED)" && $NF == name { present = 1 }
    END { exit !present }'

# Compare the packaged export names and symbol kinds, and check loader selection.
# This is a preflight check for the unchanged C++ layouts and virtual tables.
for variant in system private; do
    library=$system_library
    if [[ $variant == private ]]; then
        library=$private_library
    fi
    nm -D --defined-only --format=posix "$library" |
        awk '{ print $1, $2 }' | sort -u > "$work/$variant.exports"
done
comm -23 "$work/system.exports" "$work/private.exports" > "$work/missing.exports"
if [[ -s $work/missing.exports ]]; then
    printf 'Private build differs from packaged dynamic exports. Review %s\n' "$work/missing.exports" >&2
    exit 1
fi
"$loader" --library-path "$work/prefix/lib" --list "$hyprland" > "$work/loader.log"
awk -v name="$soname" -v path="$work/prefix/lib/$soname" '
    $1 == name && $2 == "=>" && $3 == path { present = 1 }
    END { exit !present }' "$work/loader.log"
printf 'SONAME_EXPORTS_AND_LOADER_PREFLIGHT=PASS\nPRIVATE_AQUAMARINE=%s\n' "$private_library"
