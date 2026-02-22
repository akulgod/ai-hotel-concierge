"""
Hotel Concierge Voice Agent — Pipecat pipeline with Sarvam STT/TTS/LLM and Daily.co transport.

Run: uv run bot.py
Then open the URL shown (e.g. http://localhost:7860/client) to talk to the concierge.
"""

import json
import os
import random
import re
import uuid
import wave
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv
from loguru import logger

# Defer heavy imports until after env load
load_dotenv(override=True)

logger.info("Loading pipeline components...")
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame
from pipecat.frames.frames import TTSUpdateSettingsFrame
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
from pipecat.runner.utils import create_transport, get_transport_client_id
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService, get_speakers_for_model
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.daily.transport import DailyParams
from sarvam_llm import (
    create_sarvam_llm_service,
    resolve_sarvam_llm_model,
    sarvam_model_supports_tool_calling,
)

logger.info("Pipeline components loaded")

# Paths
PROJECT_ROOT = Path(__file__).resolve().parent
HOTEL_FACTS_PATH = PROJECT_ROOT / "hotel-facts.json"
SYSTEM_PROMPT_TEMPLATE_PATH = PROJECT_ROOT / "prompts" / "concierge_system_instructions.txt"
DATA_DIR = PROJECT_ROOT / "data"
CALLBACK_REQUESTS_PATH = DATA_DIR / "callback_requests.json"
RECORDINGS_DIR = PROJECT_ROOT / "recordings"
DEFAULT_TTS_MODEL = "bulbul:v3"
DEFAULT_TTS_SPEAKER = "shubh"
_LAST_TTS_SPEAKER: str | None = None


def _load_hotel_facts() -> dict:
    if not HOTEL_FACTS_PATH.exists():
        raise FileNotFoundError(f"Hotel facts file not found: {HOTEL_FACTS_PATH}")

    try:
        with open(HOTEL_FACTS_PATH, encoding="utf-8") as f:
            facts = json.load(f)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Hotel facts JSON is invalid: {HOTEL_FACTS_PATH}") from exc

    if not isinstance(facts, dict) or not facts:
        raise ValueError(f"Hotel facts must be a non-empty JSON object: {HOTEL_FACTS_PATH}")

    logger.info(
        "Loaded hotel facts from {} with sections: {}",
        HOTEL_FACTS_PATH,
        ", ".join(sorted(facts.keys())),
    )
    return facts


def _load_system_prompt_template() -> str:
    if not SYSTEM_PROMPT_TEMPLATE_PATH.exists():
        raise FileNotFoundError(f"System prompt template not found: {SYSTEM_PROMPT_TEMPLATE_PATH}")

    with open(SYSTEM_PROMPT_TEMPLATE_PATH, encoding="utf-8") as f:
        template = f.read().strip()

    if "{{FACTS_JSON}}" not in template or "{{CALLBACK_INSTRUCTION}}" not in template:
        raise ValueError(
            "System prompt template must include {{FACTS_JSON}} and {{CALLBACK_INSTRUCTION}} placeholders."
        )
    return template


def _build_concierge_system_prompt(facts: dict, tool_calling_enabled: bool) -> str:
    facts_text = json.dumps(facts, indent=2, ensure_ascii=False)
    callback_instruction = (
        "Say politely that you will have a manager call them back, then call the schedule_manager_callback tool "
        "with the guest's name (if they gave it), the topic they asked about, and any preferred time or note they mentioned."
        if tool_calling_enabled
        else "Say politely that you will have a manager call them back and ask for their name and preferred callback time."
    )
    template = _load_system_prompt_template()
    return (
        template.replace("{{FACTS_JSON}}", facts_text).replace("{{CALLBACK_INSTRUCTION}}", callback_instruction)
    )


def _get_sarvam_headers() -> dict:
    key = os.getenv("SARVAM_API_KEY") or ""
    return {"api-subscription-key": key}


def _resolve_sarvam_tts_model() -> str:
    return os.getenv("SARVAM_TTS_MODEL", DEFAULT_TTS_MODEL)


