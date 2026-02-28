# AI Hotel Concierge Voice Agent (Prototype)

A cost-effective prototype voice agent for hotel concierge using **Sarvam AI** for STT/TTS, **OpenAI GPT models** for LLM, and **Daily.co WebRTC** (free tier) for voice calls. The agent answers only from a local facts file, escalates manager callbacks only when needed, and records call sessions locally for training.

## Features

- **Voice**: Sarvam Saaras (STT), Bulbul (TTS), OpenAI `gpt-4.1` (LLM).
- **Languages**: Detects guest language automatically per turn and responds in kind. Supported: English, Hindi, Bengali, Punjabi, Gujarati, Odia, Tamil, Telugu, Kannada, Malayalam. Detection is script-based (Unicode); transliterated input (e.g. Hindi typed in Roman script) is treated as English.
- **Calls**: Guests join via browser using a Daily.co room URL (no phone number required for the prototype).
- **Facts**: All answers are limited to `hotel-facts.json`.
- **Manager escalation**: Callback is queued only for explicit manager requests or unresolved critical issues (access/lockout, safety, medical urgency, payment/billing blockers).
- **Recording**: Each call is stored under `recordings/DD-MM-YY/<customer_name>/<room_number>/` with files named `<call_id>-session.json` and `<call_id>-audio.wav`.

## Quick start with Docker Compose

The fastest way to run everything (PostgreSQL + server + bot) with no manual dependency installation:

1. Copy the env file and fill in your API keys:

   ```bash
   cp .env.example .env
   # Set SARVAM_API_KEY, OPENAI_API_KEY, DAILY_API_KEY, and the POSTGRES_* vars
   ```

2. Build and start all services:

   ```bash
   docker compose up --build
   ```

3. The server is ready at `http://localhost:8000`. For the bot, check the logs for the room URL:

   ```bash
   docker compose logs bot
   ```

4. To start a new bot call after the previous one ended:

   ```bash
   docker compose restart bot
   ```

> **Note**: The `bot` service exits automatically after one call completes (`restart: "no"`). Use
> `docker compose restart bot` for each subsequent demo call. The `server` service handles multiple
> concurrent calls and stays running.

<details>
<summary>Deploying on GCP</summary>

**Compute Engine VM**: Docker Compose runs as-is on any Compute Engine VM — no changes needed.

**Cloud Run**: Cloud Run has no native Compose support. Deploy only the `server` container image
to Cloud Run (push to Artifact Registry first), and replace the PostgreSQL service with Cloud SQL.
The `bot` CLI mode is not well-suited for Cloud Run as it is a blocking single-call process.

</details>

---

## Prerequisites

