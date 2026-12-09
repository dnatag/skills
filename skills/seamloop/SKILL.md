---
name: seamloop
version: 1.1.0
description: >
  Enforce component-level SRP seams, deterministic integration testing,
  mechanical Phase 2 contract locks, Seam Escalation stop conditions, and
  Scale 3-to-Scale 2 LLM cassette refresh loops in Rust workspaces and Go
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
   with strict types plus property/fuzz tests (`proptest` in Rust, `rapid` in Go).
2. **Scale 2 — Subcomponent Seam (Primary AI Loop):** One SRP subcomponent
   wired to faked or replayed Ports (including `LlmProvider`, `ToolRunner`,
   `StateStore`). Verify in milliseconds with deterministic component
   integration tests and structural linters (`clippy` / `golangci-lint`).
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

### Phase 1 — Contract & Harness (Human-Gated)
1. Identify the single SRP responsibility below the crate (`src/<component>/`)
   or Go package (`internal/<component>/`).
2. Define minimal **Port traits/interfaces** (1–3 methods). Never leak concrete
   LLM SDK or HTTP client types across the seam.
   - **Rust:** Keep internals private; expose only the facade struct and Port
     traits via `pub(crate)` or `pub` on `mod.rs`.
   - **Go:** Define consumer-owned interfaces inside `internal/<component>/`.
3. Draft the Scale 2 integration test harness using replayed fixtures/cassettes
   and confirm it fails for the right reason.
4. **STOP** and ask the human to review, commit, and lock the Port definitions
   and integration test harness before entering Phase 2.

**Multi-component feature:** lock all Ports and the facade harness first (one
Phase 1 gate), then build pure cores, then adapters, then the facade, one
Phase 2 loop each. Record the lock commit SHA and pass it as `--base` to every
Phase 2 verification.

### Phase 2 — Fast Autonomous Implementation (Scale 1 & Scale 2)
- **Allowed edits:** Internal implementation files and Scale 1 property tests
  inside the target component ONLY.
- **Forbidden edits (mechanically locked):** Port traits/interfaces
  (`ports.rs`, `ports.go`), integration test files (`*_integration.rs`,
  `*_integration_test.go`), golden cassettes, and linter configs (`clippy.toml`,
  `.golangci.yml`).
- **Verification command (run on every iteration):**
  ```bash
  ./skills/seamloop/scripts/verify_component.sh <rust|go> <component|pkg-path> --base <lock-sha>
  ```
  This enforces `check_phase2_lock.py` (commits since `<lock-sha>` plus staged,
  unstaged and untracked files), runs Scale 1 + Scale 2 tests, and runs the
  structural linter gate. For Go, pass a package path (e.g.
  `./internal/checkout/order`) when the component is not under `./internal/`; add
  `--no-lint` only if the repo has no golangci config, which falls back to
  `go vet` and says so.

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

1. **More than 3 consecutive failed attempts** to pass the Scale 2 integration
   test or structural linter.
2. **Contract mismatch:** Passing requires changing a locked Port trait/interface,
   widening visibility, or importing a sibling component directly.
3. **SRP smell:** A single component integration test requires **more than 3
   faked Ports** or takes **longer than 100ms** (signals the component must be
   split before continuing). Adapters that own OS processes or sockets are
   tested against real stubs outside the 100ms Scale 2 budget; make their
   timeouts injectable so tests stay fast.

Emit this exact report and wait for human approval:

```markdown
### Seam Escalation
- **Blocked Seam:** `<file path and trait/interface>`
- **Trigger:** `<3+ failures | contract mismatch | >3 faked ports>`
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
