#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
if ! { [[ $# == 1 && $1 == --experimental-rdp ]] ||
       [[ $# == 2 && ( $1 == --build-desktop || $1 == --build-candidate ) && $2 == /* ]] ||
       [[ $# -ge 5 && $1 == --experimental-wayland-stream && $2 == /* &&
          $3 =~ ^[0-9a-f]{64}$ && $4 == --benchmark ]] ||
       [[ $# == 3 && ( $1 == --experimental-wayland-rdp || $1 == --experimental-wayland-stream ) && $2 == /* && $3 =~ ^[0-9a-f]{64}$ ]]; }; then
    printf '%s\n' 'Usage: bash experiments/native-rdp/run.sh --experimental-rdp' \
        '   or: bash experiments/native-rdp/run.sh --experimental-wayland-rdp /absolute/private/library SHA256' \
        '   or: bash experiments/native-rdp/run.sh --experimental-wayland-stream /absolute/private/library SHA256' \
        '   or: bash experiments/native-rdp/run.sh --build-desktop /absolute/private/empty/directory' \
        '   or: tools/rdp-engineering.sh --mode reference --qualify-candidate' \
        'Use benchmark.py to run and report sustained profiles.' >&2
    exit 2
fi
if [[ $EUID == 0 ]]; then
    printf '%s\n' 'Run the laboratory qualification as an unprivileged user.' >&2
    exit 2
fi
umask 077
export RUSTUP_AUTO_INSTALL=0
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
cd -- "$source_dir"
desktop=false
if [[ $1 == --build-desktop || $1 == --build-candidate ]]; then
    desktop=true
    output=$2
    /usr/bin/python3 -I - "$output" <<'PY'
import os
from pathlib import Path
import stat
import sys

path = Path(sys.argv[1])
state = path.lstat()
if (not stat.S_ISDIR(state.st_mode) or stat.S_IMODE(state.st_mode) != 0o700
        or state.st_uid != os.getuid() or any(path.iterdir())):
    sys.exit("Expected an owned empty directory with mode 0700.")
PY
fi
sha256sum --check --quiet SOURCE-SHA256SUMS
if [[ $1 != --experimental-rdp ]]; then
    (cd -- "$source_dir/../.." && sha256sum --check --quiet SOURCE-SHA256SUMS)
fi
for tool in rustc cargo git cc pkg-config bwrap; do
    if ! command -v "$tool" >/dev/null; then
        printf 'Required existing tool is unavailable: %s\n' "$tool" >&2
        exit 2
    fi
done
cargo_bin=$(command -v cargo)
rustc_bin=$(command -v rustc)
matches_toolchain() {
    [[ $("$rustc_bin" --version) == 'rustc 1.94.1 '* && $("$cargo_bin" --version) == 'cargo 1.94.1 '* ]]
}
if ! matches_toolchain && command -v rustup >/dev/null &&
        rustup which --toolchain 1.94.1 cargo >/dev/null 2>&1; then
    cargo_bin=$(rustup which --toolchain 1.94.1 cargo)
    rustc_bin=$(rustup which --toolchain 1.94.1 rustc)
fi
if ! matches_toolchain; then
    printf '%s\n' 'Select a pre-existing Rust and Cargo 1.94.1 toolchain on PATH.' >&2
    exit 2
fi
# Check namespace creation before dependency retrieval or compilation.
bwrap --unshare-user --disable-userns --unshare-pid --unshare-net --unshare-ipc --unshare-uts \
    --cap-drop ALL --die-with-parent --clearenv \
    --ro-bind /usr/lib /usr/lib --symlink usr/lib /lib --symlink usr/lib /lib64 \
    --ro-bind /usr/bin/true /usr/bin/true /usr/bin/true
if [[ $1 == --experimental-wayland-stream || $desktop == true ]]; then
    /usr/bin/python3 -I qualify.py --probe-stream-descriptor
fi
pkg-config --exact-version=3.32.2 freerdp3
pkg-config --exact-version=3.32.2 winpr3
build=$(mktemp -d /tmp/oe-native-rdp.XXXXXXXX)
trap '/usr/bin/python3 -I -c "import shutil, sys; shutil.rmtree(sys.argv[1])" "$build"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
read -r -a client_flags <<< "$(pkg-config --cflags --libs freerdp3 winpr3 openssl)"
cc -O2 -std=gnu11 -Wall -Wextra -Werror -Wno-deprecated-declarations "$source_dir/client.c" \
    -o "$build/client" "${client_flags[@]}"

extra=()
if [[ $1 == --experimental-wayland-stream || $desktop == true ]]; then
    bash "$source_dir/build-capture.sh" "$build"
    read -r -a capture_test_flags <<< "$(pkg-config --cflags --libs wayland-client openssl)"
    cc -O2 -std=gnu11 -Wall -Wextra -Werror -I"$build" "$source_dir/test_capture.c" \
        "$build"/ext-*.c -o "$build/test-capture" "${capture_test_flags[@]}"
    cc -O2 -std=gnu11 -Wall -Wextra -Werror -Wno-deprecated-declarations "$source_dir/test_client.c" \
        -o "$build/test-client" "${client_flags[@]}"
    "$build/test-capture"
    if ! "$build/test-client" >"$build/test-client.log" 2>&1; then
        head -c 8192 "$build/test-client.log" | sed 's/^/NATIVE_CLIENT_SELF_TEST: /' >&2
        exit 1
    fi
    extra=("$build/capture")
    printf '%s\n' 'CAPTURE_CLIENT_BUILD_STATUS=PASS'
fi
if [[ $desktop == true ]]; then
    bash "$source_dir/build-input.sh" "$build"
fi

pin=$(/usr/bin/python3 -I - "$source_dir/dependency-pins.json" "$1" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="ascii") as source:
    config = json.load(source)
name = "candidate" if sys.argv[2] == "--build-candidate" else config["default"]
selected = config["pins"][name]
print(config["repository"], selected["revision"], selected["lock_blob"],
      config["license_mit_blob"], config["license_apache_blob"], config["toolchain_blob"])
PY
)
read -r repository revision lock_blob license_mit license_apache toolchain_blob <<< "$pin"
printf 'IRONRDP_BUILD_REVISION=%s\n' "$revision"
git init --quiet "$build/IronRDP"
git -C "$build/IronRDP" fetch --no-tags --depth=1 "$repository" "$revision"
[[ $(git -C "$build/IronRDP" rev-parse 'FETCH_HEAD^{commit}') == "$revision" ]]
git -C "$build/IronRDP" -c advice.detachedHead=false checkout --quiet --detach "$revision"
cd -- "$build/IronRDP"
if [[ $(git hash-object Cargo.lock) != "$lock_blob" ||
      $(git hash-object LICENSE-MIT) != "$license_mit" ||
      $(git hash-object LICENSE-APACHE) != "$license_apache" ||
      $(git hash-object rust-toolchain.toml) != "$toolchain_blob" ]]; then
    printf '%s\n' 'IRONRDP_PROVENANCE_STATUS=FAIL' >&2
    exit 1
fi
printf '%s\n' 'IRONRDP_PROVENANCE_STATUS=PASS'
mkdir -p crates/ironrdp-server/examples
[[ ! -e crates/ironrdp-server/examples/oe-lab.rs ]]
cp -- "$source_dir/oe-lab.rs" crates/ironrdp-server/examples/oe-lab.rs
mkdir crates/ironrdp-server/examples/oe_lab_frame
cp -- "$source_dir/oe_lab_frame/mod.rs" crates/ironrdp-server/examples/oe_lab_frame/mod.rs
mkdir crates/ironrdp-server/examples/oe_desktop_input
cp -- "$source_dir/oe_desktop_input/mod.rs" crates/ironrdp-server/examples/oe_desktop_input/mod.rs
export CARGO_HOME="$build/cargo-home" CARGO_TARGET_DIR="$build/target" RUSTC="$rustc_bin"
cargo_profile=()
target_profile=debug
if [[ $# -ge 5 || $desktop == true ]]; then
    cargo_profile=(--release)
    target_profile=release
fi
"$cargo_bin" build "${cargo_profile[@]}" --locked -p ironrdp-server --example oe-lab --no-default-features --features helper
printf '%s\n' 'INTEGRATED_RUST_TESTS=START'
"$cargo_bin" test "${cargo_profile[@]}" --frozen -p ironrdp-server --example oe-lab --no-default-features --features helper
if [[ $1 == --build-candidate ]]; then
    printf '%s\n' 'CANDIDATE_CHECK=LICENSE_INVENTORY'
    "$cargo_bin" tree --frozen -p ironrdp-server --no-default-features --features helper \
        --edges normal,build --prefix none --format $'{p}\t{f}\t{l}\t{r}' >"$build/licenses.raw"
    # Cargo renders workspace packages with an absolute directory. Retain the package and
    # relative workspace path without putting private scratch paths into the review.
    /usr/bin/python3 -I - "$build/licenses.raw" "$build/license-closure.tsv" <<'PY'
from pathlib import Path
import sys

rows = Path(sys.argv[1]).read_text().replace(f" ({Path.cwd()}/", " (workspace/").splitlines()
if not rows or any(row.count("\t") != 3 for row in rows):
    sys.exit("Cargo did not produce the expected license inventory")
Path(sys.argv[2]).write_text("package\tfeatures\tlicense\trepository\n"
                            + "\n".join(sorted(set(row.removesuffix(" (*)") for row in rows))) + "\n")
PY
    printf '%s\n' 'CANDIDATE_CHECK=UPSTREAM_ACCEPTOR'
    upstream=(--release -p ironrdp-testsuite-core --test integration_tests_core)
    "$cargo_bin" test --locked "${upstream[@]}" --no-run
    "$cargo_bin" test --frozen "${upstream[@]}" server::acceptor:: -- --test-threads=1
    printf '%s\n' 'CANDIDATE_CHECK=SYNTHETIC_TRANSPORT'
    /usr/bin/python3 -I "$source_dir/qualify.py" --experimental-rdp \
        "$build/target/$target_profile/examples/oe-lab" "$build/client"
fi
git diff --exit-code -- Cargo.lock Cargo.toml crates/ironrdp-server/Cargo.toml
cd -- "$source_dir"
if [[ $desktop == true ]]; then
    sha256sum --check --quiet SOURCE-SHA256SUMS
    (cd -- "$source_dir/../.." && sha256sum --check --quiet SOURCE-SHA256SUMS)
    /usr/bin/python3 -I "$source_dir/desktop.py" stage-build "$output" \
        "$build/target/$target_profile/examples/oe-lab" "$build/capture" "$build/input"
    if [[ $1 == --build-candidate ]]; then
        cp -- "$build/license-closure.tsv" "$output/license-closure.tsv"
    fi
    printf '%s\n' 'DESKTOP_BUILD_STATUS=PASS'
    exit 0
fi
if [[ $# -ge 5 ]]; then
    printf '%s\n' 'BENCHMARK_BUILD_STATUS=PASS'
fi
/usr/bin/python3 -I qualify.py "$1" "$build/target/$target_profile/examples/oe-lab" "$build/client" "${extra[@]}" "${@:2}"
sha256sum --check --quiet SOURCE-SHA256SUMS
if [[ $1 != --experimental-rdp ]]; then
    (cd -- "$source_dir/../.." && sha256sum --check --quiet SOURCE-SHA256SUMS)
fi
printf '%s\n' 'SOURCE_INTEGRITY_STATUS=PASS'
