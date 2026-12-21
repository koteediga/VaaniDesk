import os
from dataclasses import dataclass


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    host: str = os.getenv("Vaanidesk_HOST", "127.0.0.1")
    port: int = int(os.getenv("Vaanidesk_PORT", "8000"))
    database_path: str = os.getenv("VaaniDesk_DATABASE", "vaniidesk.db")
    log_dir: str = os.getenv("VaaniDesk_LOG_DIR", "logs")
    seed_on_start: bool = env_bool("VaaniDesk_SEED", True)
    demo_mode: bool = env_bool("VaaniDesk_DEMO_MODE", True)
    force_offline: bool = env_bool("VaaniDesk_FORCE_OFFLINE", False)
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_stt_model: str = os.getenv("GEMINI_STT_MODEL", "gemini-3.5-flash-lite")
    gemini_dialog_model: str = os.getenv("GEMINI_DIALOG_MODEL", "gemini-3.5-flash-lite")
    gemini_fallback_model: str = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
    hi_voice: str = "hi-IN-SwaraNeural"
    en_voice: str = "en-IN-PrabhatNeural"
    sample_rate: int = 16000
    vad_endpoint_seconds: float = float(os.getenv("VaaniDesk_VAD_ENDPOINT_SECONDS", "0.8"))
    vad_max_utterance_seconds: float = float(os.getenv("VaaniDesk_VAD_MAX_SECONDS", "15"))

    @property
    def available(self) -> bool:
        return bool(self.gemini_api_key) and not self.force_offline


settings = Settings()
