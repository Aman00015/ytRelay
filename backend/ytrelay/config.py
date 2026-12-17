import logging
import os
from functools import cached_property
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEMPLATE = "New on YouTube: {{video_title}} by {{channel_name}}!\n\nWatch here: {{video_url}}"
MAX_XML_BYTES = 512 * 1024
LEASE_SECONDS = 864000
DEMO_EXAMPLE_CHANNEL_ID = "UCSMOQeBJ2RAnuFungnQOxLg"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(ROOT / ".env", ".env"), extra="ignore", hide_input_in_errors=True)

    data_dir: Path = ROOT / "data"
    database_url: str = ""
    admin_token: str = ""
    encryption_key: str = ""
    public_base_url: str = ""
    require_websub_signature: bool = False
    youtube_api_key: str = ""
    poll_interval_minutes: int = Field(15, ge=1, le=1440)
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    frontend_dir: Path | None = None
    public_demo_mode: bool = False
    demo_default_youtube_channel_id: str = DEMO_EXAMPLE_CHANNEL_ID
    demo_discord_webhook_url: SecretStr = SecretStr("")
    demo_telegram_bot_token: SecretStr = SecretStr("")
    demo_telegram_chat_id: SecretStr = SecretStr("")
    demo_live_delivery_enabled: bool = False
    demo_max_test_runs_per_hour: int = Field(3, ge=0, le=100)
    demo_max_live_runs_per_day: int = Field(30, ge=0, le=1000)
    demo_session_ttl_minutes: int = Field(30, ge=1, le=1440)
    demo_max_monitoring_subscriptions: int = Field(5, ge=1, le=50)
    demo_mutations_per_minute: int = Field(30, ge=1, le=300)

    @model_validator(mode="after")
    def check_public_config(self):
        from .youtube import CHANNEL

        if self.public_demo_mode:
            self.public_base_url = self.public_base_url or os.getenv("RENDER_EXTERNAL_URL", "")
            self.demo_default_youtube_channel_id = self.demo_default_youtube_channel_id.strip() or DEMO_EXAMPLE_CHANNEL_ID
            if not CHANNEL.fullmatch(self.demo_default_youtube_channel_id):
                raise ValueError("DEMO_DEFAULT_YOUTUBE_CHANNEL_ID must be a YouTube channel ID.")
        if self.public_base_url:
            parsed = urlsplit(self.public_base_url)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                    or parsed.query or parsed.fragment or parsed.path.rstrip("/")):
                raise ValueError("PUBLIC_BASE_URL must be a bare HTTPS origin")
            self.public_base_url = self.public_base_url.rstrip("/")
            if len(self.admin_token) < 24 or not self.encryption_key:
                raise ValueError("Public callbacks require ADMIN_TOKEN (24+ characters) and ENCRYPTION_KEY")
        return self

    @cached_property
    def demo_destinations(self) -> dict[str, dict[str, str]]:
        from .discord import validate_webhook
        from .telegram import validate_bot

        destinations = {}
        webhook = self.demo_discord_webhook_url.get_secret_value().strip()
        if webhook:
            try:
                destinations["discord"] = {"webhook_url": validate_webhook(webhook)}
            except ValueError:
                logging.getLogger("ytrelay").warning("Demo Discord destination has invalid configuration.")
        token = self.demo_telegram_bot_token.get_secret_value().strip()
        chat = self.demo_telegram_chat_id.get_secret_value().strip()
        if token or chat:
            try:
                destinations["telegram"] = validate_bot(token, chat)
            except ValueError:
                logging.getLogger("ytrelay").warning("Demo Telegram destination has invalid configuration.")
        return destinations

    @cached_property
    def cipher(self) -> Fernet:
        if self.encryption_key:
            return Fernet(self.encryption_key.encode())
        self.data_dir.mkdir(parents=True, exist_ok=True)
        key_path = self.data_dir / ".local-key"
        try:
            with os.fdopen(os.open(key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as key:
                key.write(Fernet.generate_key())
        except FileExistsError:
            pass
        return Fernet(key_path.read_bytes())


def configure_logging():
    for name in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)
