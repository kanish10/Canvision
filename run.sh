#!/bin/bash
# Launch CANVision with a clean environment, bypassing snap library conflicts.
# Run this instead of ./build/CANVision when using the VS Code (snap) terminal.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

exec env -i \
    HOME="$HOME" \
    USER="$USER" \
    DISPLAY="${DISPLAY:-:0}" \
    XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}" \
    XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp/runtime-$USER}" \
    PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
    "$SCRIPT_DIR/build/CANVision" "$@"
