"""Hotel Concierge Voice Agent runtime orchestration."""

from __future__ import annotations

import os

from dotenv import load_dotenv
from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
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
from ai_hotel_concierge.facts_prompt import build_concierge_system_prompt, load_hotel_facts
from ai_hotel_concierge.openai_llm import (
    create_openai_llm_service,
    resolve_openai_llm_model,
    resolve_openai_utility_model,
)
from ai_hotel_concierge.paths import (
    DEFAULT_CALL_START_PROFILE_PATH,
    ensure_runtime_dirs,
)
from ai_hotel_concierge.gemini_runtime import create_gemini_tts_service
from ai_hotel_concierge.sarvam_runtime import create_sarvam_stt_service
from ai_hotel_concierge.session import ConciergeSession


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
    logger.info("Using OpenAI utility model '{}' for callback intent and call summary", utility_model)
    logger.info("LLM context sliding window: {} turns", context_max_turns)

    # --- Service factories ---
    stt = create_sarvam_stt_service(api_key=sarvam_key)
    tts_model = os.getenv("GEMINI_TTS_MODEL", "gemini-2.5-flash-tts")
    selected_speaker = os.getenv("GEMINI_TTS_VOICE", "Kore")
    gemini_credentials_path = os.getenv("GOOGLE_CREDENTIALS_PATH") or None
    gemini_speaking_rate = float(os.getenv("GEMINI_TTS_SPEAKING_RATE", "1.2"))
    _CONCIERGE_TTS_PROMPT = (
        "You are a warm, helpful, and formal concierge at a prestigious 5-star hotel. "
        "Speak with refinement, clarity, and professional composure."
    )
    tts = create_gemini_tts_service(
        credentials_path=gemini_credentials_path,
        model=tts_model,
        voice_id=selected_speaker,
        target_language_code="en-IN",
        speaking_rate=gemini_speaking_rate,
        prompt=_CONCIERGE_TTS_PROMPT,
    )
    logger.info("Using Gemini TTS model '{}' voice '{}'", tts_model, selected_speaker)
    llm = create_openai_llm_service(api_key=openai_key, model=llm_model)

    # --- Context & aggregators ---
    call_id = resolve_call_id(transport, runner_args)
    participant_context: ParticipantContext = extract_participant_metadata(transport, runner_args)
    messages = [{"role": "system", "content": system_content}]
    context = LLMContext(messages=messages)
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(
                params=VADParams(
                    confidence=0.7,   # default — relaxed for VM/remote deployment
                    min_volume=0.6,   # default — relaxed to capture quieter guest speech
                    start_secs=0.2,   # default
                    stop_secs=0.2,    # default
                )
            )
        ),
    )

    audiobuffer = AudioBufferProcessor(
        num_channels=1,
        enable_turn_audio=False,
        user_continuous_stream=True,
    )

    # --- Pipeline ---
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

    # --- Session (owns all call state + event handler logic) ---
    session = ConciergeSession(
        call_id=call_id,
        participant_context=participant_context,
        messages=messages,
        task=task,
        audiobuffer=audiobuffer,
        openai_key=openai_key,
        utility_model=utility_model,
        llm_model=llm_model,
        tts_model=tts_model,
        selected_speaker=selected_speaker,
        facts=facts,
        context_max_turns=context_max_turns,
        call_start_profile_path=call_start_profile_path,
        runner_args=runner_args,
    )
    task.add_observer(session.llm_token_tracker)

    # --- Event handler wiring ---
    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        await session.on_client_connected(transport, client)

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        await session.on_user_turn_stopped(aggregator, strategy, message)

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        await session.on_assistant_turn_stopped(aggregator, message)

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def _prune_context(aggregator, message):
        await session.prune_context(aggregator, message)

    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        await session.on_audio_data(buffer, audio, sample_rate, num_channels)

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await session.on_client_disconnected(transport, client)

    # --- Run ---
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
