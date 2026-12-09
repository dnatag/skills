# seamloop

Multi-scale verification, closed-loop feedback, and mechanical architectural guardrails for AI-assisted **Rust** and **Go** development.

`seamloop` pairs cleanly with [`mattpocock/skills`](https://github.com/mattpocock/skills) (`codebase-design` and `improve-codebase-architecture`)—using deep-module seam design as the vocabulary while enforcing a 4-scale verification pyramid, read-only test locks, Seam Escalations, and LLM cassette refreshes.

## Install

```bash
# 1. Recommended design & brownfield audit companions
npx skills add mattpocock/skills --skill codebase-design --skill improve-codebase-architecture

# 2. Install seamloop (replace <your-github-user>)
npx skills add <your-github-user>/seamloop
```

## The 4 Verification Scales

| Scale | Scope | Mechanism | Speed |
| :--- | :--- | :--- | :--- |
| **Scale 1: Pure Core** | Pure logic, parsers, state machines | Compiler types + `proptest` (Rust) / `rapid` (Go) | ms–sec |
| **Scale 2: Subcomponent Seam** | 1 SRP component + replayed LLM cassettes | Deterministic integration tests + `clippy` / `depguard` + Phase 2 file lock | ms |
| **Scale 3: Agentic Cluster** | 2–4 real components + isolated live LLM | Golden dataset + rubric grader + **Cassette Refresh** back to Scale 2 | sec–min |
| **Scale 4: System E2E** | Full workspace / binary | Thin smoke suite (2–3 critical paths) | min |

## Repo Structure

```text
seamloop/
├── LICENSE
├── README.md
└── skills/
    └── seamloop/
        ├── SKILL.md
        ├── references/
        │   └── cassette-refresh.md
        ├── scripts/
        │   ├── check_phase2_lock.py
        │   └── verify_component.sh
        └── templates/
            ├── go/
            │   └── .golangci.yml
            └── rust/
                └── clippy.toml
```
