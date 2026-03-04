"""Language heuristics and mappings used for TTS target selection."""

from pipecat.transcriptions.language import Language

# Maps Sarvam language codes → pipecat Language enum; shared by all TTS backends.
TTS_LANGUAGE_MAP: dict[str, Language] = {
    "en-IN": Language.EN_IN,
    "hi-IN": Language.HI_IN,
    "bn-IN": Language.BN_IN,
    "pa-IN": Language.PA_IN,
    "gu-IN": Language.GU_IN,
    "od-IN": Language.OR_IN,
    "ta-IN": Language.TA_IN,
    "te-IN": Language.TE_IN,
    "kn-IN": Language.KN_IN,
    "ml-IN": Language.ML_IN,
}

_LANGUAGE_CODE_TO_NAME: dict[str, str] = {
    "en-IN": "English",
    "hi-IN": "Hindi",
    "bn-IN": "Bengali",
    "pa-IN": "Punjabi",
    "gu-IN": "Gujarati",
    "od-IN": "Odia",
    "ta-IN": "Tamil",
    "te-IN": "Telugu",
    "kn-IN": "Kannada",
    "ml-IN": "Malayalam",
}


def get_language_display_name(code: str) -> str:
    """Return a human-readable name for a Sarvam language code."""
    return _LANGUAGE_CODE_TO_NAME.get(code, "English")


def detect_target_language_code(text: str) -> str:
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
            return "hi-IN"

    return "en-IN"
