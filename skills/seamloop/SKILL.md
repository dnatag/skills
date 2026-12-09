---
name: seamloop
version: 1.2.0
description: >
  Enforce component-level SRP seams, deterministic integration testing,
  witnessed locks with a Phase 2 test ratchet, Seam Escalation stop conditions,
  and Scale 3-to-Scale 2 LLM cassette refresh loops in Rust workspaces and Go
  repositories. Use when designing or refactoring a subcomponent, wrapping
  embedded LLM/agent logic behind Ports, setting up component integration
  harnesses, or running scoped evals. Do NOT use for one-line bug fixes,
  documentation edits, or standalone scripts.
---

# seamloop — Multi-Scale Agentic Verification

Operate inside a **4-scale verification pyramid** with closed feedback loops.
Treat `codebase-design` (deep modules, narrow seams, deletion test) as the
design baseline, and enforce execution mechanically through the phases below.

## The 4 Verification Scales

1. **Scale 1 — Pure Core:** Pure transforms, parsers, state machines. Verify
   with strict types plus property/fuzz tests (`proptest` in Rust; in Go,
   `go test -fuzz` or table tests, no extra dependency).
2. **Scale 2 — Subcomponent Seam (Primary AI Loop):** One SRP subcomponent
   wired to faked or replayed Ports (including `LlmProvider`, `ToolRunner`,
   `StateStore`). Verify in milliseconds with deterministic component
   integration tests and a structural gate (`clippy`; `golangci-lint`, or
   `go vet` plus a dependency-edge check).
3. **Scale 3 — Agentic Cluster & Live Evals:** 2–4 real components + one
   isolated live LLM call. Run only when prompts, models, or tool schemas
   change. Promote verified live traces down to Scale 2 cassettes
   (see `references/cassette-refresh.md`).
   No LLM? Scale 3 is the real external dependency (package manager, network
   service, OS tool); its recorded outputs are the cassettes.
4. **Scale 4 — System E2E:** Thin smoke suite (2–3 critical paths) run
   pre-merge or nightly. Never use Scale 4 as the inner coding loop.

---

## Operating Phases

Build **one vertical slice per run**: one path through Ports, core and adapter
that ends green. Do not lock a whole multi-component harness up front.

### Phase 1 — Slice Contract
1. Identify the single SRP responsibility below the crate (`src/<component>/`)
   or Go package (e.g. `internal/<component>/`).
2. Define minimal **Port traits/interfaces** (1–3 methods). Never leak concrete
   LLM SDK or HTTP client types across the seam.
   - **Rust:** Keep internals private; expose only the facade struct and Port
     traits via `pub(crate)` or `pub` on `mod.rs`.
   - **Go:** Define consumer-owned interfaces inside the component package.
3. Before any code, fix **only**:
   - **Effect authority:** for each effect Port, its allowed inputs, secrets
     and cancellation.
   - **The replay point:** where recorded output (cassettes) enters.
   - **Named security invariants** this slice touches.
   - **At most 3 skeleton Scale 2 cases**, red for the right reason.
4. **Gate size cap:** at most 3 Ports and about 10 cases per gate.
5. **Human gate (STOP) only for** external-consumer contracts, LLM Ports, and
   lock changes. Otherwise commit and continue. Record the commit SHA: it is
   `--base` for every Phase 2 run of this slice.

### Locks and Witnesses
Every lock names its **witness**: a consumer outside this commit, an effect,
or a security invariant. A lock with no witness is not a lock. Internal types
and private signatures stay changeable together with their callers.

**Decision rule — apply the first that matches:**

| Situation | Rule |
| :--- | :--- |
| External consumer | Provisional; frozen at release, behind a human gate. |
| Effect or nondeterminism | Fix authority and replay point now; lock behaviour once green. |
| Security invariant | A test in the first slice that touches it. |
| Already green at `--base` | Ratchet (Phase 2). |
| Unknown tool output | Record cassettes first, then write against them. |
| Otherwise | Let it emerge; no lock. |

