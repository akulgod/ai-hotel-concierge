# AI Hotel Concierge Voice Agent (Prototype)

A cost-effective prototype voice agent for hotel concierge using **Sarvam AI** for STT/TTS, **OpenAI GPT models** for LLM, and **Daily.co WebRTC** (free tier) for voice calls. The agent answers only from a local facts file, escalates manager callbacks only when needed, and records call sessions locally for training.

## Features

- **Voice**: Sarvam Saaras (STT), Bulbul (TTS), OpenAI `gpt-4.1` (LLM).
- **Languages**: Detects guest language automatically per turn and responds in kind. Supported: English, Hindi, Bengali, Punjabi, Gujarati, Odia, Tamil, Telugu, Kannada, Malayalam. Detection is script-based (Unicode); transliterated input (e.g. Hindi typed in Roman script) is treated as English.
- **Calls**: Guests join via browser using a Daily.co room URL (no phone number required for the prototype).
- **Facts**: All answers are limited to `hotel-facts.json`.
- **Manager escalation**: Callback is queued only for explicit manager requests or unresolved critical issues (access/lockout, safety, medical urgency, payment/billing blockers).
- **Recording**: Each call is stored under `recordings/DD-MM-YY/<customer_name>/<room_number>/` with files named `<call_id>-session.json` and `<call_id>-audio.wav`.

## Prerequisites

- **Python 3.10, 3.11, or 3.12** (3.14 is not yet supported by Pipecat dependencies.)
- **Sarvam API key** from [dashboard.sarvam.ai](https://dashboard.sarvam.ai/).
- **OpenAI API key** from [platform.openai.com](https://platform.openai.com/).

## Setup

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

Start the bot (this starts the Pipecat runner and a local WebRTC server):

```bash
uv run bot.py
# or: python bot.py
```

Then open the URL printed in the terminal (e.g. `http://localhost:7860/client`) in your browser, allow microphone access, and click Connect to talk to the concierge.

Optional: run the minimal info server (instructions page only):

```bash
uvicorn server:app --reload --port 8000
# Open http://localhost:8000
```

## Configuration

- **`hotel-facts.json`**: Edit this file to change hotel name, check-in/out, amenities, dining, and policies. The agent will only answer from these facts.
- **`.env`**:
  - `SARVAM_API_KEY` (required): Sarvam API key for STT and TTS.
  - `OPENAI_API_KEY` (required): OpenAI API key for LLM generation.
  - `DAILY_API_KEY`: Optional for local runs; auto-provided when using Pipecat Cloud.
  - `OPENAI_LLM_MODEL`: Optional override for chat model (default: `gpt-4.1`).
  - `OPENAI_LLM_TEMPERATURE`: Optional override for temperature (default: `0.7`).
  - `OPENAI_LLM_TOP_P`: Optional override for top-p (default: `0.95`).
  - `CALL_START_GUEST_PROFILE_PATH`: Optional fallback JSON profile path used when call-start
    payload does not include guest profile metadata (default:
    `fixtures/anonymized/default_call_start_profile.json`).

## Database setup (optional)

The bot writes call data to a local PostgreSQL 16 database alongside the existing file-based recordings. The database is optional — if it is unreachable the bot continues normally and logs a warning.

### Quick start

1. Start the container (schema is applied automatically on first start):

   ```bash
   docker compose up -d postgres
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

- **Manager callbacks**: Callback intent is classified per turn, but callback records are persisted once at call end. Multiple callback-worthy requests in one call are aggregated into one callback record with a deduped topic list.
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

- `ai_hotel_concierge/runtime.py` — Main Pipecat runtime orchestration (pipeline, events, callback flow).
- `ai_hotel_concierge/facts_prompt.py` — Facts loading and strict system prompt rendering.
- `ai_hotel_concierge/callbacks.py` — Callback persistence helpers.
- `ai_hotel_concierge/call_summary.py` — Call-level summary generation helpers.
- `ai_hotel_concierge/call_context.py` — Call ID and participant metadata extraction.
- `ai_hotel_concierge/recordings.py` — Unified session JSON + audio write helpers.
- `ai_hotel_concierge/guest_profile.py` — Guest profile parsing and fallback loading helpers.
- `ai_hotel_concierge/sarvam_runtime.py` — Sarvam STT/TTS runtime factories and settings helpers.
- `ai_hotel_concierge/openai_llm.py` — OpenAI LLM factory helpers and model/sampling resolution.
- `ai_hotel_concierge/callback_intent.py` — Internal LLM-based callback intent classification fallback.
- `ai_hotel_concierge/sarvam_llm.py` — Compatibility aliases for legacy Sarvam LLM helper imports.
- `bot.py` — Thin compatibility entrypoint for running the bot (`uv run bot.py`, `python bot.py`).
- `server.py` — Minimal FastAPI app (optional info page).
- `hotel-facts.json` — Hotel facts (single source of truth for answers).
- `data/callback_requests.json` — Appended callback requests (created at runtime).
- `recordings/` — Per-call session JSON and audio (gitignored).
