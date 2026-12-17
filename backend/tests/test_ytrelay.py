import hashlib
import hmac
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from ytrelay import discord, telegram
from ytrelay.config import DEFAULT_TEMPLATE, Settings
from ytrelay.events import sample_event
from ytrelay.main import create_app
from ytrelay.models import Delivery, Destination, Preference, Subscription, VideoEvent, now
from ytrelay.scheduler import drain, poll
from ytrelay.websub import HUB, reconcile
from ytrelay.youtube import YouTubeError, feed_url, parse_channel, parse_feed

CHANNEL = "UC_x5XG1OV2P6uZZ5FSM9Ttw"
VIDEO = "aqz-KE-bpKQ"
WEBHOOK = "https://discord.com/api/webhooks/" + "1" * 18 + "/" + "a" * 55
BOT = "123456789:" + "b" * 35
TOKEN = "a-local-pytest-workspace-token"
ATOM = (Path(__file__).parent / "fixtures" / "youtube_atom.xml").read_bytes()
PAST = datetime(2026, 1, 10, 19, 0, 0)


def xml(vid=VIDEO, published=PAST, updated=None, title="The Making of a Moment"):
    updated = updated or published
    return (ATOM.replace(VIDEO.encode(), vid.encode())
            .replace(b"The Making of a Moment", title.encode())
            .replace(b"2026-01-10T19:00:00Z", (published.isoformat() + "Z").encode())
            .replace(b"2026-01-10T19:03:00Z", (updated.isoformat() + "Z").encode()))


class Provider:
    def __init__(self):
        self.requests = []
        self.feed = xml()
        self.discord = [(200, {"id": "sent"})]
        self.telegram = [(200, {"ok": True})]

    def __call__(self, request):
        self.requests.append(request)
        if str(request.url) == HUB:
            return httpx.Response(202)
        if request.url.host == "www.youtube.com":
            assert request.url.path == "/feeds/videos.xml"
            return httpx.Response(200, content=self.feed)
        if request.url.host == "www.googleapis.com":
            return httpx.Response(200, json={"items": [{"id": CHANNEL}]})
        if request.url.host == "discord.com":
            queue = self.discord
        else:
            assert request.url.host == "api.telegram.org"
            queue = self.telegram
        result = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(result, type) and issubclass(result, httpx.RequestError):
            raise result("private provider URL", request=request)
        status, body = result
        return httpx.Response(status, json=body)

    def count(self, host):
        return sum(request.url.host == host for request in self.requests)


