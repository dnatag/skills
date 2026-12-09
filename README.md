# seamloop

Multi-scale verification, closed-loop feedback, and mechanical architectural guardrails for AI-assisted **Rust** and **Go** development.

`seamloop` pairs cleanly with [`mattpocock/skills`](https://github.com/mattpocock/skills) (`codebase-design` and `improve-codebase-architecture`)—using deep-module seam design as the vocabulary while enforcing a 4-scale verification pyramid, one vertical slice per run, witnessed locks with a test ratchet, Seam Escalations, and cassette refreshes.

## Install

```bash
# 1. Recommended design & brownfield audit companions
npx skills add mattpocock/skills --skill codebase-design --skill improve-codebase-architecture

# 2. Install seamloop (it lives in the dnatag/skills repo)
npx skills add dnatag/skills --skill seamloop

# Global install, no prompts
npx skills add dnatag/skills --skill seamloop -g -y

# Update to the latest version
npx skills update seamloop
```

> `npx skills add dnatag/seamloop` fails with an authentication error: that repo does not exist.

`npx skills` installs from `main`. Earlier versions are kept as tags (`seamloop-v1.1.0`); to pin one, check out the tag and copy `skills/seamloop/` into your agent's skills folder.

**Requirements:** `git`, `python3` (3.10+), and `go` or `cargo`. Optional: `golangci-lint` for Go.

## The 4 Verification Scales

| Scale | Scope | Mechanism | Speed |
| :--- | :--- | :--- | :--- |
| **Scale 1: Pure Core** | Pure logic, parsers, state machines | Compiler types + `proptest` (Rust) / `go test -fuzz` or table tests (Go) | ms–sec |
| **Scale 2: Subcomponent Seam** | 1 SRP component + replayed cassettes | Deterministic integration tests + `clippy` / `depguard` or edge check + Phase 2 test ratchet | ms |
| **Scale 3: Agentic Cluster** | 2–4 real components + isolated live LLM, or the real external tool | Golden dataset + rubric grader + **Cassette Refresh** back to Scale 2 | sec–min |
| **Scale 4: System E2E** | Full workspace / binary | Thin smoke suite (2–3 critical paths) | min |

## How a Run Works

1. **Phase 1 — Slice contract.** Pick one vertical slice. Before code, fix only effect authority, the replay point, named security invariants and at most 3 skeleton cases (≤3 Ports, ~10 cases per gate). A human gate is needed only for external-consumer contracts, LLM Ports and lock changes. Commit; that SHA is the slice's `--base`.
2. **Phase 2 — Implement under the ratchet.** Run `verify_component.sh` on every iteration. Tests that passed at `--base` must keep existing, passing and keeping every line of their body; red tests and helpers stay free to change. A run may add no more new red tests than it turns green (max 5).
3. **Phase 3 — Cassette refresh**, only when prompts, models or tool schemas change.
4. **Hard stop** after the third failed fix, on a contract mismatch, or on an SRP smell: emit a Seam Escalation.

Every lock names its witness (an outside consumer, an effect, or a security invariant). See [`SKILL.md`](skills/seamloop/SKILL.md) for the decision rule and review bar.

## Verification

```bash
SL=path/to/skills/seamloop/scripts

# Go: package path (or a bare name for ./internal/<name>)
$SL/verify_component.sh go ./internal/checkout/order --base <slice-sha> --edges .seamloop-edges

# Rust: component (module) name
$SL/verify_component.sh rust order --base <slice-sha>

# Before merge: nothing red
$SL/verify_component.sh go ./internal/checkout/order --base <slice-sha> --edges .seamloop-edges --strict
```

| Option | Meaning |
| :--- | :--- |
| `--base SHA` | Slice commit. Frozen files are checked from `SHA..HEAD`; tests that passed at `SHA` are ratcheted. Base results are cached in `.git/seamloop/`. |
| `--lock GLOB` | Extra frozen glob (e.g. a witnessed `ports.go`). Linter configs and cassettes are always frozen. |
| `--rename OLD=NEW` | An identifier renamed this run; applied to locked test bodies before comparing. |
| `--max-new-red N` | Red budget cap (default 5). |
| `--strict` | Pre-merge: zero red tests. |
| `--edges FILE` | Go: allowed module-internal imports, one `<importer> <imported>` per line (`./` = module root, `/...` = subtree). Required when there is no golangci config. |
| `--no-lint` | Go without golangci: `go vet` only, edges not checked (printed). |

For a golangci gate, copy `templates/go/golangci.yml` to `.golangci.yml` at your repo root (stored without the dot so skill installers keep it).

## Repo Structure

```text
skills/            # github.com/dnatag/skills
├── LICENSE
├── README.md
└── skills/
    └── seamloop/
        ├── SKILL.md
        ├── references/
        │   └── cassette-refresh.md
        ├── scripts/
        │   ├── check_go_edges.py      # Go import allow-list
        │   ├── check_phase2_lock.py   # frozen globs + test ratchet + red budget
        │   └── verify_component.sh    # Phase 2 entry point
        └── templates/
            ├── go/
            │   └── golangci.yml       # copy to .golangci.yml
            └── rust/
                └── clippy.toml
```

## Changelog

- **1.2.0** — One vertical slice per run; witnessed locks and a decision rule; Phase 2 test ratchet replaces the file freeze; red budget, review bar, third-failure stop; Go edge check without golangci.
- **1.1.0** — Lock check covers commits (`--base`) and untracked files; Go package paths; non-LLM Scale 3; injectable timeouts. Tag: `seamloop-v1.1.0`.
