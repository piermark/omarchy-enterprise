#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Called by the private compositor and its status bar.
set -euo pipefail
unset LD_LIBRARY_PATH LD_BIND_NOW AQ_TRACE AQ_EXPERIMENTAL_HEADLESS_RENDER_NODE \
    AQ_EXPERIMENTAL_HEADLESS_RENDER_NODE_PATH
case "${1-}" in
    terminal)
        exec /usr/bin/foot -c /lab/foot.ini -t xterm-256color -a oe-lab-desktop \
            -T 'Omarchy Enterprise | Independent Lab' -D /lab/home \
            /usr/bin/bash --noprofile --rcfile /lab/terminal.rc -i
        ;;
    editor)
        exec /usr/bin/foot -c /lab/foot.ini -t xterm-256color -a oe-lab-editor \
            -T 'Lab editor' -D /lab/home /usr/bin/nano --ignorercfiles /lab/home/notes.txt
        ;;
    *) exit 2 ;;
esac
