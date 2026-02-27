#!/bin/bash
# cloud_setup.sh — installs project dependencies in Claude Code cloud environments.
# Only runs when CLAUDE_CODE_REMOTE=true (i.e. Anthropic-managed VM).
# Do NOT add secrets or API keys here — set those in the cloud environment's
# environment variable config at claude.ai/code.

set -e

if [ "$CLAUDE_CODE_REMOTE" != "true" ]; then
  exit 0
fi

echo "[cloud_setup] Installing project dependencies..."
pip install -e ".[dev]"
echo "[cloud_setup] Done."
