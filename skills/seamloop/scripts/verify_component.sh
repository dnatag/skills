#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "Usage: $0 <rust|go> <component>" >&2
  exit 2
fi

LANG="$1"
COMPONENT="$2"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[seamloop] 1/3 Checking Phase 2 file locks..."
python3 "${SCRIPT_DIR}/check_phase2_lock.py"

case "$LANG" in
  rust)
    echo "[seamloop] 2/3 Running Rust Scale 1 + Scale 2 tests for '${COMPONENT}'..."
    cargo test --test "${COMPONENT}_integration"
    cargo test "${COMPONENT}::"
    echo "[seamloop] 3/3 Running Rust structural gate (clippy)..."
    cargo clippy --all-targets -- -D warnings
    ;;
  go)
    echo "[seamloop] 2/3 Running Go Scale 1 + Scale 2 tests for '${COMPONENT}'..."
    go test -race "./internal/${COMPONENT}/..."
    echo "[seamloop] 3/3 Running Go structural gate (golangci-lint)..."
    golangci-lint run "./internal/${COMPONENT}/..."
    ;;
  *)
    echo "Unsupported language: ${LANG}. Expected 'rust' or 'go'." >&2
    exit 2
    ;;
esac

echo "[seamloop] Verification passed for ${LANG}/${COMPONENT}."
