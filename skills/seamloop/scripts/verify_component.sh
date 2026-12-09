#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat >&2 <<USAGE
Usage: $0 <rust|go> <component|package-path> [options]

  rust: <component> is the module name (tests: <component>::, <component>_integration).
  go:   a package path such as ./internal/checkout/order, or a bare name, which
        means ./internal/<name>.

Options:
  --base SHA        Slice lock commit. Frozen globs are checked from SHA..HEAD,
                    and tests that passed at SHA are ratcheted (must exist, pass,
                    and keep every line of their body).
  --lock GLOB       Extra frozen glob, repeatable (e.g. a witnessed ports.go).
  --rename OLD=NEW  Identifier renamed in this run, repeatable; applied to
                    locked test bodies before comparing.
  --max-new-red N   Red budget cap (default 5).
  --strict          Pre-merge: zero red tests.
  --edges FILE      Go: allowed module-internal import edges (check_go_edges.py).
  --no-lint         Go, no golangci config: go vet only, edges NOT checked.
USAGE
  exit 2
}

[[ $# -lt 2 ]] && usage

LANG="$1"
TARGET="$2"
shift 2
LOCK_ARGS=()
EDGES=""
NO_LINT=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --base|--lock|--rename|--max-new-red)
      [[ $# -lt 2 ]] && usage; LOCK_ARGS+=("$1" "$2"); shift 2 ;;
    --strict) LOCK_ARGS+=("$1"); shift ;;
    --edges) [[ $# -lt 2 ]] && usage; EDGES="$2"; shift 2 ;;
    --no-lint) NO_LINT=1; shift ;;
    *) usage ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

case "$LANG" in
  rust) LOCK_TARGET="$TARGET" ;;
  go)
    if [[ "$TARGET" == */* || "$TARGET" == .* ]]; then
      LOCK_TARGET="${TARGET%/}"
      LOCK_TARGET="${LOCK_TARGET%/...}"
    else
      LOCK_TARGET="./internal/${TARGET}"
    fi
    ;;
  *) echo "Unsupported language: ${LANG}. Expected 'rust' or 'go'." >&2; exit 2 ;;
esac

echo "[seamloop] 1/2 Frozen globs, test ratchet and red budget (Scale 1 + Scale 2 tests)..."
python3 "${SCRIPT_DIR}/check_phase2_lock.py" --lang "$LANG" --target "$LOCK_TARGET" \
  ${LOCK_ARGS[@]+"${LOCK_ARGS[@]}"}

has_golangci_config() {
  local f
  for f in .golangci.yml .golangci.yaml .golangci.toml .golangci.json; do
    [[ -f "$f" ]] && return 0
  done
  return 1
}

case "$LANG" in
  rust)
    echo "[seamloop] 2/2 Rust structural gate (clippy)..."
    cargo clippy --all-targets -- -D warnings
    ;;
  go)
    PKG="$LOCK_TARGET"
    if has_golangci_config && command -v golangci-lint >/dev/null 2>&1; then
      echo "[seamloop] 2/2 Go structural gate (golangci-lint)..."
      golangci-lint run "${PKG}/..."
      [[ -n "$EDGES" ]] && python3 "${SCRIPT_DIR}/check_go_edges.py" "$PKG" "$EDGES"
    elif [[ -n "$EDGES" ]]; then
      echo "[seamloop] 2/2 Go structural gate (no golangci): go vet + dependency edges..."
      go vet "${PKG}/..."
      python3 "${SCRIPT_DIR}/check_go_edges.py" "$PKG" "$EDGES"
    elif [[ "$NO_LINT" -eq 1 ]]; then
      echo "[seamloop] 2/2 LINTER GATE FELL BACK: go vet only; dependency edges NOT checked (--no-lint)."
      go vet "${PKG}/..."
    else
      echo "[seamloop] 2/2 FAIL: no Go structural gate (no .golangci.* config or binary, and no --edges FILE)." >&2
      echo "  Pass --edges FILE (allowed import edges; see check_go_edges.py), or copy the" >&2
      echo "  skill's templates/go/golangci.yml to .golangci.yml at the repo root." >&2
      echo "  --no-lint runs go vet alone and skips the edge check." >&2
      exit 1
    fi
    ;;
esac

echo "[seamloop] Verification passed for ${LANG}/${TARGET}."
