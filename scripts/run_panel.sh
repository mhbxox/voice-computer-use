#!/usr/bin/env bash
# Panel launcher: put nvidia cuBLAS/cuDNN wheel libs on LD_LIBRARY_PATH for faster-whisper CUDA.
cd "$(dirname "$0")/.." || exit 1
export LD_LIBRARY_PATH="$PWD/.venv/lib/python3.12/site-packages/nvidia/cublas/lib:$PWD/.venv/lib/python3.12/site-packages/nvidia/cudnn/lib:${LD_LIBRARY_PATH:-}"
exec uv run voice-panel "$@"
