---
name: seamloop
version: 1.5.0
description: >
  Map a new feature into components with seams, one package per component,
  then enforce component-level SRP with deterministic integration testing,
  witnessed locks and a Phase 2 test ratchet, Seam Escalation stop conditions,
  and Scale 3-to-Scale 2 LLM cassette refresh loops. The structure rule holds
  in any language (Go, Kotlin, Rust); the map gate runs in Go and Kotlin, and
  Rust gets the test ratchet.
  Use when building a new feature, designing or refactoring a subcomponent,
  wrapping embedded LLM/agent logic behind Ports, setting up component
  integration harnesses, or running scoped evals. Do NOT use for one-line bug
  fixes, documentation edits, or standalone scripts.
---

# seamloop — Multi-Scale Agentic Verification

Operate inside a **4-scale verification pyramid** with closed feedback loops.
Treat `codebase-design` (deep modules, narrow seams, deletion test) as the
design baseline, and enforce execution mechanically through the phases below.

## The Loop

`SL` is `scripts/verify_component.sh` in this skill's own directory. Run it from
the Go module root, Cargo workspace root, or Kotlin project root.

1. **Map** — draft `.seamloop-edges`; the human edits and commits it (Phase 0).
2. **Contract** — next component: Ports, stubs, at most 3 red cases. Commit,
   then `$SL start` (Phase 1).
3. **Build** — run `$SL go ./internal/checkout/cart` after each change until
   green (Phase 2). `rust cart` and `kotlin com.acme.checkout.cart` work alike.
4. **Finish** — the same command with `--strict`, commit, back to step 2. When
   every component is built, run `--strict` once on the feature root.

The human is needed for three things only: the map, a Seam Escalation, and the
gates in Phase 1 step 5. Otherwise keep going, and report in one or two lines
per slice: component, tests green, anything the gate printed as a warning.

---

## The 4 Verification Scales

1. **Scale 1 — Pure Core:** Pure transforms, parsers, state machines. Verify
   with strict types plus property/fuzz tests (`proptest` in Rust; in Go,
   `go test -fuzz` or table tests, no extra dependency).
2. **Scale 2 — Subcomponent Seam (Primary AI Loop):** One SRP subcomponent
   wired to faked or replayed Ports (including `LlmProvider`, `ToolRunner`,
   `StateStore`). Verify in milliseconds with deterministic component
   integration tests and a structural gate (`clippy`; in Go `go vet` or
   `golangci-lint`, plus the feature map; in Kotlin the feature map).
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

A **feature** is a cluster of components; a **slice** is one of them. Map the
cluster first (Phase 0), then build **one component per run** and end it green.
The map is not a harness — no test is written before its own slice — but it is
frozen: only a human edits it, between slices, and the gate fails if it moves
under a running slice.

### Phase 0 — Feature Map
Run once per new feature, before the first slice. For an existing feature, the
same map records the components it has today and the ones to split out.

**A flat list of files is not structure.** `ports.go`, `core.go`, `runner.go`
and `store.go` in one package, or a dozen `.kt` files in one Kotlin package,
is still one component holding every responsibility.

1. **Split by responsibility.** Name each component and the one thing it owns:
   - **core**: decisions, parsers, state machines. Imports no effect (anything
     that reaches outside the process: files, processes, sockets, storage, a
     remote API). The effect deny-list is a heuristic — clocks, logging and
     in-memory streams are not caught; anything questionable goes behind a Port.
   - **adapter**: one effect (process, socket, store, LLM SDK).
   - **facade**: composes cores through Ports it owns; the feature's small
     interface to the app.
   - **wire**: the composition root. Builds adapters and injects them; no
     decisions of its own.
2. **One package per component.** A new feature that touches an effect is at
   least a core and an adapter, and an adapter never shares a package with the
   component that consumes it. Put the components side by side under one
   root, in the repo's layout: `internal/<feature>/{...}` or
   `src/main/kotlin/com/acme/<feature>/{...}`. In
   Rust, one module per component (`src/<component>/`).
3. **Draft the map**: the agent proposes it; the human edits and commits it
   as `.seamloop-edges` (or any file passed as `--edges FILE`).
   ```text
   feature checkout ./internal/checkout
   component ./internal/checkout/cart     core
   component ./internal/checkout/payments adapter
   component ./internal/checkout/order    facade
   effect github.com/openai/openai-go       # only adapters may import it

   ./internal/checkout/order ./internal/checkout/cart    # allowed import edges
   ./internal/checkout/payments/... ./internal/checkout/order
   ```

   In Kotlin the same map uses package names:
   ```text
   feature checkout com.acme.checkout
   component com.acme.checkout.cart     core
   component com.acme.checkout.payments adapter
   component com.acme.checkout.order    facade
   ```
4. **Order the slices**: cores, then the facade (tested on faked Ports), then
   the adapters that implement those Ports, then wiring. Each is its own
   Phase 1–2 run with its own base.

