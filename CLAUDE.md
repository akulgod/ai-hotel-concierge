# CLAUDE.md — AI Hotel Concierge

This file provides guidance for AI assistants working in this repository.

---

## Project Overview

**AI Hotel Concierge** is a voice-based AI agent prototype for hotel front-desk use. Guests call a Daily.co WebRTC room URL from a browser and speak to the concierge in any of 10 Indian languages (plus English). The agent:

- Answers **only** from `hotel-facts.json` (never invents facts)
- Escalates to manager callbacks for unknown/critical requests
- Records every session (transcript + audio WAV) locally
- Detects guest language dynamically and responds in kind

> **Prototype context**: This is a proof-of-concept voice agent. Favour simplicity and correctness over production-grade patterns (observability, HA, defensive error handling, etc.) unless explicitly asked.

**Tech Stack**: Python 3.10–3.12 · Pipecat (voice pipeline) · Daily.co (WebRTC) · Sarvam AI (STT + TTS) · OpenAI GPT-4.1 (LLM) · FastAPI + Uvicorn · PostgreSQL 16 (Docker)

---

## Scope

Stay strictly within the scope of what's requested. If asked to implement a schema, do NOT make broader code changes, refactor application code, or touch configuration files (`.env`, etc.) unless explicitly asked.

---

## Repository Layout

```
ai-hotel-concierge/
├── bot.py                              # CLI entry point (thin wrapper)
├── server.py                           # FastAPI server: GET /, POST /join, GET /calls
├── hotel-facts.json                    # SOLE knowledge source for concierge
├── prompts/
│   └── concierge_system_instructions.txt  # System prompt template
├── fixtures/
│   └── anonymized/
│       └── default_call_start_profile.json # Default guest profile
├── data/
│   └── .gitkeep                        # Placeholder; callback_requests.json is runtime-only
├── recordings/                         # Generated at runtime; gitignored
├── .env.example                        # Environment variable template
├── pyproject.toml                      # Project metadata and deps
├── requirements.txt                    # Flat pip requirements
├── README.md                           # User-facing documentation
└── ai_hotel_concierge/                 # Main Python package
    ├── __init__.py                     # Lazy imports
    ├── runtime.py                      # Core pipeline orchestration (396 lines)
    ├── facts_prompt.py                 # Hotel facts loading & system prompt rendering
    ├── callbacks.py                    # Callback request persistence
    ├── call_summary.py                 # End-of-call summary generation
    ├── call_context.py                 # Call ID & participant metadata extraction
    ├── recordings.py                   # Session JSON + audio WAV persistence
    ├── guest_profile.py                # Guest profile parsing & fallback logic
    ├── sarvam_runtime.py               # Sarvam STT/TTS service factories
    ├── openai_llm.py                   # OpenAI LLM factory & model resolution
    ├── callback_intent.py              # LLM-based callback intent classification
    ├── language.py                     # Script-based TTS language detection
    ├── paths.py                        # Shared runtime paths & defaults
    └── db/                             # PostgreSQL sub-package
        ├── __init__.py
        ├── schema.sql                  # Authoritative PostgreSQL 16 DDL (idempotent)
        ├── connection.py               # asyncpg pool lifecycle: get_pool(), close_pool()
        └── repository.py              # Async insert/upsert functions per table
```

---

## Core Architecture

### Pipeline Flow

```
Guest (browser) ──WebRTC──▶ Daily.co Transport
                                │
                         Audio Input
                                │
                         Sarvam STT (Saaras v3)
                                │
                         User Aggregator
                                │
                         OpenAI LLM (GPT-4.1)
                                │
                         Sarvam TTS (Bulbul v3)
                                │
                         Audio Output ──▶ Guest
                                │
                  AudioBufferProcessor (records full call)
```

### Key Modules

