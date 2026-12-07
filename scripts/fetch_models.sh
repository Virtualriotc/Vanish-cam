#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MODELS_DIR="$ROOT_DIR/models"
mkdir -p "$MODELS_DIR"

sha256_file() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  elif command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"
  fi
}

fetch_and_verify() {
  local name="$1"
  local url="$2"
  local expected_sha="$3"
  local dest="$MODELS_DIR/$name"
  local tmp="${dest}.download"

  if [[ -f "$dest" ]]; then
    local existing_sha
    existing_sha="$(sha256_file "$dest")"
    if [[ "$existing_sha" == "$expected_sha" ]]; then
      echo "OK (verified): $name"
      return 0
    fi
  fi

  echo "Downloading $name..."
  curl -fL --connect-timeout 20 --max-time 120 -o "$tmp" "$url"
  local got_sha
  got_sha="$(sha256_file "$tmp")"
  if [[ "$got_sha" != "$expected_sha" ]]; then
    rm -f "$tmp"
    echo "ERROR: SHA-256 mismatch for $name (got $got_sha, expected $expected_sha)" >&2
    return 1
  fi
  mv "$tmp" "$dest"
  echo "Verified: $name"
}

fetch_and_verify \
  "hand_landmarker.task" \
  "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task" \
  "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"

fetch_and_verify \
  "pose_landmarker_lite.task" \
  "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task" \
  "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a"

fetch_and_verify \
  "selfie_segmenter_landscape.tflite" \
  "https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter_landscape/float16/latest/selfie_segmenter_landscape.tflite" \
  "490e9ea734313e0de10fa0cd9e3c6133e36ea4db2b7a49bde9ef019f72796b8e"

fetch_and_verify \
  "selfie_multiclass_256x256.tflite" \
  "https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite" \
  "c6748b1253a99067ef71f7e26ca71096cd449baefa8f101900ea23016507e0e0"
