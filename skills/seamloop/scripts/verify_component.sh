#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat >&2 <<USAGE
Usage: $0 <rust|go> <component|package-path> [--base SHA] [--no-lint]

  rust: <component> is the module name (tests: <component>_integration).
  go:   a package path such as ./internal/checkout/order, or a bare name, which
        means ./internal/<name>.
  --base SHA  Also lock-check commits from SHA (the Phase 1 lock commit) to HEAD.
  --no-lint   Go only: when no golangci config or binary exists, run go vet
              instead. The fallback is printed; without this flag it fails.
USAGE
  exit 2
}

[[ $# -lt 2 ]] && usage

LANG="$1"
TARGET="$2"
shift 2
BASE=""
NO_LINT=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --base) [[ $# -lt 2 ]] && usage; BASE="$2"; shift 2 ;;
    --no-lint) NO_LINT=1; shift ;;
    *) usage ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[seamloop] 1/3 Checking Phase 2 file locks..."
LOCK_ARGS=()
[[ -n "$BASE" ]] && LOCK_ARGS+=(--base "$BASE")
python3 "${SCRIPT_DIR}/check_phase2_lock.py" ${LOCK_ARGS[@]+"${LOCK_ARGS[@]}"}

has_golangci_config() {
  local f
  for f in .golangci.yml .golangci.yaml .golangci.toml .golangci.json; do
    [[ -f "$f" ]] && return 0
  done
  return 1
}

case "$LANG" in
  rust)
    echo "[seamloop] 2/3 Running Rust Scale 1 + Scale 2 tests for '${TARGET}'..."
    cargo test --test "${TARGET}_integration"
    cargo test "${TARGET}::"
    echo "[seamloop] 3/3 Running Rust structural gate (clippy)..."
    cargo clippy --all-targets -- -D warnings
    ;;
  go)
    if [[ "$TARGET" == */* || "$TARGET" == .* ]]; then
      PKG="${TARGET%/}"
      PKG="${PKG%/...}"
    else
      PKG="./internal/${TARGET}"
    fi
    echo "[seamloop] 2/3 Running Go Scale 1 + Scale 2 tests for '${PKG}'..."
    go test -race "${PKG}/..."
    if has_golangci_config && command -v golangci-lint >/dev/null 2>&1; then
      echo "[seamloop] 3/3 Running Go structural gate (golangci-lint)..."
      golangci-lint run "${PKG}/..."
    elif [[ "$NO_LINT" -eq 1 ]]; then
      echo "[seamloop] 3/3 LINTER GATE FELL BACK: no golangci config or binary; running go vet (--no-lint)."
      go vet "${PKG}/..."
    else
      echo "[seamloop] 3/3 FAIL: golangci-lint gate unavailable (no .golangci.* config or no golangci-lint binary)." >&2
      echo "  Copy templates/go/.golangci.yml into the repo, or rerun with --no-lint to fall back to go vet." >&2
      exit 1
    fi
    ;;
  *)
    echo "Unsupported language: ${LANG}. Expected 'rust' or 'go'." >&2
    exit 2
    ;;
esac

echo "[seamloop] Verification passed for ${LANG}/${TARGET}."