| Module | Responsibility |
|--------|---------------|
| `runtime.py` | Pipeline assembly, event handlers, state management |
| `facts_prompt.py` | Loads `hotel-facts.json` + renders system prompt with injected facts |
| `callback_intent.py` | Per-turn OpenAI call to classify if callback is needed |
| `call_summary.py` | End-of-call summary generation (query + resolution) |
| `recordings.py` | Persists session JSON + audio WAV under `recordings/` |
| `callbacks.py` | Callback record helpers (kept for reference; runtime writes go to DB only) |
| `guest_profile.py` | Resolves guest profile: payload-first, then fallback file |
| `sarvam_runtime.py` | Builds STT/TTS service objects with language mapping |
| `openai_llm.py` | Builds LLM service with model/temperature/top-p from env |
| `language.py` | Unicode script detection → maps to Sarvam language codes |
| `call_context.py` | Extracts call_id and participant metadata from transport |
| `paths.py` | Central path constants (recordings dir, callback file, etc.) |
| `db/schema.sql` | Authoritative PostgreSQL 16 DDL; auto-run by Docker on init |
| `db/connection.py` | asyncpg pool lifecycle: `get_pool()` (concurrent-safe), `close_pool()` (server shutdown only) |
| `db/repository.py` | Async write functions for all DB tables |

### Event-Driven Lifecycle

1. **`on_client_connected`** — Load guest profile, inject personalization context, send opening greeting
2. **`on_user_turn_stopped`** — Detect language, record user query, handle empty-response retry
3. **`on_assistant_turn_stopped`** — Classify callback intent, accumulate callback topics
4. **`on_audio_data`** — Buffer audio chunks for recording
5. **`on_client_disconnected`** — Generate call summary, persist session JSON + WAV, schedule callbacks

---

## Data Schemas

### Session JSON (`recordings/DD-MM-YY/<name>/<room>/<call_id>-session.json`)
```json
{
  "time": "<ISO timestamp Z>",
  "room number": "<string>",
  "guest name": "<string>",
  "query": "<summary of guest needs>",
  "resolution provided": "<summary of resolution + callback status>",
  "callback requested": true,
  "callback topics": ["topic1", "topic2"],
  "transcript": [
    { "role": "user|assistant", "content": "<text>", "timestamp": "<value>" }
  ]
}
```

### Callback Request Record (`data/callback_requests.json`)
```json
{
  "call_id": "<string>",
  "participant_id": "<string>",
  "participant_name": "<string>",
  "from_number": "<string>",
  "guest_name": "<string>",
  "topics": ["topic1"],
  "requested_by_guest": true,
  "critical_unresolved": false,
  "timestamp": "<ISO timestamp Z>"
}
```

**Important**: `data/callback_requests.json` is **appended to**, never overwritten. It accumulates records across calls.

---

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `SARVAM_API_KEY` | Yes | — | Sarvam API key for STT/TTS |
| `OPENAI_API_KEY` | Yes | — | OpenAI API key for LLM |
| `DAILY_API_KEY` | No (Yes for server mode) | — | Daily.co API key — required for `POST /join` room creation |
| `OPENAI_LLM_MODEL` | No | `gpt-4.1` | Override LLM model |
| `OPENAI_LLM_TEMPERATURE` | No | `0.7` | LLM temperature |
| `OPENAI_LLM_TOP_P` | No | `0.95` | LLM top-p |
| `OPENAI_UTILITY_MODEL` | No | `gpt-4o-mini` | Model for callback intent classification and call summary. Can use this for small tasks which dont require a hug context. |
| `LLM_CONTEXT_MAX_TURNS` | No | `10` | Max conversation turn-pairs kept in main LLM context window |
| `CALL_START_GUEST_PROFILE_PATH` | No | `fixtures/anonymized/default_call_start_profile.json` | Fallback guest profile path |
| `DATABASE_URL` | No | constructed from `POSTGRES_*` | Full asyncpg DSN; overrides individual Postgres vars |
| `POSTGRES_HOST` | No | `localhost` | PostgreSQL host |
| `POSTGRES_PORT` | No | `5432` | PostgreSQL port |
| `POSTGRES_DB` | No | `hotel_concierge` | PostgreSQL database name |
| `POSTGRES_USER` | No | `hotel_concierge_user` | PostgreSQL user |
| `POSTGRES_PASSWORD` | No | — | PostgreSQL password |
| `MAX_CONCURRENT_CALLS` | No | `5` | Max simultaneous calls in server mode |
| `DAILY_ROOM_TTL_HOURS` | No | `1.0` | Daily room expiry (hours) for `POST /join`-created rooms |

