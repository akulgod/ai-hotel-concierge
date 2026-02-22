# AI Hotel Concierge Voice Agent (Prototype)

A cost-effective prototype voice agent for hotel concierge using **Indian technologies** (Sarvam AI for STT, TTS, and LLM) and **Daily.co WebRTC** (free tier) for voice calls. The agent answers only from a local facts file, schedules manager callbacks when it doesn’t know something, and records all calls and transcripts locally for training.

## Features

- **Voice**: Sarvam Saaras (STT), Bulbul (TTS), Sarvam-M (LLM) — all Indian, with free-tier options.
- **Calls**: Guests join via browser using a Daily.co room URL (no phone number required for the prototype).
- **Facts**: All answers are limited to `hotel-facts.json`. Unknown questions trigger a manager callback; tool-calling is used when the selected LLM model supports it.
- **Recording**: Each call is stored under `recordings/DD-MM-YY/<customer_name>/<room_number>/` with files named `<call_id>-transcript.json` and `<call_id>-audio.wav`.

## Prerequisites

- **Python 3.10, 3.11, or 3.12** (3.14 is not yet supported by Pipecat dependencies.)
- **Sarvam API key** from [dashboard.sarvam.ai](https://dashboard.sarvam.ai/).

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

3. Copy environment example and set your Sarvam key:

   ```bash
   cp .env.example .env
   # Edit .env and set SARVAM_API_KEY=your_key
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
  - `SARVAM_API_KEY` (required): Sarvam API key for STT, TTS, and LLM.
  - `DAILY_API_KEY`: Optional for local runs; auto-provided when using Pipecat Cloud.
  - `SARVAM_LLM_MODEL`: Optional override for chat model (default: `sarvam-m`; tool calling requires `sarvam-30b` or `sarvam-105b`).

## Callbacks and recordings

- **Manager callbacks**: When the agent doesn’t know an answer, it says a manager will call back. With tool-capable models (`sarvam-30b`/`sarvam-105b`) it calls `schedule_manager_callback`; otherwise it uses a callback phrase fallback and still appends to `data/callback_requests.json` (no outbound call or calendar in this prototype).
- **Recordings**: Each session is saved under `recordings/DD-MM-YY/<customer_name>/<room_number>/`:
  - `<call_id>-transcript.json`: Conversation turns (user and assistant) with timestamps.
  - `<call_id>-audio.wav`: Full call audio (both parties).

Recordings are stored **locally for training and analysis**. Handle them according to your data and privacy policy.

## Free tier (cost summary)

- **Sarvam STT/TTS**: ₹1,000 free credits on signup.
- **Sarvam-M LLM**: Free chat completions (60 requests/minute).
- **Daily.co WebRTC**: Free for 1:1 voice sessions on Pipecat Cloud.

Within these limits, the prototype can run at **₹0** cost.

## PSTN phone calls (optional)

For real phone numbers (PSTN), use a telephony provider (e.g. Plivo or Exotel) and switch the pipeline to the Plivo transport; configure the provider’s Answer URL to your server. This prototype is set up for Daily.co WebRTC only.

## Project layout

- `ai_hotel_concierge/runtime.py` — Main Pipecat runtime orchestration (pipeline, events, callback flow).
- `ai_hotel_concierge/facts_prompt.py` — Facts loading and strict system prompt rendering.
- `ai_hotel_concierge/callbacks.py` — Callback persistence and callback intent helpers.
- `ai_hotel_concierge/call_context.py` — Call ID and participant metadata extraction.
- `ai_hotel_concierge/recordings.py` — Transcript/audio write helpers.
- `ai_hotel_concierge/sarvam_runtime.py` — Sarvam STT/TTS runtime factories and settings helpers.
- `ai_hotel_concierge/sarvam_llm.py` — Sarvam OpenAI-compatible LLM factory helpers.
- `bot.py` — Thin compatibility entrypoint for running the bot (`uv run bot.py`, `python bot.py`).
- `server.py` — Minimal FastAPI app (optional info page).
- `hotel-facts.json` — Hotel facts (single source of truth for answers).
- `data/callback_requests.json` — Appended callback requests (created at runtime).
- `recordings/` — Per-call transcripts and audio (gitignored).
