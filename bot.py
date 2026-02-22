"""
Hotel Concierge Voice Agent — Pipecat pipeline with Sarvam STT/TTS/LLM and Daily.co transport.

Run: uv run bot.py
Then open the URL shown (e.g. http://localhost:7860/client) to talk to the concierge.
"""

import json
import os
import uuid
import wave
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

# Defer heavy imports until after env load
load_dotenv(override=True)

logger.info("Loading pipeline components...")
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
    UserTurnStoppedMessage,
    AssistantTurnStoppedMessage,
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.daily.transport import DailyParams

logger.info("Pipeline components loaded")

# Paths
PROJECT_ROOT = Path(__file__).resolve().parent
HOTEL_FACTS_PATH = PROJECT_ROOT / "hotel-facts.json"
DATA_DIR = PROJECT_ROOT / "data"
CALLBACK_REQUESTS_PATH = DATA_DIR / "callback_requests.json"
RECORDINGS_DIR = PROJECT_ROOT / "recordings"


def _load_hotel_facts() -> dict:
    if not HOTEL_FACTS_PATH.exists():
        return {}
    with open(HOTEL_FACTS_PATH, encoding="utf-8") as f:
        return json.load(f)


def _build_concierge_system_prompt(facts: dict) -> str:
    facts_text = json.dumps(facts, indent=2) if facts else "{}"
    return (
        "You are the hotel concierge. Use ONLY the following facts to answer. Do not invent anything. "
        "Keep answers brief and conversational. Do not use special characters or markdown.\n\n"
        "FACTS:\n" + facts_text + "\n\n"
        "If the guest asks something not covered by these facts, or you are unsure, do NOT guess. "
        "Say politely that you will have a manager call them back, then call the schedule_manager_callback tool "
        "with the guest's name (if they gave it), the topic they asked about, and any preferred time or note they mentioned."
    )


def _get_sarvam_headers() -> dict:
    key = os.getenv("SARVAM_API_KEY") or ""
    return {"api-subscription-key": key}


def _ensure_dirs():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)


def _append_callback_request(call_id: str, participant_id: str, guest_name: str, topic: str, preferred_time_or_note: str):
    _ensure_dirs()
    from datetime import datetime
    record = {
        "call_id": call_id,
        "participant_id": participant_id,
        "guest_name": guest_name,
        "topic": topic,
        "preferred_time_or_note": preferred_time_or_note,
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }
    existing = []
    if CALLBACK_REQUESTS_PATH.exists():
        try:
            with open(CALLBACK_REQUESTS_PATH, encoding="utf-8") as f:
                existing = json.load(f)
        except (json.JSONDecodeError, Exception):
            existing = []
    existing.append(record)
    with open(CALLBACK_REQUESTS_PATH, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2)
    logger.info(f"Callback scheduled: {record}")


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    """Build and run the concierge pipeline."""
    logger.info("Starting hotel concierge bot")

    sarvam_key = os.getenv("SARVAM_API_KEY")
    if not sarvam_key:
        raise ValueError("SARVAM_API_KEY is required (set in .env)")

    _ensure_dirs()
    facts = _load_hotel_facts()
    system_content = _build_concierge_system_prompt(facts)

    # Callback tool schema
    schedule_callback_schema = FunctionSchema(
        name="schedule_manager_callback",
        description="Schedule a manager to call the guest back when the question is not covered by hotel facts.",
        properties={
            "guest_name": {"type": "string", "description": "Guest's name if they provided it, otherwise empty or 'Guest'."},
            "topic": {"type": "string", "description": "What the guest asked about or needs help with."},
            "preferred_time_or_note": {"type": "string", "description": "Any preferred callback time or note the guest mentioned."},
        },
        required=["guest_name", "topic", "preferred_time_or_note"],
    )
    tools = ToolsSchema(standard_tools=[schedule_callback_schema])

    stt = SarvamSTTService(
        api_key=sarvam_key,
        model="saaras:v3",
        mode="translate",
        language="unknown",
    )
    tts = SarvamTTSService(
        api_key=sarvam_key,
        target_language_code="en-IN",
        model="bulbul:v3",
        speaker="shubh",
    )
    llm = OpenAILLMService(
        api_key=sarvam_key,
        model="sarvam-m",
        base_url="https://api.sarvam.ai/v1",
        default_headers=_get_sarvam_headers(),
    )

    call_id = uuid.uuid4().hex
    participant_id = "web_guest"
    transcript_turns: list[dict] = []
    audio_chunks: list[bytes] = []
    audio_params: dict = {}

    async def schedule_manager_callback_handler(params: FunctionCallParams):
        args = params.arguments
        guest_name = args.get("guest_name", "Guest")
        topic = args.get("topic", "")
        preferred_time_or_note = args.get("preferred_time_or_note", "")
        _append_callback_request(call_id, participant_id, guest_name, topic, preferred_time_or_note)
        await params.result_callback({
            "scheduled": True,
            "message": "A manager will call the guest back.",
        })

    llm.register_function("schedule_manager_callback", schedule_manager_callback_handler)

    messages = [{"role": "system", "content": system_content}]
    context = LLMContext(messages=messages, tools=tools)
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    audiobuffer = AudioBufferProcessor(
        num_channels=1,
        enable_turn_audio=False,
        user_continuous_stream=True,
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            audiobuffer,
            assistant_aggregator,
        ]
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
    )

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message: UserTurnStoppedMessage):
        transcript_turns.append({
            "role": "user",
            "content": message.content,
            "timestamp": getattr(message, "timestamp", None),
        })

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message: AssistantTurnStoppedMessage):
        transcript_turns.append({
            "role": "assistant",
            "content": message.content,
            "timestamp": getattr(message, "timestamp", None),
        })

    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        if not audio_params:
            audio_params["sample_rate"] = sample_rate
            audio_params["num_channels"] = num_channels
        audio_chunks.append(bytes(audio))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        await audiobuffer.start_recording()
        messages.append(
            {"role": "system", "content": "Say hello and briefly introduce yourself as the hotel concierge."}
        )
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await task.cancel()

        call_dir = RECORDINGS_DIR / call_id
        call_dir.mkdir(parents=True, exist_ok=True)

        transcript_path = call_dir / "transcript.json"
        with open(transcript_path, "w", encoding="utf-8") as f:
            json.dump(transcript_turns, f, indent=2)
        logger.info(f"Wrote transcript to {transcript_path}")

        if audio_chunks and audio_params:
            sample_rate = audio_params.get("sample_rate", 24000)
            num_channels = audio_params.get("num_channels", 1)
            audio_path = call_dir / "audio.wav"
            with wave.open(str(audio_path), "wb") as wf:
                wf.setnchannels(num_channels)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(b"".join(audio_chunks))
            logger.info(f"Wrote audio to {audio_path}")

    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)
    await runner.run(task)


async def bot(runner_args: RunnerArguments):
    """Entry point for Pipecat runner."""
    transport_params = {
        "daily": lambda: DailyParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
        ),
        "webrtc": lambda: TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
        ),
    }
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
