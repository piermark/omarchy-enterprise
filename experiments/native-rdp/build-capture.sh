#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
build_dir=${1:?Provide a private build directory}
protocols=$(pkg-config --variable=pkgdatadir wayland-protocols)
for protocol in ext-foreign-toplevel-list ext-image-capture-source ext-image-copy-capture; do
    xml="$protocols/staging/$protocol/$protocol-v1.xml"
    wayland-scanner client-header "$xml" "$build_dir/$protocol.h"
    wayland-scanner private-code "$xml" "$build_dir/$protocol.c"
done
read -r -a flags <<< "$(pkg-config --cflags --libs wayland-client openssl)"
cc -O2 -std=gnu11 -Wall -Wextra -Werror -I"$build_dir" \
    "$source_dir/capture.c" "$build_dir/ext-image-capture-source.c" \
    "$build_dir/ext-image-copy-capture.c" "$build_dir/ext-foreign-toplevel-list.c" -o "$build_dir/capture" "${flags[@]}"
