"""Environment-driven application configuration for IronLedger."""

from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppProfile = Literal["local", "server", "macmini"]

PROFILE_DEFAULTS: dict[AppProfile, dict[str, str]] = {
    "local": {
        "ollama_model": "qwen3.5:3b",
        "ollama_keep_alive": "2m",
    },
    "server": {
        "ollama_model": "qwen3.5:9b",
        "ollama_keep_alive": "30m",
    },
    "macmini": {
        "ollama_model": "qwen3.5:9b",
        "ollama_keep_alive": "30m",
    },
}


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_profile: AppProfile = "local"
    host: str = "127.0.0.1"
    port: int = 8000
    db_path: str = "./data/fitness.db"

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    ollama_vision_model: str = ""
    ollama_keep_alive: str = ""
    ollama_timeout_sec: int = 60
    mock_ollama: bool = False

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_reminder_hour: int = 8
    telegram_closeout_hour: int = 21

    @model_validator(mode="after")
    def apply_profile_defaults(self) -> "Settings":
        defaults = PROFILE_DEFAULTS[self.app_profile]
        if not self.ollama_model:
            self.ollama_model = defaults["ollama_model"]
        if not self.ollama_vision_model:
            self.ollama_vision_model = self.ollama_model
        if not self.ollama_keep_alive:
            self.ollama_keep_alive = defaults["ollama_keep_alive"]
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
