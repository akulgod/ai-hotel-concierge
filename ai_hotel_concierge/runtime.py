"""Hotel Concierge Voice Agent runtime orchestration."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from typing import Any

from dotenv import load_dotenv
from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame, MetricsFrame, TTSUpdateSettingsFrame
from pipecat.metrics.metrics import LLMUsageMetricsData, TTFBMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed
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
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.daily.transport import DailyParams

from ai_hotel_concierge.call_context import (
    ParticipantContext,
    extract_participant_metadata,
    resolve_call_id,
)
from ai_hotel_concierge.call_summary import summarize_call_needs_and_resolution
from ai_hotel_concierge.callback_intent import classify_callback_intent
from ai_hotel_concierge.callbacks import append_aggregated_callback_request
from ai_hotel_concierge.db.connection import close_pool, get_pool
from ai_hotel_concierge.db.repository import (
    insert_call,
    insert_call_action,
    insert_call_messages,
    insert_call_recording,
    insert_model_invocations,
)
from ai_hotel_concierge.facts_prompt import build_concierge_system_prompt, load_hotel_facts
from ai_hotel_concierge.guest_profile import GuestProfile, resolve_guest_profile
from ai_hotel_concierge.language import detect_target_language_code, get_language_display_name
from ai_hotel_concierge.openai_llm import (
    create_openai_llm_service,
    resolve_openai_llm_model,
    resolve_openai_utility_model,
)
from ai_hotel_concierge.paths import (
    CALLBACK_REQUESTS_PATH,
    DEFAULT_CALL_START_PROFILE_PATH,
    ensure_runtime_dirs,
)
from ai_hotel_concierge.recordings import normalize_timestamp, persist_audio_only
from ai_hotel_concierge.sarvam_runtime import (
    choose_session_tts_speaker,
    create_sarvam_stt_service,
    create_sarvam_tts_service,
    resolve_sarvam_tts_model,
)


class LLMTokenTracker(BaseObserver):
    """Pipecat observer that accumulates LLM token usage and TTFB across all turns."""

    def __init__(self) -> None:
        super().__init__()
        self.total_prompt_tokens: int = 0
        self.total_completion_tokens: int = 0
        self._ttfb_ms: list[float] = []

    @property
    def avg_latency_ms(self) -> int:
        if not self._ttfb_ms:
            return 0
        return int(sum(self._ttfb_ms) / len(self._ttfb_ms))

    async def on_push_frame(self, data: FramePushed) -> None:
        if not isinstance(data.frame, MetricsFrame):
            return
        for metric in data.frame.data:
            if isinstance(metric, LLMUsageMetricsData):
                usage = metric.value
                self.total_prompt_tokens += usage.prompt_tokens
                self.total_completion_tokens += usage.completion_tokens
            elif isinstance(metric, TTFBMetricsData) and "LLM" in metric.processor:
                # value is in seconds; convert to ms
                self._ttfb_ms.append(metric.value * 1000)


def _append_unique_topic(topics: list[str], topic: str) -> None:
    normalized = (topic or "").strip()
    if not normalized:
        return
    seen = {item.casefold() for item in topics}
    if normalized.casefold() in seen:
        return
    topics.append(normalized)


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
    utility_model = resolve_openai_utility_model()
    context_max_turns = int(os.getenv("LLM_CONTEXT_MAX_TURNS", "10"))
    facts = load_hotel_facts()
    system_content = build_concierge_system_prompt(facts)
    logger.info("Using OpenAI LLM model '{}'", llm_model)
    logger.info("LLM MODEL: {}", llm_model.upper())
    logger.info("Using OpenAI utility model '{}' for callback intent and call summary", utility_model)
    logger.info("LLM context sliding window: {} turns", context_max_turns)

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
    pending_callback_topics: list[str] = []
    callback_requested_by_guest = False
    critical_unresolved_seen = False
    callback_cancelled_by_guest = False
    empty_response_retry_for_last_query = False
    resolved_guest_profile: GuestProfile | None = None
    call_start_time: datetime | None = None
    callback_intent_tokens: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
    callback_intent_latency_ms_total: int = 0
    callback_intent_count: int = 0
    call_summary_tokens: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
    call_summary_latency_ms: int = 0
    llm_token_tracker = LLMTokenTracker()
    logger.info("Callback request storage path: {}", CALLBACK_REQUESTS_PATH)

    messages = [{"role": "system", "content": system_content}]
    context = LLMContext(messages=messages)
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
    task.add_observer(llm_token_tracker)

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message: UserTurnStoppedMessage):
        nonlocal current_tts_language
        nonlocal last_user_query
        nonlocal empty_response_retry_for_last_query

        detected_language = detect_target_language_code(message.content)
        if detected_language != current_tts_language:
            current_tts_language = detected_language
            await task.queue_frames(
                [TTSUpdateSettingsFrame(settings={"target_language_code": current_tts_language})]
            )
            lang_name = get_language_display_name(detected_language)
            messages.append(
                {
                    "role": "system",
                    "content": (
                        f"The guest just switched to {lang_name}. "
                        f"Respond in {lang_name} for this turn."
                    ),
                }
            )
            logger.info("Updated TTS language to {}", current_tts_language)

        last_user_query = message.content or ""
        empty_response_retry_for_last_query = False
        transcript_turns.append(
            {
                "role": "user",
                "content": message.content,
                "timestamp": normalize_timestamp(getattr(message, "timestamp", None)),
            }
        )

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message: AssistantTurnStoppedMessage):
        nonlocal callback_requested_by_guest
        nonlocal critical_unresolved_seen
        nonlocal callback_cancelled_by_guest
        nonlocal empty_response_retry_for_last_query
        nonlocal callback_intent_latency_ms_total
        nonlocal callback_intent_count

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
                        "If it is unsupported, politely decline. "
                        "Only mention manager callback if the guest requested it "
                        "or the issue is critical unresolved."
                    ),
                }
            )
            await task.queue_frames([LLMRunFrame()])
            return

        if not last_user_query.strip():
            return

        callback_result = await asyncio.to_thread(
            classify_callback_intent,
            api_key=openai_key,
            model=utility_model,
            latest_user_query=last_user_query,
            latest_assistant_response=assistant_text,
            participant_name=participant_context["participant_name"] or "Guest",
        )
        callback_intent = callback_result["intent"]
        intent_usage = callback_result["token_usage"]
        callback_intent_tokens["prompt_tokens"] += intent_usage["prompt_tokens"]
        callback_intent_tokens["completion_tokens"] += intent_usage["completion_tokens"]
        callback_intent_latency_ms_total += callback_result.get("latency_ms", 0)
        callback_intent_count += 1

        if callback_intent["cancel_callback"]:
            callback_cancelled_by_guest = True
            callback_requested_by_guest = False
            critical_unresolved_seen = False
            pending_callback_topics.clear()
            logger.info("Guest declined manager callback; cleared pending callback topics.")
            return

        if callback_intent["marker"] != "CALLBACK_REQUIRED":
            return

        callback_cancelled_by_guest = False
        callback_requested_by_guest = (
            callback_requested_by_guest or callback_intent["requested_by_guest"]
        )
        critical_unresolved_seen = (
            critical_unresolved_seen or callback_intent["is_critical_unresolved"]
        )
        callback_topic = callback_intent["topic"] or last_user_query.strip()
        _append_unique_topic(pending_callback_topics, callback_topic)
        logger.info(
            "Queued callback topic for end-of-call scheduling: call_id={} total_topics={}",
            call_id,
            len(pending_callback_topics),
        )

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def _prune_context(aggregator, message: AssistantTurnStoppedMessage):
        # Sliding-window pruning: keep messages[0:2] (pinned system prompts) + last N turn-pairs.
        window_size = context_max_turns * 2
        if len(messages) > 2 + window_size:
            del messages[2:-window_size]

    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        if not audio_params:
            audio_params["sample_rate"] = sample_rate
            audio_params["num_channels"] = num_channels
        audio_chunks.append(bytes(audio))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        nonlocal resolved_guest_profile
        nonlocal call_start_time
        call_start_time = datetime.now(timezone.utc)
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
                    "For unsupported non-critical requests, politely decline without manager escalation. "
                    "Only mention manager callback when the guest asks for it or the issue is critical unresolved."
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
        nonlocal call_summary_tokens
        nonlocal call_summary_latency_ms
        if session_closed:
            return
        session_closed = True
        call_end_time = datetime.now(timezone.utc)
        logger.info("Client disconnected")
        await audiobuffer.stop_recording()
        await task.cancel()
        effective_guest_name, effective_room_number, _ = _build_effective_guest_context(
            participant_context, resolved_guest_profile
        )
        should_schedule_callback = bool(pending_callback_topics) and not callback_cancelled_by_guest
        final_callback_topics = list(pending_callback_topics) if should_schedule_callback else []
        summary_result = await asyncio.to_thread(
            summarize_call_needs_and_resolution,
            api_key=openai_key,
            model=utility_model,
            transcript_turns=transcript_turns,
            facts=facts,
            callback_topics=final_callback_topics,
            callback_requested=should_schedule_callback,
            guest_name=effective_guest_name,
            room_number=effective_room_number,
        )
        summary = summary_result["summary"]
        call_summary_tokens = summary_result["token_usage"]
        call_summary_latency_ms = summary_result.get("latency_ms", 0)

        # Persist audio WAV locally and get the file path
        audio_path = persist_audio_only(
            call_id=call_id,
            audio_chunks=audio_chunks,
            audio_params=audio_params,
            participant_name=effective_guest_name,
            room_number=effective_room_number,
        )

        # Persist callback record to local JSON (backward compat)
        if should_schedule_callback:
            append_aggregated_callback_request(
                call_id=call_id,
                participant_id=participant_context["participant_id"],
                participant_name=participant_context["participant_name"] or effective_guest_name,
                from_number=participant_context["from_number"],
                guest_name=effective_guest_name,
                topics=final_callback_topics,
                requested_by_guest=callback_requested_by_guest,
                critical_unresolved=critical_unresolved_seen,
            )

        # --- Database persistence ---
        pool = await get_pool()
        if pool is None:
            logger.warning("No DB pool available; skipping database writes for call_id={}", call_id)
        else:
            effective_start = call_start_time or call_end_time

            await insert_call(
                pool,
                call_id=call_id,
                room_number=effective_room_number,
                call_start_time=effective_start,
                call_end_time=call_end_time,
                handled_by=llm_model,
                status="completed",
                primary_intent=summary["query"],
                resolution_summary=summary["resolution_provided"],
                callback_requested=should_schedule_callback,
            )
            await insert_call_messages(
                pool,
                call_id=call_id,
                transcript_turns=transcript_turns,
            )
            await insert_call_recording(
                pool,
                call_id=call_id,
                audio_path=audio_path,
                transcript_turns=transcript_turns,
            )

            # Build model invocation records
            stt_output_chars = sum(
                len(t.get("content", "") or "")
                for t in transcript_turns
                if t.get("role") == "user"
            )
            tts_input_chars = sum(
                len(t.get("content", "") or "")
                for t in transcript_turns
                if t.get("role") == "assistant"
            )
            avg_callback_latency_ms = (
                callback_intent_latency_ms_total // callback_intent_count
                if callback_intent_count > 0
                else 0
            )
            invocations = [
                {
                    "model_type": "main_llm",
                    "model_name": llm_model,
                    "input_tokens": llm_token_tracker.total_prompt_tokens,
                    "output_tokens": llm_token_tracker.total_completion_tokens,
                    "latency_ms": llm_token_tracker.avg_latency_ms,
                    "cost_estimate": 0.0,
                },
                {
                    "model_type": "callback_intent",
                    "model_name": utility_model,
                    "input_tokens": callback_intent_tokens["prompt_tokens"],
                    "output_tokens": callback_intent_tokens["completion_tokens"],
                    "latency_ms": avg_callback_latency_ms,
                    "cost_estimate": 0.0,
                },
                {
                    "model_type": "call_summary",
                    "model_name": utility_model,
                    "input_tokens": call_summary_tokens["prompt_tokens"],
                    "output_tokens": call_summary_tokens["completion_tokens"],
                    "latency_ms": call_summary_latency_ms,
                    "cost_estimate": 0.0,
                },
                {
                    "model_type": "stt",
                    "model_name": "saaras:v3",
                    "input_tokens": 0,
                    "output_tokens": stt_output_chars,
                    "latency_ms": 0,
                    "cost_estimate": 0.0,
                },
                {
                    "model_type": "tts",
                    "model_name": f"{tts_model}-{selected_speaker}",
                    "input_tokens": tts_input_chars,
                    "output_tokens": 0,
                    "latency_ms": 0,
                    "cost_estimate": 0.0,
                },
            ]
            await insert_model_invocations(
                pool,
                call_id=call_id,
                invocations=invocations,
            )
            if should_schedule_callback:
                await insert_call_action(
                    pool,
                    call_id=call_id,
                    department="front_desk",
                    action_type="manager_callback",
                    extracted_details={
                        "topics": final_callback_topics,
                        "requested_by_guest": callback_requested_by_guest,
                        "critical_unresolved": critical_unresolved_seen,
                        "guest_name": effective_guest_name,
                    },
                    idempotency_key=f"{call_id}:manager_callback",
                )

            await close_pool()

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
