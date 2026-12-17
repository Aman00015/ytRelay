import logging
import os
from functools import cached_property
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEMPLATE = "New on YouTube: {{video_title}} by {{channel_name}}!\n\nWatch here: {{video_url}}"
MAX_XML_BYTES = 512 * 1024
LEASE_SECONDS = 864000


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(ROOT / ".env", ".env"), extra="ignore")

    data_dir: Path = ROOT / "data"
    database_url: str = ""
    admin_token: str = ""
    encryption_key: str = ""
    public_base_url: str = ""
    require_websub_signature: bool = False
    youtube_api_key: str = ""
    poll_interval_minutes: int = Field(15, ge=1, le=1440)
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @model_validator(mode="after")
    def check_public_config(self):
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
