"""ConciergeSession: owns all per-call mutable state and pipeline event handlers."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from pipecat.frames.frames import LLMRunFrame, MetricsFrame, TTSUpdateSettingsFrame
from pipecat.metrics.metrics import LLMUsageMetricsData, TTFBMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.transcriptions.language import Language
from pipecat.pipeline.task import PipelineTask
from pipecat.processors.aggregators.llm_response_universal import (
    AssistantTurnStoppedMessage,
    UserTurnStoppedMessage,
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.runner.types import RunnerArguments

from ai_hotel_concierge.pricing import (
    compute_llm_cost_inr,
    compute_stt_cost_inr,
    compute_tts_cost_inr,
    GEMINI_TTS_AUDIO_TOKENS_PER_SECOND,
)
from ai_hotel_concierge.call_context import (
    ParticipantContext,
    extract_participant_metadata,
)
from ai_hotel_concierge.call_summary import summarize_call_needs_and_resolution
from ai_hotel_concierge.callback_intent import classify_callback_intent
from ai_hotel_concierge.db.connection import get_pool
from ai_hotel_concierge.db.repository import (
    insert_call,
    insert_call_action,
    insert_call_messages,
    insert_call_recording,
    insert_model_invocations,
)
from ai_hotel_concierge.guest_profile import GuestProfile, resolve_guest_profile
from ai_hotel_concierge.language import detect_target_language_code, get_language_display_name
from ai_hotel_concierge.recordings import normalize_timestamp, persist_audio_only
from ai_hotel_concierge.sarvam_runtime import TTS_LANGUAGE_MAP


class LLMTokenTracker(BaseObserver):
    """Pipecat observer that accumulates LLM token usage and TTFB across all turns."""

    def __init__(self) -> None:
        super().__init__()
        self.total_prompt_tokens: int = 0
        self.total_completion_tokens: int = 0
        self.total_cached_tokens: int = 0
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
            if isinstance(metric, LLMUsageMetricsData) and metric.processor == getattr(data.source, "name", None):
                usage = metric.value
                self.total_prompt_tokens += usage.prompt_tokens
                self.total_completion_tokens += usage.completion_tokens
                self.total_cached_tokens += int(usage.cache_read_input_tokens or 0)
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


class ConciergeSession:
    """Owns all mutable per-call state and exposes pipeline event handlers as methods."""

    def __init__(
        self,
        *,
        call_id: str,
        participant_context: ParticipantContext,
        messages: list[dict[str, Any]],
        task: PipelineTask,
        audiobuffer: AudioBufferProcessor,
        openai_key: str,
        utility_model: str,
        llm_model: str,
        tts_model: str,
        selected_speaker: str,
        facts: dict[str, Any],
        context_max_turns: int,
        call_start_profile_path: str,
        runner_args: RunnerArguments,
    ) -> None:
        # Infrastructure references
        self.call_id = call_id
        self.participant_context = participant_context
        self.messages = messages
        self.task = task
        self.audiobuffer = audiobuffer
        self.openai_key = openai_key
        self.utility_model = utility_model
        self.llm_model = llm_model
        self.tts_model = tts_model
        self.selected_speaker = selected_speaker
        self.facts = facts
        self.context_max_turns = context_max_turns
        self.call_start_profile_path = call_start_profile_path
        self.runner_args = runner_args

        # Mutable call state
        self.transcript_turns: list[dict[str, Any]] = []
        self.audio_chunks: list[bytes] = []
        self.audio_params: dict[str, Any] = {}
        self.current_tts_language = "en-IN"
        self.session_closed = False
        self.last_user_query = ""
        self.pending_callback_topics: list[str] = []
        self.callback_requested_by_guest = False
        self.critical_unresolved_seen = False
        self.callback_cancelled_by_guest = False
        self.empty_response_retry_for_last_query = False
        self.resolved_guest_profile: GuestProfile | None = None
        self.call_start_time: datetime | None = None
        # Effective guest identity resolved in on_client_connected; defaults used as fallback
        self._effective_guest_name: str = "Guest"
        self._effective_room_number: str = "unknown-room"
        self.callback_intent_tokens: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
        self.callback_intent_latency_ms_total: int = 0
        self.callback_intent_count: int = 0
        self.call_summary_tokens: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
        self.call_summary_latency_ms: int = 0
        self.llm_token_tracker = LLMTokenTracker()
        # Per-turn response latency: set at on_user_turn_stopped, cleared after on_assistant_turn_stopped
        self._turn_start_time: float | None = None

    async def on_client_connected(self, transport: Any, client: Any) -> None:
        self.call_start_time = datetime.now(timezone.utc)
        self.participant_context.update(
            extract_participant_metadata(transport, self.runner_args, client)
        )
        self.resolved_guest_profile = resolve_guest_profile(
            call_start_body=getattr(self.runner_args, "body", {}),
            fallback_path=self.call_start_profile_path,
        )
        self._effective_guest_name, self._effective_room_number, effective_likes = (
            _build_effective_guest_context(self.participant_context, self.resolved_guest_profile)
        )
        if not self.participant_context["participant_name"] and self._effective_guest_name != "Guest":
            self.participant_context["participant_name"] = self._effective_guest_name
        if not self.participant_context["room_number"] and self._effective_room_number != "unknown-room":
            self.participant_context["room_number"] = self._effective_room_number
        logger.info(
            "Client connected: participant_id={} participant_name={} from_number={} room_number={}",
            self.participant_context["participant_id"],
            self.participant_context["participant_name"] or "-",
            self.participant_context["from_number"] or "-",
            self.participant_context["room_number"] or "-",
        )
        personalization_profile = {
            "room_number": self._effective_room_number,
            "guest_name": self._effective_guest_name,
            "likes": effective_likes,
        }
        self.messages.append(
            {
                "role": "system",
                "content": (
                    "Guest profile (tone only — not factual): "
                    f"{json.dumps(personalization_profile, ensure_ascii=False)}. "
                    "Do not use to override FACTS or add new information."
                ),
            }
        )
        await self.audiobuffer.start_recording()
        self.messages.append(
            {
                "role": "user",
                "content": (
                    "For your first line, reply with exactly this sentence and nothing else: "
                    "Front desk, how may I help you?"
                ),
            }
        )
        await self.task.queue_frames([LLMRunFrame()])

    async def on_user_turn_stopped(
        self, aggregator: Any, strategy: Any, message: UserTurnStoppedMessage
    ) -> None:
        detected_language = detect_target_language_code(message.content)
        if detected_language != self.current_tts_language:
            self.current_tts_language = detected_language
            lang_enum = TTS_LANGUAGE_MAP.get(self.current_tts_language, Language.EN_IN)
            await self.task.queue_frames(
                [TTSUpdateSettingsFrame(settings={"language": lang_enum})]
            )
            lang_name = get_language_display_name(detected_language)
            self.messages.append(
                {
                    "role": "system",
                    "content": (
                        f"The guest just switched to {lang_name}. "
                        f"Respond in {lang_name} for this turn."
                    ),
                }
            )
            logger.info("Updated TTS language to {}", self.current_tts_language)

        self.last_user_query = message.content or ""
        self.empty_response_retry_for_last_query = False
        self._turn_start_time = time.perf_counter()
        self.transcript_turns.append(
            {
                "role": "user",
                "content": message.content,
                "timestamp": normalize_timestamp(getattr(message, "timestamp", None)),
            }
        )

    async def on_assistant_turn_stopped(
        self, aggregator: Any, message: AssistantTurnStoppedMessage
    ) -> None:
        assistant_text = (message.content or "").strip()

        turn_latency_ms = (
            int((time.perf_counter() - self._turn_start_time) * 1000)
            if self._turn_start_time is not None
            else 0
        )
        self.transcript_turns.append(
            {
                "role": "assistant",
                "content": message.content,
                "timestamp": normalize_timestamp(getattr(message, "timestamp", None)),
                "turn_latency_ms": turn_latency_ms,
            }
        )
        if assistant_text == "" and self.last_user_query and not self.empty_response_retry_for_last_query:
            self.empty_response_retry_for_last_query = True
            logger.warning(
                "Assistant returned empty response; retrying generation for call_id={} topic={}",
                self.call_id,
                self.last_user_query.strip(),
            )
            self.messages.append(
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
            await self.task.queue_frames([LLMRunFrame()])
            return

        # Latency is now recorded; reset for the next user turn.
        # On empty-response retry (early return above), _turn_start_time is intentionally
        # kept so the retry measures the full wait from the guest's perspective.
        self._turn_start_time = None

        if not self.last_user_query.strip():
            return

        callback_result = await asyncio.to_thread(
            classify_callback_intent,
            api_key=self.openai_key,
            model=self.utility_model,
            latest_user_query=self.last_user_query,
            latest_assistant_response=assistant_text,
            participant_name=self.participant_context["participant_name"] or "Guest",
        )
        callback_intent = callback_result["intent"]
        intent_usage = callback_result["token_usage"]
        self.callback_intent_tokens["prompt_tokens"] += intent_usage["prompt_tokens"]
        self.callback_intent_tokens["completion_tokens"] += intent_usage["completion_tokens"]
        self.callback_intent_tokens["cached_tokens"] += intent_usage.get("cached_tokens", 0)
        intent_latency = callback_result.get("latency_ms", 0)
        self.callback_intent_latency_ms_total += intent_latency
        if intent_latency > 0:
            self.callback_intent_count += 1

        if callback_intent["cancel_callback"]:
            self.callback_cancelled_by_guest = True
            self.callback_requested_by_guest = False
            self.critical_unresolved_seen = False
            self.pending_callback_topics.clear()
            logger.info("Guest declined manager callback; cleared pending callback topics.")
            return

        if callback_intent["marker"] != "CALLBACK_REQUIRED":
            return

        self.callback_cancelled_by_guest = False
        self.callback_requested_by_guest = (
            self.callback_requested_by_guest or callback_intent["requested_by_guest"]
        )
        self.critical_unresolved_seen = (
            self.critical_unresolved_seen or callback_intent["is_critical_unresolved"]
        )
        callback_topic = callback_intent["topic"] or self.last_user_query.strip()
        _append_unique_topic(self.pending_callback_topics, callback_topic)
        logger.info(
            "Queued callback topic for end-of-call scheduling: call_id={} total_topics={}",
            self.call_id,
            len(self.pending_callback_topics),
        )

    async def prune_context(self, aggregator: Any, message: AssistantTurnStoppedMessage) -> None:
        """Sliding-window pruning: keep messages[0:2] (pinned system prompts) + last N turn-pairs."""
        window_size = self.context_max_turns * 2
        if len(self.messages) > 2 + window_size:
            del self.messages[2:-window_size]

    async def on_audio_data(
        self, buffer: Any, audio: Any, sample_rate: int, num_channels: int
    ) -> None:
        if not self.audio_params:
            self.audio_params["sample_rate"] = sample_rate
            self.audio_params["num_channels"] = num_channels
        self.audio_chunks.append(bytes(audio))

    async def on_client_disconnected(self, transport: Any, client: Any) -> None:
        if self.session_closed:
            return
        self.session_closed = True
        call_end_time = datetime.now(timezone.utc)
        logger.info("Client disconnected")
        await self.audiobuffer.stop_recording()
        await self.task.cancel()
        should_schedule_callback = (
            bool(self.pending_callback_topics) and not self.callback_cancelled_by_guest
        )
        final_callback_topics = list(self.pending_callback_topics) if should_schedule_callback else []
        summary_result = await asyncio.to_thread(
            summarize_call_needs_and_resolution,
            api_key=self.openai_key,
            model=self.utility_model,
            transcript_turns=self.transcript_turns,
            callback_topics=final_callback_topics,
            callback_requested=should_schedule_callback,
            guest_name=self._effective_guest_name,
            room_number=self._effective_room_number,
        )
        summary = summary_result["summary"]
        self.call_summary_tokens = summary_result["token_usage"]
        self.call_summary_latency_ms = summary_result.get("latency_ms", 0)

        # Persist audio WAV locally (run in thread to avoid blocking the loop)
        audio_path = await asyncio.to_thread(
            persist_audio_only,
            call_id=self.call_id,
            audio_chunks=self.audio_chunks,
            audio_params=self.audio_params,
            participant_name=self._effective_guest_name,
            room_number=self._effective_room_number,
        )

        await self._persist_to_db(
            call_end_time=call_end_time,
            audio_path=audio_path,
            summary=summary,
            should_schedule_callback=should_schedule_callback,
            final_callback_topics=final_callback_topics,
        )

    async def _persist_to_db(
        self,
        *,
        call_end_time: datetime,
        audio_path: str | None,
        summary: dict[str, Any],
        should_schedule_callback: bool,
        final_callback_topics: list[str],
    ) -> None:
        """Write all end-of-call records to the database."""
        pool = await get_pool()
        if pool is None:
            logger.warning(
                "No DB pool available; skipping database writes for call_id={}", self.call_id
            )
            return

        effective_start = self.call_start_time or call_end_time

        await insert_call(
            pool,
            call_id=self.call_id,
            room_number=self._effective_room_number,
            call_start_time=effective_start,
            call_end_time=call_end_time,
            handled_by=self.llm_model,
            status="completed",
            primary_intent=summary["query"],
            resolution_summary=summary["resolution_provided"],
            callback_requested=should_schedule_callback,
        )
        await insert_call_messages(
            pool,
            call_id=self.call_id,
            transcript_turns=self.transcript_turns,
        )
        await insert_call_recording(
            pool,
            call_id=self.call_id,
            audio_path=audio_path,
            transcript_turns=self.transcript_turns,
        )

        stt_output_chars = sum(
            len(t.get("content", "") or "")
            for t in self.transcript_turns
            if t.get("role") == "user"
        )
        tts_input_chars = sum(
            len(t.get("content", "") or "")
            for t in self.transcript_turns
            if t.get("role") == "assistant"
        )
        avg_callback_latency_ms = (
            self.callback_intent_latency_ms_total // self.callback_intent_count
            if self.callback_intent_count > 0
            else 0
        )

        # Compute audio duration from buffered PCM chunks
        sample_rate = self.audio_params.get("sample_rate", 16000)
        num_channels = self.audio_params.get("num_channels", 1)
        total_bytes = sum(len(c) for c in self.audio_chunks)
        audio_duration_seconds = total_bytes / (sample_rate * num_channels * 2) if total_bytes else 0.0

        llm_cached = self.llm_token_tracker.total_cached_tokens
        cb_cached = self.callback_intent_tokens["cached_tokens"]
        cs_cached = self.call_summary_tokens.get("cached_tokens", 0)

        invocations = [
            {
                "model_type": "main_llm",
                "model_name": self.llm_model,
                "input_tokens": self.llm_token_tracker.total_prompt_tokens,
                "output_tokens": self.llm_token_tracker.total_completion_tokens,
                "cached_tokens": llm_cached,
                "latency_ms": self.llm_token_tracker.avg_latency_ms,
                "cost_estimate": compute_llm_cost_inr(
                    self.llm_model,
                    self.llm_token_tracker.total_prompt_tokens,
                    self.llm_token_tracker.total_completion_tokens,
                    llm_cached,
                ),
            },
            {
                "model_type": "callback_intent",
                "model_name": self.utility_model,
                "input_tokens": self.callback_intent_tokens["prompt_tokens"],
                "output_tokens": self.callback_intent_tokens["completion_tokens"],
                "cached_tokens": cb_cached,
                "latency_ms": avg_callback_latency_ms,
                "cost_estimate": compute_llm_cost_inr(
                    self.utility_model,
                    self.callback_intent_tokens["prompt_tokens"],
                    self.callback_intent_tokens["completion_tokens"],
                    cb_cached,
                ),
            },
            {
                "model_type": "call_summary",
                "model_name": self.utility_model,
                "input_tokens": self.call_summary_tokens["prompt_tokens"],
                "output_tokens": self.call_summary_tokens["completion_tokens"],
                "cached_tokens": cs_cached,
                "latency_ms": self.call_summary_latency_ms,
                "cost_estimate": compute_llm_cost_inr(
                    self.utility_model,
                    self.call_summary_tokens["prompt_tokens"],
                    self.call_summary_tokens["completion_tokens"],
                    cs_cached,
                ),
            },
            {
                "model_type": "stt",
                "model_name": "saaras:v3",
                "input_tokens": int(audio_duration_seconds * 1000),  # duration in ms
                "output_tokens": stt_output_chars,
                "cached_tokens": 0,
                "latency_ms": 0,
                "cost_estimate": compute_stt_cost_inr("saaras:v3", audio_duration_seconds),
            },
            {
                "model_type": "tts",
                "model_name": f"{self.tts_model}-{self.selected_speaker}",
                "input_tokens": tts_input_chars,
                "output_tokens": int(audio_duration_seconds * GEMINI_TTS_AUDIO_TOKENS_PER_SECOND),
                "cached_tokens": 0,
                "latency_ms": 0,
                "cost_estimate": compute_tts_cost_inr(
                    self.tts_model,
                    tts_input_chars,
                    int(audio_duration_seconds * GEMINI_TTS_AUDIO_TOKENS_PER_SECOND),
                ),
            },
        ]
        await insert_model_invocations(
            pool,
            call_id=self.call_id,
            invocations=invocations,
        )
        if should_schedule_callback:
            await insert_call_action(
                pool,
                call_id=self.call_id,
                department="front_desk",
                action_type="manager_callback",
                extracted_details={
                    "topics": final_callback_topics,
                    "requested_by_guest": self.callback_requested_by_guest,
                    "critical_unresolved": self.critical_unresolved_seen,
                    "guest_name": self._effective_guest_name,
                },
                idempotency_key=f"{self.call_id}:manager_callback",
            )