Copy `.env.example` to `.env` and populate the required keys before running.

---

## Database

**Target database**: PostgreSQL 16. Use Postgres 16-compatible syntax and features only.

---

## Development Setup

```bash
# Requires Python 3.10, 3.11, or 3.12
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"         # or: uv sync

cp .env.example .env
# Edit .env — add SARVAM_API_KEY and OPENAI_API_KEY
```

### Running the bot

```bash
# Via uv (recommended)
uv run bot.py

# Or directly
python bot.py
```

The bot connects to a Daily.co room. Open the printed room URL in a browser to start a call.

### Running the server (multi-call mode)

```bash
uvicorn server:app --reload
```

In server mode, `POST /join` creates a fresh Daily room and spawns a concurrent bot task per call (up to `MAX_CONCURRENT_CALLS`). `GET /calls` shows active call count. `bot.py` CLI mode is unaffected.

> **Note**: `DAILY_API_KEY` must be set in `.env` for `POST /join` to work. `DAILY_ROOM_URL` must NOT be set — if present, all concurrent calls would share the same room.

---

## Development Workflows

### Validation Gate

**Always run before committing:**

```bash
python3.11 -m py_compile bot.py server.py ai_hotel_concierge/runtime.py ai_hotel_concierge/db/connection.py
```

### Branch & PR Workflow

- Work on feature branches; merge via PR to `develop`
- **Claude-created branches** must follow: `claude/feature/<name>` or `claude/bug/<name>`
  - Example: `claude/feature/db-support`, `claude/bug/fix-callback-schema`
- **Human branches**: use `feature/<name>` or `bugfix/<name>`
- Commit messages must be brief and informative — one line with a standard prefix
  - Prefixes: `feat:`, `fix:`, `chore:`, `refactor:`, `docs:`

### GitHub Issues

When creating GitHub issues:

- **Always apply two labels**: a type label + a priority label
- **Type labels**: `enhancement` (new feature), `bug` (something broken), `documentation`
- **Priority labels**: `priority: high` (MVP-blocking), `priority: medium` (important, not blocking), `priority: low` (nice to have)
- **Issue body**: describe the problem and proposed solution clearly; avoid specifying detailed endpoints or UI decisions unless explicitly asked — leave design decisions open for the user
- **Never create priority labels from scratch** — they already exist (`priority: high`, `priority: medium`, `priority: low`)

### Adding New Hotel Facts

Edit `hotel-facts.json` only. The system prompt injects this file at runtime — no code changes needed for fact updates.

### Modifying the System Prompt

Edit `prompts/concierge_system_instructions.txt`. The two dynamic placeholders are:
- `{{FACTS_JSON}}` — replaced with the full contents of `hotel-facts.json`
- `{{CALLBACK_INSTRUCTION}}` — replaced with callback policy instructions

### Changing LLM / STT / TTS Models

Override via environment variables (see table above). To change defaults, edit:
- LLM: `ai_hotel_concierge/openai_llm.py`
- STT/TTS: `ai_hotel_concierge/sarvam_runtime.py`

---

## Critical Invariants — Do Not Break

These are **non-negotiable** constraints enforced by project design:

1. **`hotel-facts.json` is the sole knowledge source.** The LLM must never be allowed to invent facts. Do not add external knowledge retrieval without a design review.

2. **`bot.py` and `server.py` are stable entry points.** Their public interface (`bot`, `run_bot`, `app`) must not change without updating all deployment configurations.

3. **Callback schema is stable.** The `CallbackRequestRecord` TypedDict fields in `callbacks.py` must not be silently renamed or removed — downstream tools may consume `data/callback_requests.json`.

4. **Session JSON schema is stable.** Field names in `recordings.py` must not be changed without migrating existing recordings.