### Phase 2 — Fast Autonomous Implementation (Scale 1 & Scale 2)
- **Ratchet, not file freeze:** every test that passed at `--base` must still
  exist and pass, and no line inside a locked test body may be removed or
  changed (adding lines is fine). Red tests and helpers stay free to change as
  long as locked tests still pass. Renaming an internal identifier a locked
  test uses: pass `--rename OLD=NEW` (visible in the run log).
- **Frozen globs** (any change fails): linter configs, cassettes, and each
  `--lock GLOB`. `ports.go` / `ports.rs` are frozen only when passed with
  `--lock`, and only with a witness.
- **Verification command (run on every iteration):**
  ```bash
  ./skills/seamloop/scripts/verify_component.sh <rust|go> <component|pkg-path> --base <slice-sha> [--edges FILE]
  ```
  This runs the target's tests at `<slice-sha>` in a temporary worktree
  (cached), runs them again in the working tree, enforces the ratchet, the
  frozen globs and the red budget, then the structural gate. For Go, pass a
  package path (e.g. `./internal/checkout/order`) when the component is not under
  `./internal/`. Without golangci, the gate is `go vet` plus
  `--edges FILE` (allowed module-internal imports, see
  `scripts/check_go_edges.py`); `--no-lint` drops the edge check and says so.
  Before merge add `--strict`: nothing merged is red.
- **Extract a seam only when:** the SRP smell or a contract mismatch fires
  (Hard Stop 2–3), a third copy of the same code appears, or a component gains
  a second reason to change. Check dependency edges on every run: Go via
  golangci `depguard` or `--edges FILE` (verify fails without one of them,
  unless `--no-lint`); Rust has no edge check yet, so review `use` lines.

### Run Budgets
- **Red cap:** a run adds no more new red cases than it turns green, and at
  most about 5 (`--max-new-red`). Nothing merged is red (`--strict`).
- **Gate size cap:** at most 3 Ports and about 10 cases per gate (Phase 1).

### Review Bar
A review finding **blocks** only for: wire meaning, a security property, a
contradiction, or a wrong citation. Everything else is acknowledged or goes to
a later slice's backlog. From round 2, raise only blocking findings.

### Phase 3 — Scoped Eval & Cassette Refresh (Scale 3)
- Triggered ONLY when prompts, model IDs, or agent tool schemas change.
- Run the component's isolated eval suite (`<component>/evals/`) against live
  models with deterministic assertions + rubric grading.
- On pass, follow `references/cassette-refresh.md` to sanitize and promote the
  new live traces into Scale 2 replay fixtures, then re-run Phase 2 verification.

---

## Hard Stop — Seam Escalation Protocol

**STOP immediately** and hand control back to the human if ANY of the following
occur during Phase 2:

1. **Third failed fix:** stop after the third consecutive failed attempt to
   pass the Scale 2 tests or the structural gate. Do not attempt a fourth.
2. **Contract mismatch:** Passing requires changing a witnessed lock (a locked
   test, a frozen glob), widening visibility, or importing a sibling component
   directly.
3. **SRP smell:** A single component integration test requires **more than 3
   faked Ports** or takes **longer than 100ms** (signals the component must be
   split before continuing). Adapters that own OS processes or sockets are
   tested against real stubs outside the 100ms Scale 2 budget; make their
   timeouts injectable so tests stay fast.

Emit this exact report and wait for human approval:

```markdown
### Seam Escalation
- **Blocked Seam:** `<file path and trait/interface>`
- **Trigger:** `<3 failed fixes | contract mismatch | >3 faked ports | >100ms>`
- **Witness:** `<consumer | effect | security invariant the lock protects>`
- **Root Cause:** `<1-2 concise sentences>`
- **Proposed Minimal Contract Diff:**
  ```diff
  ...
  ```
```

---

## Anti-Rationalization Rules (Non-Negotiable)

- Never weaken, skip, or rewrite a Scale 2 test assertion to make a build green.
- Never mock internal helper functions; fake only at Port boundaries.
- Never smuggle state via globals, `Box<dyn Any>`, or untyped `any` maps to
  avoid a Seam Escalation.
- Never bypass `clippy` or `golangci-lint` with `#[allow(...)]` or `//nolint`
  without explicit human sign-off.