def _choose_session_tts_speaker(tts_model: str) -> str:
    global _LAST_TTS_SPEAKER

    forced_speaker = os.getenv("SARVAM_TTS_SPEAKER")
    if forced_speaker:
        logger.info(
            "Using forced TTS speaker '{}' from SARVAM_TTS_SPEAKER for model '{}'",
            forced_speaker,
            tts_model,
        )
        _LAST_TTS_SPEAKER = forced_speaker
        return forced_speaker

    speakers = get_speakers_for_model(tts_model)
    if not speakers:
        logger.warning(
            "No speaker list returned for model '{}'; falling back to '{}'",
            tts_model,
            DEFAULT_TTS_SPEAKER,
        )
        _LAST_TTS_SPEAKER = DEFAULT_TTS_SPEAKER
        return DEFAULT_TTS_SPEAKER

    pool = [speaker for speaker in speakers if speaker != _LAST_TTS_SPEAKER]
    if not pool:
        pool = speakers

    selected = random.SystemRandom().choice(pool)
    _LAST_TTS_SPEAKER = selected
    logger.info(
        "Selected session TTS speaker '{}' for model '{}' (available_speakers={})",
        selected,
        tts_model,
        len(speakers),
    )
    return selected


def _detect_target_language_code(text: str) -> str:
    """Detect likely language from script and map to Sarvam TTS target_language_code."""
    if not text:
        return "en-IN"

    for ch in text:
        code = ord(ch)
        if 0x0980 <= code <= 0x09FF:  # Bengali
            return "bn-IN"
        if 0x0A00 <= code <= 0x0A7F:  # Gurmukhi (Punjabi)
            return "pa-IN"
        if 0x0A80 <= code <= 0x0AFF:  # Gujarati
            return "gu-IN"
        if 0x0B00 <= code <= 0x0B7F:  # Odia
            return "od-IN"
        if 0x0B80 <= code <= 0x0BFF:  # Tamil
            return "ta-IN"
        if 0x0C00 <= code <= 0x0C7F:  # Telugu
            return "te-IN"
        if 0x0C80 <= code <= 0x0CFF:  # Kannada
            return "kn-IN"
        if 0x0D00 <= code <= 0x0D7F:  # Malayalam
            return "ml-IN"
        if 0x0900 <= code <= 0x097F:  # Devanagari (Hindi/Marathi)
            # Heuristic: treat Devanagari as Hindi for TTS selection.
            return "hi-IN"

    return "en-IN"


def _ensure_dirs():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)


def _sanitize_identifier(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "")
    return cleaned.strip("-_.")[:120]


def _extract_call_id_from_body(body: Any) -> str:
    if hasattr(body, "model_dump"):
        body = body.model_dump()
    if not isinstance(body, dict):
        return ""

    for key in ("call_id", "callId", "CallUUID", "call_uuid", "callSid"):
        value = body.get(key)
        if value:
            return str(value)

    dialin = body.get("dialin_settings")
    if hasattr(dialin, "model_dump"):
        dialin = dialin.model_dump()
    if isinstance(dialin, dict):
        for key in ("call_id", "callId"):
            value = dialin.get(key)
            if value:
                return str(value)

    return ""


def _extract_room_name(room_url: str) -> str:
    if not room_url:
        return ""
    path = urlparse(room_url).path.strip("/")
    if not path:
        return ""
    segments = [segment for segment in path.split("/") if segment]
    return segments[-1] if segments else ""


def _resolve_call_id(transport: BaseTransport, runner_args: RunnerArguments) -> str:
    body_call_id = _sanitize_identifier(_extract_call_id_from_body(getattr(runner_args, "body", None)))
    if body_call_id:
        return body_call_id

    room_name = _sanitize_identifier(_extract_room_name(getattr(transport, "room_url", "")))
    if room_name:
        return f"daily-{room_name}"

    return uuid.uuid4().hex


def _extract_participant_metadata(
    transport: BaseTransport, runner_args: RunnerArguments, client: Any | None = None
) -> dict[str, str]:
    metadata = {
        "participant_id": "",
        "participant_name": "",
        "from_number": "",
    }

    body = getattr(runner_args, "body", {})
    if hasattr(body, "model_dump"):
        body = body.model_dump()
    if isinstance(body, dict):
        for key in ("from_number", "from", "From", "caller", "caller_number"):
            value = body.get(key)
            if value:
                metadata["from_number"] = str(value)
                break

        dialin = body.get("dialin_settings")
        if hasattr(dialin, "model_dump"):
            dialin = dialin.model_dump()
        if isinstance(dialin, dict):
            dialin_from = dialin.get("From") or dialin.get("from")
            if dialin_from:
                metadata["from_number"] = str(dialin_from)

    if isinstance(client, dict):
        participant_id = client.get("id") or client.get("participantId")
        if participant_id:
            metadata["participant_id"] = str(participant_id)

        info = client.get("info") if isinstance(client.get("info"), dict) else {}
        participant_name = (
            client.get("name")
            or client.get("userName")
            or client.get("user_name")
            or client.get("username")
            or info.get("userName")
            or info.get("name")
            or info.get("displayName")
        )
        if participant_name:
            metadata["participant_name"] = str(participant_name)

        from_number = (
            client.get("From")
            or client.get("from")
            or client.get("phone")
            or client.get("phoneNumber")
            or client.get("phone_number")
        )
        if from_number:
            metadata["from_number"] = str(from_number)

    if not metadata["participant_id"] and client is not None:
        extracted_id = get_transport_client_id(transport, client)
        if extracted_id:
            metadata["participant_id"] = str(extracted_id)

    if not metadata["participant_id"]:
        metadata["participant_id"] = "web_guest"

    return metadata


