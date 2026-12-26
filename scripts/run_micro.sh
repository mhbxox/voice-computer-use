#!/usr/bin/env bash
# Optional micro-agent (Minico via llama-server with GBNF grammar) on :8089.
# Core voice commands do NOT require this; set env vars if using the micro agent.
set -euo pipefail
LLAMA_SERVER="${VOICE_MICRO_LLAMA_SERVER:-$HOME/Documents/opencode/tools/llama-b13721/llama-server}"
MODEL="${VOICE_MICRO_MODEL:-$HOME/Documents/opencode/models/Minico-M1.1-Q4_K_M.gguf}"
PORT="${VOICE_MICRO_PORT:-8089}"
if [[ ! -x "$LLAMA_SERVER" || ! -f "$MODEL" ]]; then
  echo "Optional micro-agent files not found." >&2
  echo "Set VOICE_MICRO_LLAMA_SERVER and VOICE_MICRO_MODEL (see docs/SETUP.md)." >&2
  exit 1
fi
exec "$LLAMA_SERVER" -m "$MODEL" -ngl 99 -c 2048 --host 127.0.0.1 --port "$PORT" --jinja