**The gate reads the map** on every Go and Kotlin run, and fails on:
- a target or a package with code that the map does not declare;
- a feature with no `core` or `facade`;
- a `core` or `facade` that imports an effect, an `adapter` or a `wire`, or has
  more than 3 Port interfaces; a `core` that imports a `facade`;
- an import edge the map does not allow.

Limits to state when they apply: Kotlin gets this structure check only (no
tests, no map freeze), and Rust gets no map check, so read the map against the
tree yourself. The scanners are heuristics and the gate is a floor, not taste: a
huge facade with 3 Ports still passes. Judge the split on the map diff.

### Phase 1 — Slice Contract
1. Pick the next component from the feature map and name its single SRP
   responsibility. One slice is one package (Go, Kotlin) or module (Rust).
2. Define minimal **Port traits/interfaces** (1–3 methods). Never leak concrete
   LLM SDK or HTTP client types across the seam.
   - **Rust:** Keep internals private; expose only the facade struct and Port
     traits via `pub(crate)` or `pub` on `mod.rs`.
   - **Go:** Define consumer-owned interfaces inside the component package, so
     it never imports an adapter.
3. Before any code, fix **only**:
   - **Effect authority:** for each effect Port, its allowed inputs, secrets
     and cancellation.
   - **The replay point:** where recorded output (cassettes) enters.
   - **Named security invariants** this slice touches.
   - **At most 3 skeleton Scale 2 cases**, red for the right reason: they
     compile against stubs and fail on an assertion. Go stubs return zero
     values — a panic stops the package's other tests. The gate rejects a
     `--base` that does not compile or whose tests did not all run.
4. **Gate size cap:** at most 3 Ports and about 10 cases per gate.
5. **Human gate (STOP) only for** external-consumer contracts, LLM Ports, lock
   changes, map changes, and changes to a Port an earlier slice committed. New
   Ports for this slice need no approval. Otherwise commit and
   continue. Run `$SL start` on that commit: it is the base (`--base`) for
   every Phase 2 run of this slice.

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
  long as locked tests still pass, but a test red at `--base` must exist under
  the same name and pass by `--strict`; the gate prints any whose body was
  rewritten, and the agent reports those to the human. Renaming an internal identifier a locked
  test uses: pass `--rename OLD=NEW` (identifiers only, printed in the run
  log). The body check is a line-based heuristic: keep locked tests in normal
  multi-line form — one-line bodies, generated tests and helper refactors
  cannot be protected, so restructure around them, not under them.
- **Frozen globs** (any change fails): the map (`--edges FILE` — only a human
  edits it, between slices), linter configs, cassettes, and each `--lock
  GLOB`. `ports.go` / `ports.rs` are frozen only when passed with `--lock`,
  and only with a witness.
- **Every iteration:** `$SL <go|rust|kotlin> <target>`. It checks the frozen
  globs, the ratchet and the red budget against the slice base, then runs the
  linter and the map. A failure prints what to do next; follow it.
- **Before merge:** add `--strict`. Nothing is red, no skeleton case was
  dropped, and every component under the target has code. `--no-lint` skips the
  map and is refused here.
- **Extract a seam only when:** the SRP smell or a contract mismatch fires
  (Hard Stop 2–3), a third copy of the same code appears, or a component gains
  a second reason to change. A new seam is a new component on the map, in its
  own package — proposed in a Seam Escalation and applied by the human; the
  agent never edits the map.

### Run Budgets
- **Red cap:** a run adds no more new red cases than it turns green, and at
  most about 5 (`--max-new-red`). Nothing merged is red (`--strict`).
- **Gate size cap:** at most 3 Ports and about 10 cases per gate (Phase 1).
  In Go the map counts the Port interfaces of a `core` or `facade`
  (declarations, not injected dependencies — a 50-method interface is still
  one).
- **Agent obligations, not gate failures:** the 3-failed-fix stop, the ~10
  cases per gate and the 100 ms budget are tracked and reported by the agent,
  surfaced in reviews.

### Review Bar
A review finding **blocks** only for: a correctness bug, wire meaning, a
security property, a contradiction, or a wrong citation. Everything else is
acknowledged or goes to a later slice's backlog. From round 2, raise only
blocking findings.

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
   test, a frozen glob), widening visibility, introducing an import edge the
   map does not declare, or any change to the map or to a committed Port.
3. **SRP smell:** A single component integration test requires **more than 3
   faked Ports** (in Go the map fails first) or takes **longer than 100ms**
   (signals the component must be split before continuing). Adapters that own
   OS processes or sockets are tested against real stubs outside the 100ms
   Scale 2 budget; make their timeouts injectable so tests stay fast.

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
- Never pass the gate by relabelling a package or widening the map: a feature
  that is one package is not one `adapter`. Add a component instead.
- Never edit the map or change a committed Port yourself: structure is the
  human’s call — propose it in a Seam Escalation.
