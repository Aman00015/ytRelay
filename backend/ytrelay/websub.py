import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

import httpx
from sqlalchemy import select

from . import demo
from .config import LEASE_SECONDS, Settings
from .models import DemoTopic, DemoWorkspace, Subscription, Workflow, now
from .youtube import feed_url

HUB = "https://pubsubhubbub.appspot.com/subscribe"
logger = logging.getLogger("ytrelay.websub")


def subscription(db, channel_id: str, *, temporary: bool = False) -> Subscription:
    row = db.get(Subscription, channel_id)
    if row is None:
        row = Subscription(channel_id=channel_id, topic=feed_url(channel_id, topic=True),
                           callback_id=secrets.token_urlsafe(32), secret=secrets.token_hex(32))
        db.add(row)
        if temporary:
            db.flush()
            db.add(DemoTopic(channel_id=channel_id))
    elif not temporary:
        marker = db.get(DemoTopic, channel_id)
        if marker:
            db.delete(marker)
    return row


def accepts_signature(row: Subscription, header: str | None, body: bytes, required: bool) -> bool:
    if header is None:
        return not required
    name, _, supplied = header.partition("=")
    digests = {"sha1": hashlib.sha1, "sha256": hashlib.sha256, "sha384": hashlib.sha384, "sha512": hashlib.sha512}
    if name not in digests or not supplied.isascii():
        return False
    expected = hmac.new(row.secret.encode(), body, digests[name]).hexdigest()
    return hmac.compare_digest(supplied, expected)


def verify(row: Subscription, mode: str, topic: str, lease: int | None) -> bool:
    if topic != row.topic or mode != row.pending_mode:
        return False
    if mode == "subscribe":
        if lease is None or not 0 < lease <= 31_536_000:
            return False
        row.expires_at = now() + timedelta(seconds=lease)
        row.last_renewal_at = now()
        renew_before = min(172800, max(5, lease // 5))
        row.next_request_at = now() + timedelta(seconds=max(1, lease - renew_before))
        row.status = "subscribed"
    elif mode == "unsubscribe":
        row.status = "unsubscribed"
        row.expires_at = row.next_request_at = None
    else:
        return False
    row.pending_mode = None
    row.error = None
    return True


async def reconcile(session, client: httpx.AsyncClient, settings: Settings):
    with session.begin() as db:
        demo.expire_workspaces(db, settings)
    if not settings.public_base_url:
        return
    with session() as db:
        channels = list(db.scalars(select(Subscription.channel_id)))
    for channel_id in channels:
        with session.begin() as db:
            row = db.get(Subscription, channel_id)
            owners = db.execute(select(Workflow.id, DemoWorkspace).outerjoin(DemoWorkspace).where(
                Workflow.channel_id == channel_id, Workflow.active.is_(True),
            )).all()
            private = any(workspace is None for _, workspace in owners)
            want = private or any(demo.monitoring(workspace) for _, workspace in owners if workspace)
            mode = "subscribe" if want else "unsubscribe"
            current = now()
            inactive = row.status in {"polling", "unsubscribed"} and not row.pending_mode
            expired = row.expires_at and row.expires_at <= current and row.pending_mode != "subscribe"
            demo_topic = db.get(DemoTopic, channel_id)
            if not want and (inactive or (expired and demo_topic)):
                if demo_topic:
                    db.delete(row)
                continue
            renewed = row.expires_at and row.expires_at > current
            same_intent = row.pending_mode == mode or (want and row.status in {"subscribed", "renewing"})
            if same_intent and row.next_request_at and row.next_request_at > current:
                continue
            row.pending_mode = mode
            row.status = ("renewing" if renewed else "pending") if want else "unsubscribing"
            row.next_request_at = current + timedelta(minutes=5)
            request_marker = row.next_request_at
            fields = {
                "hub.mode": mode, "hub.topic": row.topic, "hub.verify": "async",
                "hub.callback": f"{settings.public_base_url}/webhooks/youtube/{row.callback_id}",
            }
            if want:
                lease = LEASE_SECONDS if private else int(demo.ttl(settings).total_seconds())
                fields.update({"hub.lease_seconds": str(lease), "hub.secret": row.secret})
        try:
            response = await client.post(HUB, data=fields)
            error = None if response.is_success else f"Google hub returned HTTP {response.status_code}."
        except httpx.HTTPError:
            error = "Could not reach the Google hub."
        if error:
            with session.begin() as db:
                row = db.get(Subscription, channel_id)
                if row.pending_mode == mode and row.next_request_at == request_marker:
                    row.status = "renewing" if renewed and want else "error"
                    row.error = error
            logger.warning("subscription channel=%s mode=%s error=%s", channel_id, mode, error)
