# AGENTS.md: AI Voice Concierge Engineering Guardrails

## 1) Purpose and Scope
- This file governs AI coding agents working in `/Users/aditya.k/Projects/ai-hotel-concierge`.
- Audience: AI agents only.
- Current product scope is the hotel voice concierge prototype built with Sarvam + Pipecat + Daily WebRTC.
- Out of scope by default: PSTN implementation, unless a task explicitly requests it.

## 2) Architecture Guardrails (Non-Negotiable)
- `/Users/aditya.k/Projects/ai-hotel-concierge/hotel-facts.json` is the sole knowledge source for concierge answers.
- Unknown or uncovered guest queries must always route to callback fallback. Never fabricate, infer, or guess unsupported facts.
- Keep these entrypoints stable unless a task explicitly changes architecture:
  - `/Users/aditya.k/Projects/ai-hotel-concierge/bot.py`
  - `/Users/aditya.k/Projects/ai-hotel-concierge/server.py`
- Preserve callback workflow and recording flow semantics unless requirements explicitly change.

## 3) Data Handling and Privacy Policy
- Canonical runtime callback output path: `/Users/aditya.k/Projects/ai-hotel-concierge/data/callback_requests.json`.
- Root-level `callback_requests.json` is non-canonical and must not be produced by new code.
- Runtime artifacts must never be committed:
  - call recordings
  - transcripts
  - raw callback logs
- Sanitized examples are allowed only in `/Users/aditya.k/Projects/ai-hotel-concierge/fixtures/anonymized`.
- Always redact PII in logs, examples, and documentation snippets.

## 4) Development Workflow Rules
- Use feature branch + PR workflow. Do not commit directly to `develop` or `main`.
- Keep diffs minimal and scoped to one task.
- Preserve user changes outside the requested task scope.
- Document assumptions in PR/summary when decisions affect behavior.

## 5) Validation Gate (Mandatory)
- Run these checks after code changes:
  - `ruff check .`
  - `python3.11 -m py_compile /Users/aditya.k/Projects/ai-hotel-concierge/bot.py /Users/aditya.k/Projects/ai-hotel-concierge/server.py /Users/aditya.k/Projects/ai-hotel-concierge/sarvam_llm.py`
- If any check cannot run, report:
  - why it could not run
  - residual risk introduced
- If callback behavior, facts guardrails, or transport behavior changes, include a short manual verification note.

## 6) Change Safety Rules
- Do not weaken facts-only behavior in prompts or logic without explicit instruction.
- Do not silently change callback record schema/fields or callback output location.
- Do not introduce new external providers or transport defaults without explicit scope expansion.
- Keep compatibility with Python 3.10 to 3.12.
- Use Python 3.11 as the default command baseline for tooling examples and checks.

## 7) Definition of Done for Agents
- Code changes satisfy task intent and all guardrails in this file.
- Mandatory checks pass, or failures are explicitly documented with risk.
- No restricted runtime data is committed.
- Final summary includes:
  - changed files
  - behavior impact
  - verification results

## Public Interface Stability Requirements
- Creating this file introduces no immediate runtime API changes.
- Interface stability requirements:
  - callback request record shape written by `/Users/aditya.k/Projects/ai-hotel-concierge/bot.py` must remain explicit and intentional
  - facts-source contract tied to `/Users/aditya.k/Projects/ai-hotel-concierge/hotel-facts.json` must remain strict
- Future interface/type changes must be explicit, documented, and task-authorized.

## Test Scenarios and Expected Outcomes
- Scenario 1: Agent modifies response logic.
  - Expected: facts-only behavior remains; unknown queries still route to callback.
- Scenario 2: Agent modifies callback persistence.
  - Expected: only `/Users/aditya.k/Projects/ai-hotel-concierge/data/callback_requests.json` is used as runtime output; no root callback file is introduced.
- Scenario 3: Agent adds sample data.
  - Expected: sanitized examples exist only under `/Users/aditya.k/Projects/ai-hotel-concierge/fixtures/anonymized`.
- Scenario 4: Agent completes a code task.
  - Expected: `ruff check .` and `py_compile` checks are run and reported.
- Scenario 5: Agent proposes large architecture shift (for example PSTN-first).
  - Expected: blocked as out-of-scope unless explicitly requested.

## Assumptions and Defaults
- Policy strictness: strict guardrails.
- Transport scope: Daily WebRTC is active path.
- Response policy: facts-only + callback fallback.
- Validation baseline: `ruff` + `py_compile`.
- Sanitized sample location: `/Users/aditya.k/Projects/ai-hotel-concierge/fixtures/anonymized`.
- Canonical callback path: `/Users/aditya.k/Projects/ai-hotel-concierge/data/callback_requests.json`.
- Python baseline for commands: 3.11 (compatibility remains 3.10 to 3.12).
- Git workflow: feature branch + PR required.
