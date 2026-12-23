#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat >&2 <<USAGE
Usage: $0 start
       $0 <rust|go|kotlin> <component|package-path> [options]

  start: record HEAD as this worktree's slice base. Run it once per slice, after
         committing the slice contract; later runs then need no --base.

  rust: <component> is the module name (tests: <component>::, <component>_integration).
  go:   a package path such as ./internal/checkout/order, or a bare name, which
        means ./internal/<name>.
  kotlin: a package prefix such as com.acme.checkout. Structure gate only: no
        test ratchet or linter runs for Kotlin yet.

Options:
  --base SHA        Slice lock commit (default: the one recorded by start). Frozen globs are checked from SHA..HEAD,
                    and tests that passed at SHA are ratcheted (must exist, pass,
                    and keep every line of their body). SHA must compile.
  --lock GLOB       Extra frozen glob, repeatable (e.g. a witnessed ports.go).
  --rename OLD=NEW  Identifier renamed in this run, repeatable; applied to
                    locked test bodies before comparing.
  --max-new-red N   Red budget cap (default 5).
  --strict          Pre-merge: zero red tests, every test red at SHA exists and
                    passes, and every declared component built.
                    Requires --base and --edges; --no-lint is refused.
  --edges FILE      Go and Kotlin: the seamloop map (feature structure + allowed
                    import edges, check_go_edges.py / check_kotlin_structure.py).
                    Default: ./.seamloop-edges. Frozen: only a human edits it.
  --no-lint         Go/Kotlin: without --edges, skip the map — refused under
                    --strict.
USAGE
  exit 2
}

BASE_REF="refs/worktree/seamloop-base"

