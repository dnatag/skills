# seamloop

Multi-scale verification, closed-loop feedback, and mechanical architectural guardrails for AI-assisted **Rust** and **Go** development. A new feature is mapped into components first, one package each; the map is enforced in Go and Kotlin.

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

`npx skills` installs from `main`; to pin an older version, check out its commit and copy `skills/seamloop/` into your agent's skills folder.

**Requirements:** `git`, `python3` (3.10+), and `go` or `cargo`. Optional: `golangci-lint` for Go. The Kotlin map gate needs no toolchain. Go tests run with `-race` (needs cgo and a C toolchain on some platforms).

## The 4 Verification Scales

| Scale | Scope | Mechanism | Speed |
| :--- | :--- | :--- | :--- |
| **Scale 1: Pure Core** | Pure logic, parsers, state machines | Compiler types + `proptest` (Rust) / `go test -fuzz` or table tests (Go) | ms–sec |
| **Scale 2: Subcomponent Seam** | 1 SRP component + replayed cassettes | Deterministic integration tests + `clippy` / `depguard` or edge check + Phase 2 test ratchet | ms |
| **Scale 3: Agentic Cluster** | 2–4 real components + isolated live LLM, or the real external tool | Golden dataset + rubric grader + **Cassette Refresh** back to Scale 2 | sec–min |
| **Scale 4: System E2E** | Full workspace / binary | Thin smoke suite (2–3 critical paths) | min |

## How a Run Works

1. **Phase 0 — Feature map.** A feature is a cluster of components; a flat list of files in one package is not structure. Split it into `core`, `adapter`, `facade` (and a `wire` composition root), one package each under one root, and write the map. Order: cores, facade, adapters, wiring. No test is written up front. The map is human-owned and frozen: the agent proposes; you edit it between slices, never under a running slice. Changing a Port that is already committed is likewise a human decision, proposed in a Seam Escalation.
2. **Phase 1 — Slice contract.** Pick the next component as one vertical slice. Before code, fix only effect authority, the replay point, named security invariants and at most 3 skeleton cases (≤3 Ports, ~10 cases per gate). A human gate is needed only for external-consumer contracts, LLM Ports, lock changes, map changes, and changes to an already committed Port; new Ports for the slice need none. Commit, then run `verify_component.sh start` to record the slice's base.
3. **Phase 2 — Implement under the ratchet.** Run `verify_component.sh` on every iteration. Tests that passed at `--base` must keep existing, passing and keeping every line of their body; red tests and helpers stay free to change. A run may add no more new red tests than it turns green (max 5, measured against the slice baseline; a skipped test that starts failing counts as new red).
4. **Phase 3 — Cassette refresh**, only when prompts, models or tool schemas change.
5. **Hard stop** after the third failed fix, on a contract mismatch, or on an SRP smell: emit a Seam Escalation.

Every lock names its witness (an outside consumer, an effect, or a security invariant). See [`SKILL.md`](skills/seamloop/SKILL.md) for the decision rule and review bar.

## Verification

```bash
SL=path/to/skills/seamloop/scripts/verify_component.sh

$SL start                                  # once per slice, after committing its contract
$SL go ./internal/checkout/order           # every iteration (a bare name means ./internal/<name>)
$SL go ./internal/checkout/order --strict  # before merging the slice
$SL go ./internal/checkout --strict        # when the whole feature is built

$SL rust order                             # module name
$SL kotlin com.acme.checkout               # package prefix; structure only, no Gradle gate yet
```

Run it from the module root. The map is read from `./.seamloop-edges`.

| Option | Meaning |
| :--- | :--- |
| `--base SHA` | Slice commit; defaults to the one `start` recorded for this worktree. Frozen files are checked from `SHA..HEAD`; tests that passed at `SHA` are ratcheted. `SHA` must compile. Base results are cached in `.git/seamloop/`. |
| `--lock GLOB` | Extra frozen glob (e.g. a witnessed `ports.go`). Linter configs and cassettes are always frozen. |
| `--rename OLD=NEW` | An identifier renamed this run; applied to locked test bodies before comparing. |
| `--max-new-red N` | Red budget cap (default 5). |
| `--strict` | Pre-merge: zero red tests, every test red at `SHA` exists and passes, at least one executed passing test, and every declared component under the target has code. Requires a slice base and the map; refuses `--no-lint`. |
| `--edges FILE` | Go and Kotlin: the feature map (`feature`, `component` and `effect` lines) plus the allowed imports, one `<importer> <imported>` per line (Go: `./` = module root; Kotlin: package names; `/...` = subtree). Defaults to `./.seamloop-edges`; frozen — only a human edits it. |
| `--no-lint` | Go/Kotlin: without `--edges`, skip the map; edges and structure not checked (printed). Refused under `--strict`. |

## Feature Map

A new feature is a cluster of components, one package each. The map is `.seamloop-edges` (or `--edges FILE`); the gate fails without it. Several features may share one root (a flat `internal/`); each declares its own components. The map is human-owned: the agent drafts and proposes; only you edit it. The same goes for changing a committed Port.

```text
feature checkout ./internal/checkout              # a feature and its root
component ./internal/checkout/cart     core       # decisions, parsers, state machines
component ./internal/checkout/payments adapter    # owns one effect
component ./internal/checkout/order    facade     # composes cores through Ports it owns
effect github.com/openai/openai-go               # only adapters may import this

./internal/checkout/order ./internal/checkout/cart   # allowed import edge: importer imported
./internal/checkout/payments/... ./internal/checkout/order
```

In Kotlin the same map uses package names; test source sets (`src/test`, `src/androidTest`, `*Test.kt`) are ignored:

