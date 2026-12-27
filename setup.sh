#!/bin/bash
# Usage: bash setup.sh WORKDIR. Downloads the free voice model and fonts (about 350 MB).
set -e
mkdir -p "$1"; cd "$1"
python3 -c "import kokoro_onnx, soundfile" 2>/dev/null || pip install --break-system-packages -q kokoro-onnx soundfile
python3 -c "import cv2" 2>/dev/null || pip install --break-system-packages -q opencv-python-headless
python3 -c "import playwright" 2>/dev/null || pip install --break-system-packages -q playwright
B=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
for f in kokoro-v1.0.onnx voices-v1.0.bin; do [ -s $f ] || { curl -sSLf -o $f.part $B/$f && mv $f.part $f; }; done
[ -d node_modules/@fontsource/mukta ] || npm i --silent @fontsource/baloo-2 @fontsource/mukta
echo ready
