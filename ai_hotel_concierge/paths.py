"""Shared runtime paths and defaults for concierge modules."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOTEL_FACTS_PATH = PROJECT_ROOT / "hotel-facts.json"
SYSTEM_PROMPT_TEMPLATE_PATH = PROJECT_ROOT / "prompts" / "concierge_system_instructions.txt"
DATA_DIR = PROJECT_ROOT / "data"
CALLBACK_REQUESTS_PATH = DATA_DIR / "callback_requests.json"
CALL_DETAILS_PATH = DATA_DIR / "call_details.json"
RECORDINGS_DIR = PROJECT_ROOT / "recordings"
DEFAULT_CALL_START_PROFILE_PATH = (
    PROJECT_ROOT / "fixtures" / "anonymized" / "default_call_start_profile.json"
)

DEFAULT_TTS_MODEL = "bulbul:v3"
DEFAULT_TTS_SPEAKER = "shubh"


def ensure_runtime_dirs() -> None:
    """Ensure runtime directories exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
