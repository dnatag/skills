# Scale 3 -> Scale 2 Cassette Refresh Protocol

Replay fixtures prevent Scale 2 integration tests from spending tokens or
flaking, but they rot as prompts and models evolve. Refresh them only through
passing Scale 3 live evals.

## Promotion Steps

1. **Run Scale 3 Live Eval:** Execute the isolated component eval against the
   golden dataset and rubric. Never promote traces from failing or ungraded runs.
2. **Capture Wire Exchanges:** Record the exact Port request/response payloads
   (messages, tool calls, finish reason, structured output).
3. **Sanitize Deterministically:**
   - Strip API keys, auth headers, request IDs, and wall-clock timestamps.
   - Normalize non-deterministic UUIDs to fixed fixture IDs.
4. **Commit as Golden Cassette:** Save under `<component>/cassettes/<case>.json`
   with a header recording `model`, `prompt_sha`, and `captured_date`.
5. **Human gate:** cassettes are frozen — the refresh commit is a lock change
   only the human approves. Commit it, then set a fresh `--base` for the next
   verification.
6. **Re-verify Scale 2:** Run `verify_component.sh` to confirm all deterministic
   component integration tests pass against the refreshed cassettes.
