import json
import math
import re
from dataclasses import dataclass

import httpx

from . import discord, telegram
from .config import Settings
from .models import Destination, VideoEvent

VARIABLE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")


@dataclass(frozen=True)
class Result:
    status: str
    error: str | None = None
    retry_after: int | None = None
    http_status: int | None = None


def render(template: str, event: VideoEvent) -> str:
    values = {
        "video_title": event.title,
        "channel_name": event.channel_name,
        "video_url": event.url,
        "thumbnail_url": event.thumbnail_url,
        "published_date": event.published_at.isoformat(timespec="seconds") + "Z",
    }
    return VARIABLE.sub(lambda match: values.get(match[1], match[0]), template)


def credentials(settings: Settings, dest: Destination) -> dict:
    return json.loads(settings.cipher.decrypt(dest.secret.encode())) if dest.secret else {}


def protect(settings: Settings, data: dict) -> str:
    return settings.cipher.encrypt(json.dumps(data).encode()).decode()


def retry_seconds(value) -> int:
    try:
        return min(86400, max(1, math.ceil(float(value))))
    except (TypeError, ValueError, OverflowError):
        return 5


async def send(client: httpx.AsyncClient, platform: str, config: dict, event: VideoEvent, message: str) -> Result:
    if platform == "discord":
        url = config["webhook_url"]
        body = discord.payload(event, message)
        params = {"wait": "true"}
    else:
        url = f"https://api.telegram.org/bot{config['bot_token']}/sendPhoto"
        body = telegram.payload(event, message, config["chat_id"])
        params = {}
    try:
        response = await client.post(url, json=body, params=params, follow_redirects=False)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        return Result("retrying", "Could not connect to the provider.")
    except httpx.HTTPError:
        return Result("uncertain", "The connection ended without a delivery confirmation. Check the channel before retrying.")

    try:
        reply = response.json()
    except ValueError:
        reply = {}
    if not isinstance(reply, dict):
        reply = {}
    if response.status_code == 429:
        delay = response.headers.get("Retry-After") or reply.get("retry_after")
        parameters = reply.get("parameters")
        if not delay and isinstance(parameters, dict):
            delay = parameters.get("retry_after")
        return Result("retrying", "Provider rate limit reached.", retry_seconds(delay), 429)
    if response.is_success and (platform == "discord" or reply.get("ok") is True):
        return Result("delivered", http_status=response.status_code)
    if response.status_code >= 500 or response.is_success:
        return Result("uncertain", "The provider did not confirm delivery. Check the channel before retrying.",
                      http_status=response.status_code)
    guide = "Check the webhook URL and channel access." if platform == "discord" else "Check the bot token, chat ID and posting permissions."
    return Result("failed", f"Provider rejected the message (HTTP {response.status_code}). {guide}",
                  http_status=response.status_code)
