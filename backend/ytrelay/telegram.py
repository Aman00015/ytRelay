import re

from .models import VideoEvent


def validate_bot(bot_token: str, chat_id: str) -> dict[str, str]:
    bot_token, chat_id = bot_token.strip(), chat_id.strip()
    if not re.fullmatch(r"[0-9]{5,16}:[A-Za-z0-9_-]{25,100}", bot_token):
        raise ValueError("Enter a valid Telegram bot token from BotFather.")
    if not re.fullmatch(r"-?[0-9]{1,20}|@[A-Za-z][A-Za-z0-9_]{3,31}", chat_id):
        raise ValueError("Enter a numeric chat ID or a public @channel username.")
    return {"bot_token": bot_token, "chat_id": chat_id}


def payload(event: VideoEvent, message: str, chat_id: str) -> dict:
    title = f"[TEST] {event.title}" if event.source == "test" else event.title
    body = f"{title[:200]}\n\n{message}"
    # Leave room for Telegram's UTF-16 length limit and the explicit link.
    budget = 1024 - len(event.url) - 2
    caption = body.encode("utf-16-le")[:budget * 2].decode("utf-16-le", errors="ignore")
    return {
        "chat_id": chat_id,
        "photo": event.thumbnail_url,
        "caption": f"{caption}\n\n{event.url}",
        "reply_markup": {"inline_keyboard": [[{"text": "Watch on YouTube", "url": event.url}]]},
    }