5. **Python 3.10–3.12 compatibility must be maintained.** Do not use syntax or stdlib features introduced in 3.13+.

6. **`data/callback_requests.json` is append-only at runtime** — never truncate or overwrite programmatically.

7. **`recordings/` and `data/callback_requests.json` must never be committed** — both are in `.gitignore`.

8. **Fixtures must be anonymized.** Never commit real guest names, room numbers, or call data. Use `fixtures/anonymized/` only.

9. **DB failures must never crash a live call.** All database writes must be wrapped in `try/except` and logged as warnings, never re-raised. If the pool cannot be acquired at startup, set `db_pool = None` and continue with file-only persistence.

10. **`db/schema.sql` is the sole source of truth for the database schema.** Any change to table structure must go through `schema.sql`. Do not alter column lists in repository insert statements without a corresponding change to the DDL.
    Refer to [`ai_hotel_concierge/db/db-schema.yml`](ai_hotel_concierge/db/db-schema.yml) for entity definitions, relationships, field types, and purpose annotations before making any DB-related changes.

11. **Never delete files, code, or data.** Claude has no authority to delete anything — files, functions, database records, branches, or any other artifact — regardless of instruction. If removal seems necessary, flag it to the user instead.

---

## Safety Rules for AI Assistants

- **Facts-only**: The concierge never invents information. Do not add code that bypasses the facts constraint.
- **No action claims**: The system prompt explicitly forbids claiming to perform external actions (taxi bookings, order confirmations). Do not add tool calls that make irreversible real-world side effects without explicit scope.
- **Callback fallback**: Any unknown or critical issue should trigger the callback path, not a hallucinated answer.
- **Guest profile is for tone only**: Profile data (preferences, name) personalizes tone — it does not expand the facts available to the LLM.
- **No silent schema changes**: Any change to callback or session JSON schemas must be deliberate and documented.
- **Ask when uncertain**: When a request is ambiguous or the right approach is unclear, ask the user before proceeding. Questions are actively encouraged — do not make large assumptions about intent.

## AI Assistant Self-Update Policy

Claude is permitted — and expected — to update this file (`CLAUDE.md`) when:
- The user shares new coding habits, preferences, or workflow conventions to follow permanently
- New stable patterns or architectural decisions are established during a session
- Existing entries need correction based on confirmed new information

**Rules for self-updates:**
- Only record stable, confirmed preferences — not session-specific context
- Keep additions concise and placed in the most relevant existing section
- Never remove critical invariants or safety rules without explicit user instruction
- After updating `CLAUDE.md`, also sync the corresponding entry in the auto memory files under `~/.claude/projects/`

---

## Test Scenarios

No automated test suite exists yet. When validating manually, cover these scenarios:

| Scenario | Expected |
|----------|----------|
| Guest asks for check-in time | Reads from facts; no callback |
| Guest asks for something not in facts (e.g. "Can you book a taxi?") | Offers callback; callback topic logged |
| Guest explicitly requests a callback | `requested_by_guest: true` in record |
| Guest cancels a pending callback | Topics cleared; `callback_requested: false` |
| Guest speaks in Hindi | TTS switches to `hi-IN` Bulbul voice |
| LLM returns empty string | Retry prompt queued; warning logged |
| `POST /join` while at concurrency cap | HTTP 503 returned; no new task spawned |
| One call ends while another is active | Active call DB writes succeed (pool not closed) |

---

## Dependency Notes

- **pipecat-ai**: Voice pipeline framework. Uses `[runner,webrtc,daily,sarvam]` extras.
- **fastapi + uvicorn**: Web layer for `GET /`, `POST /join` (multi-call dispatch), and `GET /calls`.
- **python-dotenv**: `.env` loading at startup.
- **loguru**: All logging uses `from loguru import logger`.

---

## File Generation at Runtime

The following files/directories are created at runtime and are gitignored:

```
recordings/              # Call audio + session JSON, organized by date/guest/room
data/callback_requests.json  # Accumulated callback records across all calls
```

The `data/` directory itself is tracked (via `.gitkeep`); only `callback_requests.json` is ignored.