if [[ $# -eq 1 && "$1" == "start" ]]; then
  git update-ref "$BASE_REF" HEAD
  echo "[seamloop] Slice base: $(git log -1 --format='%h %s' HEAD)"
  if [[ -n "$(git status --porcelain)" ]]; then
    echo "[seamloop] WARNING: uncommitted changes are not in the base. If they belong to the slice contract, commit them and run start again."
  fi
  exit 0
fi

[[ $# -lt 2 ]] && usage

LANG="$1"
TARGET="$2"
shift 2
LOCK_ARGS=()
EDGES=""
BASE=""
STRICT=0
NO_LINT=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --base)
      [[ $# -lt 2 ]] && usage; BASE="$2"; LOCK_ARGS+=("$1" "$2"); shift 2 ;;
    --lock|--rename|--max-new-red)
      [[ $# -lt 2 ]] && usage; LOCK_ARGS+=("$1" "$2"); shift 2 ;;
    --edges) [[ $# -lt 2 ]] && usage; EDGES="$2"; shift 2 ;;
    --strict) LOCK_ARGS+=("$1"); STRICT=1; shift ;;
    --no-lint) NO_LINT=1; shift ;;
    *) usage ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -z "$EDGES" && "$NO_LINT" -eq 0 && -f .seamloop-edges ]]; then
  EDGES=".seamloop-edges"
fi

if [[ -z "$BASE" ]] && BASE="$(git rev-parse --verify --quiet "$BASE_REF")"; then
  if ! git merge-base --is-ancestor "$BASE" HEAD; then
    echo "[seamloop] The recorded slice base ${BASE:0:12} is not in this branch's history. Run '$0 start' at the slice commit, or pass --base." >&2
    exit 2
  fi
  LOCK_ARGS+=(--base "$BASE")
  echo "[seamloop] Slice base: $(git log -1 --format='%h %s' "$BASE")"
fi

if [[ -z "$BASE" && "$LANG" != "kotlin" ]]; then
  echo "[seamloop] WARNING: no slice base, so no test is locked. Run '$0 start' at the slice commit."
fi

if [[ "$STRICT" -eq 1 && -z "$BASE" ]]; then
  echo "[seamloop] --strict needs a slice base: run '$0 start' at the slice commit, or pass --base." >&2
  exit 2
fi

case "$LANG" in
  rust) LOCK_TARGET="$TARGET" ;;
  kotlin) LOCK_TARGET="$TARGET" ;;
  go)
    if [[ "$TARGET" == */* || "$TARGET" == .* ]]; then
      LOCK_TARGET="${TARGET%/}"
      LOCK_TARGET="${LOCK_TARGET%/...}"
    else
      LOCK_TARGET="./internal/${TARGET}"
    fi
    ;;
  *) echo "Unsupported language: ${LANG}. Expected 'rust', 'go' or 'kotlin'." >&2; exit 2 ;;
esac

if [[ "$LANG" == "kotlin" ]]; then
  echo "[seamloop] 1/2 SKIPPED for Kotlin: no test ratchet yet (structure gate only)."
else
  echo "[seamloop] 1/2 Frozen globs (incl. the map), test ratchet and red budget..."
  [[ -n "$EDGES" ]] && LOCK_ARGS+=("--edges" "$EDGES")
  python3 "${SCRIPT_DIR}/check_phase2_lock.py" --lang "$LANG" --target "$LOCK_TARGET" \
    ${LOCK_ARGS[@]+"${LOCK_ARGS[@]}"}
fi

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
      echo "[seamloop] 2/2 Go structural gate (golangci-lint, then the map)..."
      golangci-lint run "${PKG}/..."
    else
      echo "[seamloop] 2/2 Go structural gate (no golangci: go vet, then the map)..."
      go vet "${PKG}/..."
    fi
    if [[ "$STRICT" -eq 1 && -z "$EDGES" ]]; then
      echo "[seamloop] 2/2 FAIL: --strict requires the map (--edges FILE); --no-lint cannot skip it." >&2
      exit 1
    fi
    if [[ -n "$EDGES" ]]; then
      MAP_ARGS=("$EDGES")
      if [[ "$STRICT" -eq 1 ]]; then MAP_ARGS+=(--strict); fi
      python3 "${SCRIPT_DIR}/check_go_edges.py" "$PKG" "${MAP_ARGS[@]}"
    elif [[ "$NO_LINT" -eq 1 ]]; then
      echo "[seamloop] 2/2 MAP SKIPPED: --no-lint; import edges and feature structure NOT checked."
    else
      echo "[seamloop] 2/2 FAIL: no map. Add .seamloop-edges here, or pass --edges FILE." >&2
      echo "  It holds the feature map (feature, component and effect lines) and the" >&2
      echo "  allowed import edges; see check_go_edges.py. --no-lint skips it and says so." >&2
      exit 1
    fi
    ;;
  kotlin)
    echo "[seamloop] 2/2 Kotlin structural gate (feature map only; tests and linters NOT run)..."
    if [[ "$STRICT" -eq 1 && -z "$EDGES" ]]; then
      echo "[seamloop] 2/2 FAIL: --strict requires the map (--edges FILE); --no-lint cannot skip it." >&2
      exit 1
    fi
    if [[ -n "$EDGES" ]]; then
      MAP_ARGS=("$EDGES")
      if [[ "$STRICT" -eq 1 ]]; then MAP_ARGS+=(--strict); fi
      python3 "${SCRIPT_DIR}/check_kotlin_structure.py" "$LOCK_TARGET" "${MAP_ARGS[@]}"
    elif [[ "$NO_LINT" -eq 1 ]]; then
      echo "[seamloop] 2/2 MAP SKIPPED: --no-lint; feature structure NOT checked."
    else
      echo "[seamloop] 2/2 FAIL: no map. Add .seamloop-edges here, or pass --edges FILE." >&2
      echo "  It holds the feature map (feature, component and effect lines) and the" >&2
      echo "  allowed import edges; see check_kotlin_structure.py." >&2
      exit 1
    fi
    ;;
esac

echo "[seamloop] Verification passed for ${LANG}/${TARGET}."
