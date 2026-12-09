# seamloop

Multi-scale verification, closed-loop feedback, and mechanical architectural guardrails for AI-assisted **Rust** and **Go** development.

`seamloop` pairs cleanly with [`mattpocock/skills`](https://github.com/mattpocock/skills) (`codebase-design` and `improve-codebase-architecture`)—using deep-module seam design as the vocabulary while enforcing a 4-scale verification pyramid, witnessed locks with a test ratchet, Seam Escalations, and LLM cassette refreshes.

## Install

```bash
# 1. Recommended design & brownfield audit companions
npx skills add mattpocock/skills --skill codebase-design --skill improve-codebase-architecture

# 2. Install seamloop (it lives in the dnatag/skills repo)
npx skills add dnatag/skills --skill seamloop

# Global install, no prompts (rerun to pick up a new version)
npx skills add dnatag/skills --skill seamloop -g -y
```

> `npx skills add dnatag/seamloop` fails with an authentication error: that repo does not exist.

## The 4 Verification Scales

| Scale | Scope | Mechanism | Speed |
| :--- | :--- | :--- | :--- |
| **Scale 1: Pure Core** | Pure logic, parsers, state machines | Compiler types + `proptest` (Rust) / `go test -fuzz` or table tests (Go) | ms–sec |
| **Scale 2: Subcomponent Seam** | 1 SRP component + replayed LLM cassettes | Deterministic integration tests + `clippy` / `depguard` or edge check + Phase 2 test ratchet | ms |
| **Scale 3: Agentic Cluster** | 2–4 real components + isolated live LLM | Golden dataset + rubric grader + **Cassette Refresh** back to Scale 2 | sec–min |
| **Scale 4: System E2E** | Full workspace / binary | Thin smoke suite (2–3 critical paths) | min |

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
        │   ├── check_go_edges.py
        │   ├── check_phase2_lock.py
        │   └── verify_component.sh
        └── templates/
            ├── go/
            │   └── golangci.yml   # copy to .golangci.yml
            └── rust/
                └── clippy.toml
```
