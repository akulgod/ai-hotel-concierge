"""Hotel Concierge Voice Agent runtime orchestration."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from dotenv import load_dotenv
from loguru import logger

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame, TTSUpdateSettingsFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    AssistantTurnStoppedMessage,
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
    UserTurnStoppedMessage,
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.daily.transport import DailyParams

from ai_hotel_concierge.call_context import (
    ParticipantContext,
    extract_participant_metadata,
    resolve_call_id,
)
from ai_hotel_concierge.call_details import append_call_details
from ai_hotel_concierge.callback_intent import classify_callback_intent
from ai_hotel_concierge.callbacks import append_callback_request
from ai_hotel_concierge.facts_prompt import build_concierge_system_prompt, load_hotel_facts
from ai_hotel_concierge.guest_profile import GuestProfile, resolve_guest_profile
from ai_hotel_concierge.language import detect_target_language_code
from ai_hotel_concierge.openai_llm import (
    create_openai_llm_service,
    openai_model_supports_tool_calling,
    resolve_openai_llm_model,
)
from ai_hotel_concierge.paths import (
    CALLBACK_REQUESTS_PATH,
    DEFAULT_CALL_START_PROFILE_PATH,
    ensure_runtime_dirs,
)
from ai_hotel_concierge.recordings import normalize_timestamp, persist_call_recording
from ai_hotel_concierge.sarvam_runtime import (
    choose_session_tts_speaker,
    create_sarvam_stt_service,
    create_sarvam_tts_service,
    resolve_sarvam_tts_model,
)


def _latest_turn_content(transcript_turns: list[dict[str, Any]], role: str) -> str:
    for turn in reversed(transcript_turns):
        if turn.get("role") != role:
            continue
        content = str(turn.get("content") or "").strip()
        if content:
            return content
    return ""


def _build_effective_guest_context(
    participant_context: ParticipantContext, guest_profile: GuestProfile | None
) -> tuple[str, str, list[str]]:
    profile = guest_profile or {}
    profile_guest_name = str(profile.get("guest_name", "")).strip()
    profile_room_number = str(profile.get("room_number", "")).strip()
    likes = [
        like.strip()
        for like in profile.get("likes", [])
        if isinstance(like, str) and like.strip()
    ]

    guest_name = profile_guest_name or participant_context["participant_name"].strip() or "Guest"
    room_number = profile_room_number or participant_context["room_number"].strip() or "unknown-room"
    return guest_name, room_number, likes


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments) -> None:
    """Build and run the concierge pipeline."""
    load_dotenv(override=True)
    logger.info("Starting hotel concierge bot")

    sarvam_key = os.getenv("SARVAM_API_KEY")
    if not sarvam_key:
        raise ValueError("SARVAM_API_KEY is required (set in .env)")
    openai_key = os.getenv("OPENAI_API_KEY")
    if not openai_key:
        raise ValueError("OPENAI_API_KEY is required (set in .env)")
    call_start_profile_path = os.getenv(
        "CALL_START_GUEST_PROFILE_PATH", str(DEFAULT_CALL_START_PROFILE_PATH)
    )

    ensure_runtime_dirs()
    llm_model = resolve_openai_llm_model()
    tool_calling_enabled = openai_model_supports_tool_calling(llm_model)
    facts = load_hotel_facts()
    system_content = build_concierge_system_prompt(facts, tool_calling_enabled=tool_calling_enabled)
    logger.info(
        "Using OpenAI LLM model '{}' (tool_calling_enabled={})",
        llm_model,
        tool_calling_enabled,
    )
    logger.info("LLM MODEL: {}", llm_model.upper())

    stt = create_sarvam_stt_service(api_key=sarvam_key)
    tts_model = resolve_sarvam_tts_model()
    selected_speaker = choose_session_tts_speaker(tts_model)
    tts = create_sarvam_tts_service(
        api_key=sarvam_key,
        model=tts_model,
        voice_id=selected_speaker,
        target_language_code="en-IN",
    )
    llm = create_openai_llm_service(api_key=openai_key, model=llm_model)

    call_id = resolve_call_id(transport, runner_args)
    participant_context: ParticipantContext = extract_participant_metadata(transport, runner_args)
    transcript_turns: list[dict[str, Any]] = []
    audio_chunks: list[bytes] = []
    audio_params: dict[str, Any] = {}
    current_tts_language = "en-IN"
    session_closed = False
    last_user_query = ""
    callback_logged_for_last_query = False
    callback_requested_for_call = False
    empty_response_retry_for_last_query = False
    callback_recovery_retry_for_last_query = False
    resolved_guest_profile: GuestProfile | None = None
    logger.info("Callback request storage path: {}", CALLBACK_REQUESTS_PATH)

    async def schedule_manager_callback_handler(params: FunctionCallParams) -> None:
        nonlocal callback_logged_for_last_query
        nonlocal callback_requested_for_call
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
        normalized_guest_name = (guest_name or "").strip()
        if (
            normalized_guest_name
            and normalized_guest_name.lower() != "guest"
            and not participant_context["participant_name"]
        ):
            participant_context["participant_name"] = normalized_guest_name
        append_callback_request(
            call_id=call_id,
            participant_id=participant_context["participant_id"],
            participant_name=participant_context["participant_name"],
            from_number=participant_context["from_number"],
            guest_name=guest_name,
            topic=topic,
            preferred_time_or_note=preferred_time_or_note,
        )
        callback_logged_for_last_query = True
        callback_requested_for_call = True
        await params.result_callback(
            {
                "scheduled": True,
                "message": "A manager will call the guest back.",
            }
        )

    tools = None
    if tool_calling_enabled:
        schedule_callback_schema = FunctionSchema(
            name="schedule_manager_callback",
            description=(
                "Schedule a manager to call the guest back when the question is not "
                "covered by hotel facts."
            ),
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
            "Model '{}' does not support tool calling. Running without callback tool registration.",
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
        nonlocal empty_response_retry_for_last_query
        nonlocal callback_recovery_retry_for_last_query

        detected_language = detect_target_language_code(message.content)
        if detected_language != current_tts_language:
            current_tts_language = detected_language
            await task.queue_frames(
                [TTSUpdateSettingsFrame(settings={"target_language_code": current_tts_language})]
            )
            logger.info("Updated TTS language to {}", current_tts_language)

        last_user_query = message.content or ""
        callback_logged_for_last_query = False
        empty_response_retry_for_last_query = False
        callback_recovery_retry_for_last_query = False
        transcript_turns.append(
            {
                "role": "user",
                "content": message.content,
                "timestamp": normalize_timestamp(getattr(message, "timestamp", None)),
            }
        )

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message: AssistantTurnStoppedMessage):
        nonlocal callback_logged_for_last_query
        nonlocal callback_requested_for_call
        nonlocal empty_response_retry_for_last_query
        nonlocal callback_recovery_retry_for_last_query

        assistant_text = (message.content or "").strip()

        transcript_turns.append(
            {
                "role": "assistant",
                "content": message.content,
                "timestamp": normalize_timestamp(getattr(message, "timestamp", None)),
            }
        )
        if assistant_text == "" and last_user_query and not empty_response_retry_for_last_query:
            empty_response_retry_for_last_query = True
            logger.warning(
                "Assistant returned empty response; retrying generation for call_id={} topic={}",
                call_id,
                last_user_query.strip(),
            )
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Your previous response was empty. "
                        "Respond now to the guest's last question. "
                        "If it is unsupported, clearly say no and say exactly: "
                        "A manager will call you back."
                    ),
                }
            )
            await task.queue_frames([LLMRunFrame()])
            return

        should_run_intent_check = (
            not callback_logged_for_last_query and bool(last_user_query.strip())
        )
        if not should_run_intent_check:
            return

        callback_intent = await asyncio.to_thread(
            classify_callback_intent,
            api_key=openai_key,
            model=llm_model,
            facts=facts,
            latest_user_query=last_user_query,
            latest_assistant_response=assistant_text,
            participant_name=participant_context["participant_name"] or "Guest",
        )
        if callback_intent["marker"] != "CALLBACK_REQUIRED":
            return

        if tool_calling_enabled and not callback_recovery_retry_for_last_query:
            callback_recovery_retry_for_last_query = True
            logger.info(
                "Callback required but tool call was missing; issuing one recovery retry "
                "for call_id={}",
                call_id,
            )
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "You must now call the schedule_manager_callback tool. "
                        f"Use guest_name={json.dumps(callback_intent['guest_name'])}, "
                        f"topic={json.dumps(callback_intent['topic'])}, "
                        "preferred_time_or_note="
                        f"{json.dumps(callback_intent['preferred_time_or_note'])}. "
                        "After tool call, reply briefly that a manager will call back."
                    ),
                }
            )
            await task.queue_frames([LLMRunFrame()])
            return

        logger.info(
            "Persisting callback from LLM intent fallback: call_id={} topic={}",
            call_id,
            callback_intent["topic"].strip(),
        )
        append_callback_request(
            call_id=call_id,
            participant_id=participant_context["participant_id"],
            participant_name=participant_context["participant_name"],
            from_number=participant_context["from_number"],
            guest_name=callback_intent["guest_name"] or "Guest",
            topic=callback_intent["topic"] or last_user_query,
            preferred_time_or_note=callback_intent["preferred_time_or_note"],
        )
        callback_logged_for_last_query = True
        callback_requested_for_call = True

    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        if not audio_params:
            audio_params["sample_rate"] = sample_rate
            audio_params["num_channels"] = num_channels
        audio_chunks.append(bytes(audio))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        nonlocal resolved_guest_profile
        participant_context.update(extract_participant_metadata(transport, runner_args, client))
        resolved_guest_profile = resolve_guest_profile(
            call_start_body=getattr(runner_args, "body", {}),
            fallback_path=call_start_profile_path,
        )
        effective_guest_name, effective_room_number, effective_likes = _build_effective_guest_context(
            participant_context, resolved_guest_profile
        )
        if not participant_context["participant_name"] and effective_guest_name != "Guest":
            participant_context["participant_name"] = effective_guest_name
        if not participant_context["room_number"] and effective_room_number != "unknown-room":
            participant_context["room_number"] = effective_room_number
        logger.info(
            "Client connected: participant_id={} participant_name={} from_number={} room_number={}",
            participant_context["participant_id"],
            participant_context["participant_name"] or "-",
            participant_context["from_number"] or "-",
            participant_context["room_number"] or "-",
        )
        personalization_profile = {
            "room_number": effective_room_number,
            "guest_name": effective_guest_name,
            "likes": effective_likes,
        }
        messages.append(
            {
                "role": "system",
                "content": (
                    "Call-start guest profile for personalization only (not factual authority): "
                    f"{json.dumps(personalization_profile, ensure_ascii=False)}. "
                    "Use this only to tailor tone and recommendations already covered by FACTS. "
                    "Do not invent details not present in FACTS. "
                    "If the request is unsupported, follow callback workflow."
                ),
            }
        )
        await audiobuffer.start_recording()
        messages.append(
            {
                "role": "user",
                "content": (
                    "For your first line, reply with exactly this sentence and nothing else: "
                    "Front desk, how may I help you?"
                ),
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
        persist_call_recording(
            call_id=call_id,
            transcript_turns=transcript_turns,
            audio_chunks=audio_chunks,
            audio_params=audio_params,
            participant_name=participant_context["participant_name"] or "Guest",
            room_number=participant_context["room_number"] or "unknown-room",
        )
        effective_guest_name, effective_room_number, _ = _build_effective_guest_context(
            participant_context, resolved_guest_profile
        )
        append_call_details(
            room_number=effective_room_number,
            guest_name=effective_guest_name,
            query=_latest_turn_content(transcript_turns, "user"),
            resolution_provided=_latest_turn_content(transcript_turns, "assistant"),
            callback_requested=callback_requested_for_call,
            transcript=list(transcript_turns),
        )

    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)
    await runner.run(task)


async def bot(runner_args: RunnerArguments) -> None:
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
