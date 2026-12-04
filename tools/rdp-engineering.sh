#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
tool_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec /usr/bin/python3 -IB "$tool_dir/rdp-engineering.py" "$@"
