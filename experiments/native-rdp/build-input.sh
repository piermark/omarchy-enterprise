#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
build_dir=${1:?Provide a private build directory}
generated=()
for protocol in virtual-keyboard-unstable-v1 wlr-virtual-pointer-unstable-v1; do
    wayland-scanner client-header "$source_dir/protocols/$protocol.xml" "$build_dir/$protocol.h"
    wayland-scanner private-code "$source_dir/protocols/$protocol.xml" "$build_dir/$protocol.c"
    generated+=("$build_dir/$protocol.c")
done
read -r -a flags <<< "$(pkg-config --cflags --libs wayland-client xkbcommon)"
for source in input test_input; do
    cc -O2 -std=gnu11 -Wall -Wextra -Werror -I"$build_dir" "$source_dir/$source.c" \
        "${generated[@]}" -o "$build_dir/$source" "${flags[@]}"
done
timeout -k 2s 10s "$build_dir/test_input"
