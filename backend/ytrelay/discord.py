import re

from .models import VideoEvent

WEBHOOK = re.compile(r"https://(?:discord\.com|discordapp\.com)/api/(?:v\d+/)?webhooks/[0-9]{16,22}/[A-Za-z0-9_-]{35,120}")


def validate_webhook(value: str) -> str:
    value = value.strip()
    if not WEBHOOK.fullmatch(value):
        raise ValueError("Use an HTTPS Discord incoming webhook URL from the channel's Integrations settings.")
    return value.replace("https://discordapp.com/", "https://discord.com/", 1)


def payload(event: VideoEvent, message: str) -> dict:
    return {
        "username": "ytRelay",
        "allowed_mentions": {"parse": []},
        "embeds": [{
            "title": (f"[TEST] {event.title}" if event.source == "test" else event.title)[:256],
            "url": event.url,
            "description": message[:4096],
            "author": {"name": event.channel_name[:256]},
            "image": {"url": event.thumbnail_url},
            "color": 0x5865F2,
            "timestamp": event.published_at.isoformat() + "Z",
            "footer": {"text": "ytRelay • Test notification" if event.source == "test" else "ytRelay"},
        }],
    }