```text
feature checkout com.acme.checkout
component com.acme.checkout.cart     core
component com.acme.checkout.payments adapter
component com.acme.checkout.order    facade

com.acme.checkout.order com.acme.checkout.cart
com.acme.checkout.payments/... com.acme.checkout.order
```

| Kind | May import | Port interfaces |
| :--- | :--- | :--- |
| `core` | no effect, no adapter, no facade | at most 3 |
| `facade` | no effect, no adapter | at most 3 |
| `adapter` | anything on an allowed edge | |
| `wire` | anything on an allowed edge | |

The gate (`check_go_edges.py` for Go, `check_kotlin_structure.py` for Kotlin) fails when the target is under no feature; when a package with code under a feature root is not a declared component; when a feature has no `core` or `facade`; when a `core` or `facade` imports an effect (`os`, `net/http`, `database/sql`, `java.io`, an `effect` line), an `adapter` or a `wire`, or a `core` imports a `facade`; when a `core` or `facade` has more than 3 interfaces; or when an import is not an allowed edge.

One package per component applies in any language; Go and Kotlin have the mechanical check.

Optional: copy `templates/go/golangci.yml` to `.golangci.yml` at your repo root to add `golangci-lint` to the gate (stored without the dot so skill installers keep it). Without the binary installed, the gate falls back to `go vet` and skips the complexity caps.

## Repo Structure

```text
skills/            # github.com/dnatag/skills
├── LICENSE
├── README.md
├── .github/workflows/test.yml
├── tests/
│   ├── test_seamloop_e2e.py           # a whole feature, slice by slice
│   └── test_seamloop_gate.py          # one rule per test
└── skills/
    └── seamloop/
        ├── SKILL.md
        ├── references/
        │   └── cassette-refresh.md
        ├── scripts/
        │   ├── check_go_edges.py      # Go feature map: structure + import edges
        │   ├── check_kotlin_structure.py  # Kotlin feature map: structure + import edges
        │   ├── check_phase2_lock.py   # frozen globs + test ratchet + red budget
        │   └── verify_component.sh    # Phase 2 entry point
        └── templates/
            ├── go/
            │   └── golangci.yml       # copy to .golangci.yml
            └── rust/
                └── clippy.toml
```

## Tests

```bash
python3 -m unittest discover -s tests -v    # needs git; Go and Rust cases skip without go / cargo
```

Both files run `verify_component.sh` against throwaway repos. `test_seamloop_gate.py` checks one rule per test; `test_seamloop_e2e.py` builds a whole feature slice by slice from an installed copy of the skill, using the maps printed in the docs. CI runs both on Linux and macOS; run them before changing a script. Set `SEAMLOOP_SCRIPTS=<dir>` to run it against another copy of the scripts.

## Changelog

- **1.5.0** — The slice's spec can no longer disappear. A `--base` that does not compile, or whose Go tests were cut short by a panic, now fails instead of locking nothing: commit stubs that compile. Under `--strict` every test that was red at `--base` must still exist and pass; a rewritten one is printed for review. Shorter commands: `start` records the slice base and `.seamloop-edges` is found by default, so an iteration is `verify_component.sh go <pkg>`. `--strict` on one component no longer needs the rest of the feature built. `SKILL.md` opens with the loop and builds the facade before its adapters. New Ports for a slice need no approval; changing a committed one still does. End-to-end tests and CI added; they found that compile errors were hidden on Go 1.23 and older, now fixed.
- **1.4.2** — Gate fixes, with a regression suite. Rust: the base and the working tree no longer share a cargo target dir (broken code could pass by running the base's binaries), and `#[should_panic]` tests are ratcheted. Go: an ordinary red test is no longer reported as a crashed harness, so the red budget works again. The map is frozen however `--edges` spells its path, and an untracked map warns. Moving a frozen file away counts as a change. Base results are re-cached; an old `.git/seamloop/cargo-target` can be deleted.
- **1.4.1** — Review hardening (from a codex audit): verification fails closed — a package that exits nonzero with passing tests (crashed `TestMain`), a cargo run with no reported failure, and skipped-only targets under `--strict` all fail now. `--strict` requires `--base`, refuses `--no-lint`, and needs at least one executed passing test. The map is frozen on every run: only a human edits it, between slices; a changed map fails with instructions. Skipped→failing tests now count against the red budget. `--rename` validates identifiers and is printed. go.work: the gate refuses a target spanning modules and surfaces `go list` load errors. Docs state the heuristic limits (line ratchet, effect deny-list, Port counting, Kotlin advisory scan) and fix the sibling-import and bootstrap contradictions.
- **1.4.0** — The map gate also runs for Kotlin (`verify_component.sh kotlin com.acme.checkout --edges <map>`, `check_kotlin_structure.py`): same laws, package names in the map, test source sets ignored, no toolchain needed. It checks structure only; no Gradle test gate yet. Map and Port/interface changes require a human — the agent proposes them in a Seam Escalation. `seamloop-v1.1.0` tag dropped.
- **1.3.0** — Phase 0 feature map: a new feature is a cluster of one-package components, written as a map the Go gate reads on every run (`feature`, `component` and `effect` lines). It fails on an unmapped target, an undeclared package, a feature without a core, an effect or adapter inside a core or facade, and more than 3 Ports. `--strict` also requires every declared component to exist. golangci is optional.
- **1.2.0** — One vertical slice per run; witnessed locks and a decision rule; Phase 2 test ratchet replaces the file freeze; red budget, review bar, third-failure stop; Go edge check without golangci.
- **1.1.0** — Lock check covers commits (`--base`) and untracked files; Go package paths; non-LLM Scale 3; injectable timeouts.
