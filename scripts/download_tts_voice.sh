#!/usr/bin/env bash
# Download a Persian Piper voice (~63MB) from rhasspy/piper-voices on Hugging Face.
set -euo pipefail
VOICE="${1:-fa_IR-amir-medium}"
# Known Persian voices use path fa/fa_IR/<speaker>/medium
case "$VOICE" in
  fa_IR-amir-medium|fa_IR-reza_ibrahim-medium|fa_IR-ganji-medium|fa_IR-ganji_adabi-medium|fa_IR-gyro-medium)
    speaker="${VOICE#fa_IR-}"
    speaker="${speaker%-medium}"
    BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main/fa/fa_IR/${speaker}/medium"
    ;;
  en_US-lessac-medium)
    BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium"
    ;;
  *)
    echo "Unknown voice: $VOICE" >&2
    echo "Persian: fa_IR-amir-medium, fa_IR-reza_ibrahim-medium, fa_IR-ganji-medium, fa_IR-gyro-medium" >&2
    echo "English: en_US-lessac-medium" >&2
    exit 2
    ;;
esac
DEST="${PIPER_VOICES_DIR:-$HOME/.local/share/piper-voices}"
mkdir -p "$DEST"
for suffix in ".onnx" ".onnx.json"; do
  f="${VOICE}${suffix}"
  if [[ -s "$DEST/$f" ]]; then
    echo "Already present: $DEST/$f"
  else
    echo "Downloading $f ..."
    curl -fL --retry 2 -o "$DEST/$f.part" "$BASE/$f"
    mv "$DEST/$f.part" "$DEST/$f"
  fi
done
echo "Voice ready: $DEST/$VOICE.onnx"