- **Python 3.10, 3.11, or 3.12** (3.14 is not yet supported by Pipecat dependencies.)
- **Sarvam API key** from [dashboard.sarvam.ai](https://dashboard.sarvam.ai/).
- **OpenAI API key** from [platform.openai.com](https://platform.openai.com/).

## Setup (manual — without Docker)

1. Clone or open this repo and create a virtual environment:

   ```bash
   python3.11 -m venv .venv
   source .venv/bin/activate   # Windows: .venv\Scripts\activate
   ```

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   # or: pip install "pipecat-ai[runner,webrtc,daily,sarvam]" fastapi "uvicorn[standard]" python-dotenv loguru
   ```

3. Copy environment example and set your keys:

   ```bash
   cp .env.example .env
   # Edit .env and set SARVAM_API_KEY and OPENAI_API_KEY
   ```

## Running the voice agent

### Single-call mode (local development)

Start the bot directly (creates one Daily.co room, blocks until the call ends):

```bash
uv run bot.py
# or: python bot.py
```

Open the URL printed in the terminal (e.g. `http://localhost:7860/client`) in your browser, allow microphone access, and click Connect to talk to the concierge.

### Multi-call server mode

Run the FastAPI server to handle multiple concurrent calls:

```bash
uvicorn server:app --reload --port 8000
```

> `DAILY_API_KEY` must be set in `.env` for `POST /join` to work.

#### Starting a call — step by step

**1. Hit `POST /join` to create a room and start the bot:**

```bash
curl -X POST http://localhost:8000/join
```

Response:

```json
{
  "room_url": "https://your-domain.daily.co/abc123xyz",
  "call_id": "daily-abc123xyz"
}
```

**2. Open the `room_url` in your browser.**

The Daily.co prebuilt UI loads. Allow microphone access when prompted, then click **Join**. You are now connected to the concierge bot.

**3. (Optional) Pass guest metadata in the request body:**

```bash
curl -X POST http://localhost:8000/join \
  -H "Content-Type: application/json" \
  -d '{
    "room number": "204",
    "guest name": "Priya Sharma",
    "likes": ["quiet room", "extra towels"]
  }'
```

The bot uses this to personalise the greeting and conversation tone.

**4. Check active calls:**

```bash
curl http://localhost:8000/calls
# Returns: {"active_count": 1, "max_concurrent": 5, "active_call_ids": ["daily-abc123xyz"]}
```

Each `POST /join` spawns an independent bot. The server enforces a concurrency cap (`MAX_CONCURRENT_CALLS`, default 5) and returns HTTP 503 when it is reached. At server shutdown, active calls are gracefully cancelled.

## Configuration

- **`hotel-facts.json`**: Edit this file to change hotel name, check-in/out, amenities, dining, and policies. The agent will only answer from these facts.
- **`.env`**:
  - `SARVAM_API_KEY` (required): Sarvam API key for STT and TTS.
  - `OPENAI_API_KEY` (required): OpenAI API key for LLM generation.
  - `DAILY_API_KEY`: Required for server mode (`POST /join`); optional for single-call CLI mode.
  - `OPENAI_LLM_MODEL`: Optional override for chat model (default: `gpt-4.1`).
  - `OPENAI_LLM_TEMPERATURE`: Optional override for temperature (default: `0.7`).
  - `OPENAI_LLM_TOP_P`: Optional override for top-p (default: `0.95`).
  - `CALL_START_GUEST_PROFILE_PATH`: Optional fallback JSON profile path used when call-start
    payload does not include guest profile metadata (default:
    `fixtures/anonymized/default_call_start_profile.json`).
  - `MAX_CONCURRENT_CALLS`: Max simultaneous calls in server mode (default: `5`).
  - `DAILY_ROOM_TTL_HOURS`: Daily room expiry for server-mode rooms (default: `1.0` hours).

## Database setup (optional)

The bot writes call data to a local PostgreSQL 16 database alongside the existing file-based recordings. The database is optional — if it is unreachable the bot continues normally and logs a warning.

### Quick start

1. Start the container (schema is applied automatically on first start):

   ```bash
   docker compose up -d postgres        # DB only
   # or: docker compose up --build -d   # full stack (see above)
   ```

2. Verify it is healthy:

   ```bash
   docker compose ps
   # postgres should show "healthy" within ~30 s
   ```

3. Confirm the tables were created:

   ```bash
   docker compose exec postgres psql -U hotel_concierge_user -d hotel_concierge -c "\dt"
   # Expected: 7 tables — calls, call_messages, call_recordings,
   #           model_invocations, call_actions, integrations, action_sync_attempts
   ```

4. Confirm seed data:

   ```bash
   docker compose exec postgres psql -U hotel_concierge_user -d hotel_concierge \
     -c "SELECT provider_name, auth_type FROM integrations;"
   # Expected rows: sarvam, openai, daily
   ```

Set `DATABASE_URL` (or the individual `POSTGRES_*` variables) in your `.env` before starting the bot.

### Re-applying the schema on an existing database

The schema file is idempotent (`CREATE TABLE IF NOT EXISTS`):

```bash
docker compose exec -T postgres psql -U hotel_concierge_user -d hotel_concierge \
  < ai_hotel_concierge/db/schema.sql
```

### Tables

| Table | Written by | When |
|-------|-----------|------|
| `calls` | `runtime.py` | Batch-inserted on client disconnect |
| `call_messages` | `runtime.py` | Batch-inserted on client disconnect |
| `call_recordings` | `runtime.py` | Batch-inserted on client disconnect |
| `model_invocations` | `runtime.py` | Batch-inserted on client disconnect (5 rows: main_llm, callback_intent, call_summary, stt, tts) |
| `call_actions` | `runtime.py` | On disconnect, if a callback was requested |
| `integrations` | `schema.sql` | Seeded once at init (sarvam, openai, daily) |
| `action_sync_attempts` | Future worker | Not written by this bot |

## Callbacks and recordings

- **Manager callbacks**: Callback intent is classified per turn, but callback records are persisted once at call end. Multiple callback-worthy requests in one call are aggregated into one callback record with a deduped topic list. Callback records are written to the database (`call_actions` table).
- **Call-start guest profile**: At call start, the runtime reads a guest profile JSON with
  `room number`, `guest name`, and `likes` (payload-first, then optional fallback profile file).
  The profile is injected into LLM context for personalization only and does not override facts.
- **Recordings**: Each session is saved under `recordings/DD-MM-YY/<customer_name>/<room_number>/`:
  - `<call_id>-session.json`: Unified call record with:
    - `time`
    - `room number`
    - `guest name`
    - `query` (call-level summary)
    - `resolution provided` (call-level summary)
    - `callback requested` (boolean)
    - `callback topics` (array)
    - `transcript` (full turn-by-turn transcript)
  - `<call_id>-audio.wav`: Full call audio (both parties).

Recordings are stored **locally for training and analysis**. Handle them according to your data and privacy policy.

## Free tier (cost summary)

- **Sarvam STT/TTS**: ₹1,000 free credits on signup.
- **OpenAI LLM**: Usage billed per selected OpenAI model.
- **Daily.co WebRTC**: Free for 1:1 voice sessions on Pipecat Cloud.

Total runtime cost now depends on OpenAI model usage plus Sarvam STT/TTS usage.

## PSTN phone calls (optional)

For real phone numbers (PSTN), use a telephony provider (e.g. Plivo or Exotel) and switch the pipeline to the Plivo transport; configure the provider’s Answer URL to your server. This prototype is set up for Daily.co WebRTC only.

## Project layout

- `ai_hotel_concierge/runtime.py` — Lean pipeline orchestrator (env setup, service factories, event wiring).
- `ai_hotel_concierge/session.py` — `ConciergeSession`: all per-call state and event handler logic.
- `ai_hotel_concierge/facts_prompt.py` — Facts loading and strict system prompt rendering.
- `ai_hotel_concierge/call_summary.py` — Call-level summary generation helpers.
- `ai_hotel_concierge/call_context.py` — Call ID and participant metadata extraction.
- `ai_hotel_concierge/recordings.py` — Unified session JSON + audio write helpers.
- `ai_hotel_concierge/guest_profile.py` — Guest profile parsing and fallback loading helpers.
- `ai_hotel_concierge/sarvam_runtime.py` — Sarvam STT/TTS runtime factories and settings helpers.
- `ai_hotel_concierge/openai_llm.py` — OpenAI LLM factory helpers and model/sampling resolution.
- `ai_hotel_concierge/callback_intent.py` — Internal LLM-based callback intent classification fallback.
- `bot.py` — Thin compatibility entrypoint for running the bot (`uv run bot.py`, `python bot.py`).
- `server.py` — FastAPI server with `GET /`, `POST /join` (multi-call dispatch), and `GET /calls`.
- `hotel-facts.json` — Hotel facts (single source of truth for answers).
- `recordings/` — Per-call session JSON and audio (gitignored).