def _append_callback_request(
    call_id: str,
    participant_id: str,
    participant_name: str,
    from_number: str,
    guest_name: str,
    topic: str,
    preferred_time_or_note: str,
):
    _ensure_dirs()
    from datetime import datetime

    logger.info(
        "Scheduling manager callback: call_id={} participant_id={} guest_name={} topic={} preferred_time_or_note={}",
        call_id,
        participant_id or "-",
        guest_name or "Guest",
        (topic or "-").strip(),
        (preferred_time_or_note or "-").strip(),
    )

    record = {
        "call_id": call_id,
        "participant_id": participant_id,
        "participant_name": participant_name,
        "from_number": from_number,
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
    logger.info(
        "Manager callback persisted to {} (total_requests={})",
        CALLBACK_REQUESTS_PATH,
        len(existing),
    )


def _normalize_timestamp(value: Any) -> str | int | float | None:
    if value is None:
        return None
    if isinstance(value, (str, int, float)):
        return value
    return str(value)


def _assistant_requested_callback(text: str) -> bool:
    lowered = (text or "").lower()
    indicators = (
        "manager will call",
        "manager can call",
        "call you back",
        "callback",
        "call back",
    )
    return any(indicator in lowered for indicator in indicators)


def _user_requested_manager_callback(text: str) -> bool:
    lowered = (text or "").lower()
    indicators = (
        "manager callback",
        "callback",
        "call back",
        "call me back",
        "manager call",
        "manager to call",
        "speak to manager",
        "talk to manager",
    )
    return any(indicator in lowered for indicator in indicators)


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    """Build and run the concierge pipeline."""
    logger.info("Starting hotel concierge bot")

    sarvam_key = os.getenv("SARVAM_API_KEY")
    if not sarvam_key:
        raise ValueError("SARVAM_API_KEY is required (set in .env)")

    _ensure_dirs()
    llm_model = resolve_sarvam_llm_model()
    tool_calling_enabled = sarvam_model_supports_tool_calling(llm_model)
    facts = _load_hotel_facts()
    system_content = _build_concierge_system_prompt(facts, tool_calling_enabled=tool_calling_enabled)
    logger.info(
        "Using Sarvam LLM model '{}' (tool_calling_enabled={})",
        llm_model,
        tool_calling_enabled,
    )

    stt = SarvamSTTService(
        api_key=sarvam_key,
        model="saaras:v3",
        mode="transcribe",
        language="unknown",
    )
    tts_model = _resolve_sarvam_tts_model()
    selected_speaker = _choose_session_tts_speaker(tts_model)
    tts = SarvamTTSService(
        api_key=sarvam_key,
        target_language_code="en-IN",
        model=tts_model,
        voice_id=selected_speaker,
    )
    llm = create_sarvam_llm_service(
        api_key=sarvam_key,
        default_headers=_get_sarvam_headers(),
        model=llm_model,
    )

    call_id = _resolve_call_id(transport, runner_args)
    participant_context = _extract_participant_metadata(transport, runner_args)
    transcript_turns: list[dict] = []
    audio_chunks: list[bytes] = []
    audio_params: dict = {}
    current_tts_language = "en-IN"
    session_closed = False
    last_user_query = ""
    callback_logged_for_last_query = False
    user_requested_callback_for_last_query = False
    logger.info("Callback request storage path: {}", CALLBACK_REQUESTS_PATH)

    async def schedule_manager_callback_handler(params: FunctionCallParams):
        nonlocal callback_logged_for_last_query
        args = params.arguments
        guest_name = args.get("guest_name", "Guest")
        topic = args.get("topic", "")
        preferred_time_or_note = args.get("preferred_time_or_note", "")
        logger.info(
            "LLM tool call schedule_manager_callback received: call_id={} guest_name={} topic={}",
            call_id,
            guest_name or "Guest",
            (topic or "-").strip(),
        )
        _append_callback_request(
            call_id=call_id,
            participant_id=participant_context["participant_id"],
            participant_name=participant_context["participant_name"],
            from_number=participant_context["from_number"],
            guest_name=guest_name,
            topic=topic,
            preferred_time_or_note=preferred_time_or_note,
        )
        callback_logged_for_last_query = True
        await params.result_callback({
            "scheduled": True,
            "message": "A manager will call the guest back.",
        })

    tools = None
    if tool_calling_enabled:
        schedule_callback_schema = FunctionSchema(
            name="schedule_manager_callback",
            description="Schedule a manager to call the guest back when the question is not covered by hotel facts.",
            properties={
                "guest_name": {
                    "type": "string",
                    "description": "Guest's name if they provided it, otherwise empty or 'Guest'.",
                },
                "topic": {
                    "type": "string",
                    "description": "What the guest asked about or needs help with.",
                },
                "preferred_time_or_note": {
                    "type": "string",
                    "description": "Any preferred callback time or note the guest mentioned.",
                },
            },
            required=["guest_name", "topic", "preferred_time_or_note"],
        )
        tools = ToolsSchema(standard_tools=[schedule_callback_schema])
        llm.register_function("schedule_manager_callback", schedule_manager_callback_handler)
    else:
        logger.warning(
            "Model '{}' does not support tool calling. Running without tools and using callback phrase detection fallback.",
            llm_model,
        )

    messages = [{"role": "system", "content": system_content}]
    context = LLMContext(messages=messages, tools=tools) if tools else LLMContext(messages=messages)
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
        nonlocal callback_logged_for_last_query
        nonlocal current_tts_language
        nonlocal last_user_query
        nonlocal user_requested_callback_for_last_query
        detected_language = _detect_target_language_code(message.content)
        if detected_language != current_tts_language:
            current_tts_language = detected_language
            await task.queue_frames(
                [TTSUpdateSettingsFrame(settings={"target_language_code": current_tts_language})]
            )
            logger.info(f"Updated TTS language to {current_tts_language}")

        last_user_query = message.content or ""
        callback_logged_for_last_query = False
        user_requested_callback_for_last_query = _user_requested_manager_callback(last_user_query)
        transcript_turns.append({
            "role": "user",
            "content": message.content,
            "timestamp": _normalize_timestamp(getattr(message, "timestamp", None)),
        })

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message: AssistantTurnStoppedMessage):
        nonlocal callback_logged_for_last_query, user_requested_callback_for_last_query
        transcript_turns.append({
            "role": "assistant",
            "content": message.content,
            "timestamp": _normalize_timestamp(getattr(message, "timestamp", None)),
        })
        should_write_fallback_callback = (
            not callback_logged_for_last_query
            and last_user_query
            and (
                user_requested_callback_for_last_query
                or (not tool_calling_enabled and _assistant_requested_callback(message.content))
            )
        )

        if should_write_fallback_callback:
            fallback_reason = (
                "user explicitly requested manager callback"
                if user_requested_callback_for_last_query
                else "assistant callback phrase detection"
            )
            logger.info(
                "Fallback callback persistence triggered: call_id={} reason={} topic={}",
                call_id,
                fallback_reason,
                last_user_query.strip(),
            )
            _append_callback_request(
                call_id=call_id,
                participant_id=participant_context["participant_id"],
                participant_name=participant_context["participant_name"],
                from_number=participant_context["from_number"],
                guest_name="Guest",
                topic=last_user_query,
                preferred_time_or_note="",
            )
            callback_logged_for_last_query = True

    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        if not audio_params:
            audio_params["sample_rate"] = sample_rate
            audio_params["num_channels"] = num_channels
        audio_chunks.append(bytes(audio))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        participant_context.update(_extract_participant_metadata(transport, runner_args, client))
        logger.info(
            "Client connected: participant_id={} participant_name={} from_number={}",
            participant_context["participant_id"],
            participant_context["participant_name"] or "-",
            participant_context["from_number"] or "-",
        )
        await audiobuffer.start_recording()
        messages.append(
            {
                "role": "user",
                "content": "For your first line, reply with exactly this sentence and nothing else: Front desk, how may I help you?",
            }
        )
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        nonlocal session_closed
        if session_closed:
            return
        session_closed = True
        logger.info("Client disconnected")
        await audiobuffer.stop_recording()
        await task.cancel()

        call_dir = RECORDINGS_DIR / call_id
        call_dir.mkdir(parents=True, exist_ok=True)

        transcript_path = call_dir / "transcript.json"
        with open(transcript_path, "w", encoding="utf-8") as f:
            json.dump(transcript_turns, f, indent=2, ensure_ascii=False)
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
