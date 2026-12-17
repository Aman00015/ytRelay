import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .config import MAX_XML_BYTES

ATOM = "{http://www.w3.org/2005/Atom}"
YT = "{http://www.youtube.com/xml/schemas/2015}"
CHANNEL = re.compile(r"UC[A-Za-z0-9_-]{22}")
VIDEO = re.compile(r"[A-Za-z0-9_-]{11}")
logger = logging.getLogger("ytrelay.youtube")


class YouTubeError(ValueError):
    pass


@dataclass(frozen=True)
class Upload:
    video_id: str
    channel_id: str
    channel_name: str
    title: str
    url: str
    thumbnail_url: str
    published_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Feed:
    name: str
    uploads: list[Upload]


def feed_url(channel_id: str, *, topic: bool = False) -> str:
    if not CHANNEL.fullmatch(channel_id):
        raise YouTubeError("Use a valid YouTube channel ID.")
    path = "xml/feeds" if topic else "feeds"
    return f"https://www.youtube.com/{path}/videos.xml?channel_id={channel_id}"


def parse_channel(value: str) -> tuple[str, str]:
    value = value.strip()
    if CHANNEL.fullmatch(value):
        return "id", value
    try:
        url = urlsplit(value if "://" in value else f"https://{value}")
        if (url.scheme == "https" and url.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}
                and url.port is None and not url.username and not url.password):
            path = unquote(url.path).strip("/").split("/")
            if len(path) in (2, 3) and path[0] == "channel" and CHANNEL.fullmatch(path[1]):
                return "id", path[1]
            if len(path) in (1, 2) and re.fullmatch(r"@[\w.\-]{2,50}", path[0]):
                return "handle", path[0]
    except ValueError:
        pass
    raise YouTubeError("Enter a YouTube channel ID or an https://www.youtube.com channel URL.")


def atom_date(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("Expected an offset")
    return timestamp.astimezone(timezone.utc).replace(tzinfo=None)


def parse_feed(data: bytes, channel_id: str, *, rss: bool = False) -> Feed:
    if len(data) > MAX_XML_BYTES:
        raise YouTubeError("YouTube feed is too large.")
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True)
        if root.tag != f"{ATOM}feed":
            raise ValueError("Expected an Atom feed")
        feed_channel = root.findtext(f"{YT}channelId")
        if feed_channel and feed_channel != channel_id and not (rss and feed_channel == channel_id[2:]):
            raise ValueError("Topic mismatch")
        name = root.findtext(f"{ATOM}author/{ATOM}name") or root.findtext(f"{ATOM}title") or channel_id
        entries = []
        for entry in root.findall(f"{ATOM}entry"):
            vid = entry.findtext(f"{YT}videoId", "")
            if not VIDEO.fullmatch(vid) or entry.findtext(f"{YT}channelId") != channel_id:
                raise ValueError("Entry does not match the channel")
            published = atom_date(entry.findtext(f"{ATOM}published", ""))
            updated = atom_date(entry.findtext(f"{ATOM}updated") or entry.findtext(f"{ATOM}published", ""))
            title = entry.findtext(f"{ATOM}title", "").strip()
            if not title:
                raise ValueError("Missing title")
            entries.append(Upload(
                vid, channel_id, (entry.findtext(f"{ATOM}author/{ATOM}name") or name)[:200], title[:1000],
                f"https://www.youtube.com/watch?v={vid}", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                published, updated,
            ))
        if rss and not (feed_channel or entries):
            raise ValueError("RSS has no matching channel identity")
        return Feed(name[:200], entries)
    except (ParseError, DefusedXmlException, ValueError, OverflowError) as exc:
        raise YouTubeError("Invalid YouTube Atom feed or unexpected channel.") from exc


async def get_feed(client: httpx.AsyncClient, channel_id: str) -> Feed:
    url = feed_url(channel_id)
    for attempt in range(2):
        try:
            async with client.stream("GET", url) as response:
                if response.status_code == 404:
                    raise YouTubeError("YouTube could not find a public feed for this channel.")
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_XML_BYTES:
                        raise YouTubeError("YouTube feed is too large.")
            return parse_feed(bytes(data), channel_id, rss=True)
        except httpx.HTTPError as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            logger.warning("rss channel=%s outcome=%s status=%s", channel_id, type(exc).__name__, status)
            if attempt or (status is not None and status < 500):
                raise YouTubeError("YouTube is temporarily unavailable. Try again shortly.") from exc
            await asyncio.sleep(0.5)
    raise RuntimeError("RSS retry loop ended without a response")


async def resolve_channel(client: httpx.AsyncClient, value: str, api_key: str) -> tuple[str, Feed]:
    kind, channel_id = parse_channel(value)
    if kind == "handle":
        if not api_key:
            raise YouTubeError("Handle lookup requires a YouTube API key. Use the channel ID (UC…) instead.")
        try:
            response = await client.get("https://www.googleapis.com/youtube/v3/channels",
                                        params={"part": "id", "forHandle": channel_id, "key": api_key})
            response.raise_for_status()
            items = response.json()["items"]
            if not items:
                raise YouTubeError("YouTube could not find that handle.")
            channel_id = items[0]["id"]
        except (httpx.HTTPError, KeyError, TypeError) as exc:
            raise YouTubeError("Handle lookup failed. Try using the channel ID (UC…).") from exc
    return channel_id, await get_feed(client, channel_id)
