#!/usr/bin/env bash
#
# Launch the HealthMirror MCP server inside the sandbox-exec profile.
#
# This resolves your home directory and the repo location at runtime and passes
# them into sandbox.sb, so the sandbox works on any machine without editing
# absolute paths. Register THIS script as the MCP server command (see README).
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Resolve uv even when launched from a GUI client that doesn't inherit your
# shell PATH (a common "uv: command not found" cause).
UV_BIN="$(command -v uv || true)"
if [ -z "$UV_BIN" ]; then
  for candidate in /opt/homebrew/bin/uv /usr/local/bin/uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    [ -x "$candidate" ] && { UV_BIN="$candidate"; break; }
  done
fi
if [ -z "$UV_BIN" ]; then
  echo "run-sandboxed.sh: 'uv' not found on PATH or common locations. Install uv or edit this script." >&2
  exit 127
fi

exec sandbox-exec \
  -D HOME="$HOME" \
  -D PROJECT="$SCRIPT_DIR" \
  -f "$SCRIPT_DIR/sandbox.sb" \
  "$UV_BIN" run --directory "$SCRIPT_DIR" health-bridge-mcp