@pytest.fixture
def rig(tmp_path):
    provider = Provider()
    settings = Settings(_env_file=None, data_dir=tmp_path, public_base_url="https://relay.example",
                        encryption_key=Fernet.generate_key().decode(), admin_token=TOKEN,
                        require_websub_signature=True, youtube_api_key="fixture-key")
    app = create_app(settings, transport=httpx.MockTransport(provider), schedule=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state, provider


def workflow(client, destinations=None, name="Studio releases"):
    reply = client.post("/api/workflows", json={
        "name": name, "channel_id": CHANNEL, "template": DEFAULT_TEMPLATE,
        "destinations": {} if destinations is None else destinations,
    })
    assert reply.status_code == 201, reply.text
    return reply.json()


def both():
    return {"discord": {"webhook_url": WEBHOOK}, "telegram": {"bot_token": BOT, "chat_id": "-100123456789"}}


def active(rig):
    client, state, _ = rig
    saved = workflow(client, both())
    response = client.post(f"/api/workflows/{saved['id']}/activate")
    assert response.status_code == 200, response.text
    client.portal.call(reconcile, state.session, state.client, state.settings)
    with state.session() as db:
        subscription = db.get(Subscription, CHANNEL)
    return saved["id"], subscription


def verify(client, subscription, mode="subscribe", **kwargs):
    return client.get(f"/webhooks/youtube/{subscription.callback_id}", params={
        "hub.mode": mode, "hub.challenge": "literal <challenge> +",
        "hub.topic": subscription.topic, "hub.lease_seconds": 3600, **kwargs,
    })


def post_event(client, subscription, body, signature=True):
    digest = hmac.new(subscription.secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(f"/webhooks/youtube/{subscription.callback_id}", content=body,
                       headers={"X-Hub-Signature": "sha256=" + digest} if signature else {})


def drain_queue(client, state):
    for _ in range(4):
        client.portal.call(drain, state.session, state.client, state.settings)


@pytest.mark.parametrize("value, kind", [
    (CHANNEL, "id"),
    (f"https://www.youtube.com/channel/{CHANNEL}/videos", "id"),
    ("youtube.com/@GoogleDevelopers", "handle"),
])
def test_channel_parsing(value, kind):
    assert parse_channel(value)[0] == kind


@pytest.mark.parametrize("value", [
    "https://www.youtube.com.evil.example/channel/" + CHANNEL,
    "https://www.youtube.com@127.0.0.1/channel/" + CHANNEL,
    "https://www.youtube.com:443/channel/" + CHANNEL,
    "https://youtube.com/watch?v=anything",
])
def test_channel_parsing_rejects_unsupported_urls(value):
    with pytest.raises(YouTubeError):
        parse_channel(value)


def test_resolves_handles_through_google(rig):
    client, _, provider = rig
    res = client.post("/api/channels/resolve", json={"value": "https://www.youtube.com/@GoogleDevelopers"})
    assert res.json()["channel_id"] == CHANNEL
    assert provider.count("www.googleapis.com") == 1


def test_atom_extracts_metadata_and_multiple_entries():
    second = xml(vid="testing0002").split(b"<entry>")[1].split(b"</entry>")[0]
    data = ATOM.replace(b"</feed>", b"<entry>" + second + b"</entry></feed>")
    first, other = parse_feed(data, CHANNEL).uploads
    assert (first.video_id, first.channel_id, first.channel_name, first.title) == (
        VIDEO, CHANNEL, "Studio North", "The Making of a Moment",
    )
    assert first.published_at == PAST and first.updated_at > PAST
    assert first.thumbnail_url.endswith(f"/{VIDEO}/hqdefault.jpg")
    assert other.url.endswith("testing0002")


def test_rss_accepts_short_root_channel_id():
    body = ATOM.replace(b"<title>YouTube video feed</title>",
                        f"<yt:channelId>{CHANNEL[2:]}</yt:channelId><title>Studio</title>".encode())
    assert parse_feed(body, CHANNEL, rss=True).name == "Studio"
    with pytest.raises(YouTubeError):
        parse_feed(body, CHANNEL)


@pytest.mark.parametrize("data", [b"<feed", b'<!DOCTYPE feed [<!ENTITY video "surprise">]><feed/>', b"<hello/>"])
def test_malformed_xml(data):
    with pytest.raises(YouTubeError):
        parse_feed(data, CHANNEL)


def test_verification_rejects_wrong_topic_and_mode(rig):
    client, state, provider = rig
    _, sub = active(rig)
    assert parse_qs(provider.requests[-1].content.decode())["hub.topic"] == [feed_url(CHANNEL, topic=True)]
    assert verify(client, sub, **{"hub.topic": "https://youtube.com/other"}).status_code == 404
    assert verify(client, sub, mode="unsubscribe").status_code == 404
    assert verify(client, sub, **{"hub.lease_seconds": "invalid"}).status_code == 404
    result = verify(client, sub)
    assert result.text == "literal <challenge> +"
    with state.session() as db:
        row = db.get(Subscription, CHANNEL)
        assert row.status == "subscribed" and row.expires_at > now()


def test_callback_signature_limits_and_live_deduplication_across_rss(rig):
    client, state, provider = rig
    _, sub = active(rig)
    fresh = xml("testing0002", now() + timedelta(seconds=1))
    assert post_event(client, sub, fresh).status_code == 404
    assert verify(client, sub).status_code == 200
    assert post_event(client, sub, fresh, signature=False).status_code == 403
    assert post_event(client, sub, b"x" * (512 * 1024 + 1)).status_code == 413
    assert post_event(client, sub, b"broken xml").status_code == 400
    assert post_event(client, sub, fresh).status_code == 204
    assert provider.count("discord.com") == 0
    assert post_event(client, sub, fresh).status_code == 204
    provider.feed = fresh
    client.portal.call(poll, state.session, state.client)
    drain_queue(client, state)
    runs = client.get("/api/executions").json()
    assert len(runs) == 1 and runs[0]["status"] == "delivered" and runs[0]["source"] == "websub"
    assert provider.count("discord.com") == 1 and provider.count("api.telegram.org") == 1


def test_metadata_updates_and_historical_baseline(rig):
    client, state, provider = rig
    future = now() + timedelta(seconds=60)
    provider.feed = xml(VIDEO, future)
    _, sub = active(rig)
    verify(client, sub)
    assert post_event(client, sub, xml(VIDEO, future, future + timedelta(seconds=10), "Updated historical title")).status_code == 204
    assert post_event(client, sub, xml("testing0004", PAST, future, "Old upload edited")).status_code == 204
    assert client.get("/api/executions").json() == []
    vid = "testing0002"
    assert post_event(client, sub, xml(vid, future)).status_code == 204
    assert post_event(client, sub, xml(vid, future, future + timedelta(seconds=10), "Updated new title")).status_code == 204
    assert len(client.get("/api/executions").json()) == 1
    with state.session() as db:
        assert db.scalar(select(VideoEvent).where(VideoEvent.video_id == vid)).title == "Updated new title"


def test_payloads_and_malformed_destination_guards():
    event = sample_event()
    embed = discord.payload(event, "@everyone Watch this")["embeds"][0]
    assert embed["title"].startswith("[TEST]") and embed["url"] == event.url
    assert embed["image"]["url"] == event.thumbnail_url and embed["footer"]["text"].startswith("ytRelay")
    assert discord.payload(event, "@everyone")["allowed_mentions"] == {"parse": []}
    post = telegram.payload(event, "🎬" * 2000, "-1001234")
    assert post["caption"].startswith("[TEST]") and post["caption"].endswith(event.url)
    assert len(post["caption"].encode("utf-16-le")) <= 2048
    assert post["reply_markup"]["inline_keyboard"][0][0]["url"] == event.url
    with pytest.raises(ValueError):
        discord.validate_webhook(WEBHOOK + "?redirect=https://example.org")


def test_dry_run_records_canonical_pipeline_and_masks_credentials(rig):
    client, state, provider = rig
    saved = workflow(client)
    run_id = client.post(f"/api/workflows/{saved['id']}/test").json()["id"]
    drain_queue(client, state)
    run = client.get(f"/api/executions/{run_id}").json()
    assert run["synthetic"] and run["status"] == "dry_run"
    assert run["steps"]["websub"]["status"] == "skipped"
    assert run["steps"]["formatter"]["status"] == "complete"
    assert "The Making of a Moment" in run["message"]
    assert run["deliveries"] == {}
    saved = workflow(client, both())
    response = client.get(f"/api/workflows/{saved['id']}")
    assert TOKEN not in response.text and BOT not in response.text and WEBHOOK not in response.text
    assert response.json()["destinations"]["telegram"]["configured"] is True
    with state.session() as db:
        assert all(BOT not in row.secret and WEBHOOK not in row.secret
                   for row in db.scalars(select(Destination)))
    assert provider.count("api.telegram.org") == 0


def test_destination_failure_does_not_repeat_success_on_manual_retry(rig):
    client, state, provider = rig
    saved = workflow(client, both())
    provider.telegram = [(403, {"ok": False}), (200, {"ok": True})]
    run_id = client.post(f"/api/workflows/{saved['id']}/test").json()["id"]
    drain_queue(client, state)
    run = client.get(f"/api/executions/{run_id}").json()
    assert run["status"] == "partial"
    assert run["deliveries"]["discord"]["status"] == "delivered"
    assert run["deliveries"]["telegram"]["status"] == "failed"
    assert client.post(f"/api/executions/{run_id}/retry/discord").status_code == 409
    assert client.post(f"/api/executions/{run_id}/retry/telegram").status_code == 202
    drain_queue(client, state)
    run = client.get(f"/api/executions/{run_id}").json()
    assert run["status"] == "delivered" and len(run["deliveries"]["telegram"]["attempts"]) == 2
    assert provider.count("discord.com") == 1 and provider.count("api.telegram.org") == 2


def test_429_backoff_and_ambiguous_failure(rig):
    client, state, provider = rig
    saved = workflow(client, both())
    provider.discord = [(429, {"retry_after": 15}), (200, {"id": "sent"})]
    provider.telegram = [httpx.ReadTimeout]
    run_id = client.post(f"/api/workflows/{saved['id']}/test").json()["id"]
    drain_queue(client, state)
    run = client.get(f"/api/executions/{run_id}").json()
    first = run["deliveries"]["discord"]
    assert first["status"] == "retrying" and first["retry_count"] == 1
    assert datetime.fromisoformat(first["next_attempt_at"].rstrip("Z")) > now() + timedelta(seconds=10)
    assert run["deliveries"]["telegram"]["status"] == "uncertain"
    assert "private provider URL" not in str(run)
    with state.session.begin() as db:
        db.scalar(select(Delivery).where(Delivery.platform == "discord")).next_attempt_at = now()
    drain_queue(client, state)
    assert provider.count("discord.com") == 2 and provider.count("api.telegram.org") == 1


def test_deactivation_cancels_delivery_and_unsubscribes(rig):
    client, state, provider = rig
    workflow_id, sub = active(rig)
    verify(client, sub)
    assert post_event(client, sub, xml("testing0002", now() + timedelta(seconds=1))).status_code == 204
    assert client.post(f"/api/workflows/{workflow_id}/deactivate").status_code == 200
    assert post_event(client, sub, xml("testing0003", now() + timedelta(seconds=1))).status_code == 204
    client.portal.call(reconcile, state.session, state.client, state.settings)
    assert verify(client, sub, mode="unsubscribe").status_code == 200
    assert parse_qs(provider.requests[-1].content.decode())["hub.mode"] == ["unsubscribe"]
    drain_queue(client, state)
    runs = client.get("/api/executions").json()
    assert len(runs) == 1 and runs[0]["status"] == "cancelled"
    assert provider.count("discord.com") == 0 and provider.count("api.telegram.org") == 0


def test_shared_subscription_is_renewed_before_lease_expires(rig):
    client, state, provider = rig
    workflow_id, sub = active(rig)
    verify(client, sub)
    second = workflow(client, both(), name="Second workflow")
    assert client.post(f"/api/workflows/{second['id']}/activate").status_code == 200
    client.delete(f"/api/workflows/{workflow_id}")
    client.portal.call(reconcile, state.session, state.client, state.settings)
    assert provider.count("pubsubhubbub.appspot.com") == 1
    with state.session.begin() as db:
        db.get(Subscription, CHANNEL).next_request_at = now() - timedelta(seconds=1)
    client.portal.call(reconcile, state.session, state.client, state.settings)
    with state.session() as db:
        assert db.get(Subscription, CHANNEL).status == "renewing"
    assert provider.count("pubsubhubbub.appspot.com") == 2
    assert verify(client, sub).status_code == 200


def test_rss_fallback_records_source_and_respects_polling_interval(rig):
    client, state, provider = rig
    active(rig)
    provider.feed = xml("testing0002", now() + timedelta(seconds=2))
    client.portal.call(poll, state.session, state.client)
    run = client.get("/api/executions").json()[0]
    assert run["source"] == "rss" and run["status"] == "queued"
    count = provider.count("www.youtube.com")
    client.portal.call(poll, state.session, state.client)
    assert provider.count("www.youtube.com") == count
    with state.session() as db:
        assert db.get(Preference, 1).last_poll_at is not None


def test_admin_apis_require_authentication_and_connection_test_is_labelled(rig):
    client, _, provider = rig
    unauthorized = client.post("/api/workflows/1/test", headers={"Authorization": "Bearer incorrect"})
    assert unauthorized.status_code == 401
    assert client.get("/health", headers={"Authorization": ""}).status_code == 200
    saved = workflow(client, both())
    assert client.post(f"/api/workflows/{saved['id']}/destinations/discord/test").json()["status"] == "delivered"
    assert b"[TEST]" in provider.requests[-1].content
    assert client.get(f"/api/workflows/{saved['id']}").json()["destinations"]["discord"]["tested_at"]
