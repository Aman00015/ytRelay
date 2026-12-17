import hashlib
import hmac
import json
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from ytrelay import discord, telegram
from ytrelay.config import DEFAULT_TEMPLATE, DEMO_EXAMPLE_CHANNEL_ID, Settings
from ytrelay.demo import COOKIE
from ytrelay.events import sample_event
from ytrelay.main import create_app
from ytrelay.models import Delivery, DemoWorkspace, Destination, Preference, Subscription, VideoEvent, Workflow, now
from ytrelay.scheduler import drain, poll
from ytrelay.websub import HUB, reconcile
from ytrelay.youtube import YouTubeError, feed_url, parse_channel, parse_feed

CHANNEL = "UC_x5XG1OV2P6uZZ5FSM9Ttw"
VIDEO = "aqz-KE-bpKQ"
WEBHOOK = "https://discord.com/api/webhooks/" + "1" * 18 + "/" + "a" * 55
BOT = "123456789:" + "b" * 35
VISITOR_WEBHOOK = "https://discord.com/api/webhooks/" + "2" * 18 + "/" + "c" * 55
VISITOR_BOT = "987654321:" + "d" * 35
VISITOR_CHAT = "-100987654321"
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


@pytest.fixture
def demo_rig(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DISCORD_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setenv("DEMO_TELEGRAM_BOT_TOKEN", BOT)
    monkeypatch.setenv("DEMO_TELEGRAM_CHAT_ID", "-100123456789")
    monkeypatch.setenv("DEMO_LIVE_DELIVERY_ENABLED", "true")
    settings = Settings(_env_file=None, data_dir=tmp_path, public_base_url="https://relay.example",
                        encryption_key=Fernet.generate_key().decode(), admin_token=TOKEN, public_demo_mode=True,
                        youtube_api_key="", demo_max_live_runs_per_day=2, demo_max_test_runs_per_hour=1,
                        demo_max_monitoring_subscriptions=1)
    provider = Provider()
    app = create_app(settings, transport=httpx.MockTransport(provider), schedule=False)
    with TestClient(app, base_url=settings.public_base_url) as client:
        yield client, app.state, provider


def open_demo(client):
    reply = client.post("/api/demo/workspace")
    assert reply.status_code == 200, reply.text
    return reply, reply.json()["workflow"]


def demo_path(saved):
    return f"/api/demo/workflows/{saved['id']}"


def save_demo(client, saved, **changes):
    body = {key: saved[key] for key in ("name", "channel_id", "template", "layout")}
    return client.put(demo_path(saved), json={**body, **changes})


def test_public_workspace_isolated_from_other_visitors_and_admin(demo_rig):
    client, _, provider = demo_rig
    admin = {"Authorization": f"Bearer {TOKEN}"}
    assert client.get("/api/mode").json() == {"public_demo": True}
    assert client.get("/api/workflows").status_code == 401
    assert client.get("/api/settings").status_code == 401
    assert client.put("/api/settings", json={}).status_code == 401
    private = client.post("/api/workflows", headers=admin, json={"name": "Private", "template": DEFAULT_TEMPLATE}).json()
    private_run = client.post(f"/api/workflows/{private['id']}/test", headers=admin).json()
    reply, first = open_demo(client)
    token = client.cookies.get(COOKIE)
    assert all(flag in reply.headers["set-cookie"] for flag in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"))
    assert reply.headers["cache-control"] == "no-store"
    assert first["channel_id"] == DEMO_EXAMPLE_CHANNEL_ID
    assert all(destination["configured"] for destination in first["destinations"].values())
    resolved = client.post("/api/demo/channels/resolve", json={"value": f"https://www.youtube.com/channel/{CHANNEL}"}).json()
    assert resolved["channel_id"] == CHANNEL
    assert provider.count("www.googleapis.com") == 0
    edited = save_demo(client, first, channel_id=CHANNEL, layout={"youtube": {"x": 100, "y": 245}},
                       destinations={"telegram": {"enabled": False}}).json()
    assert edited["channel_name"] == resolved["channel_name"] and edited["layout"]["youtube"]["x"] == 100
    assert not edited["destinations"]["telegram"]["enabled"]
    assert save_demo(client, edited, destinations={"discord": {"webhook_url": "https://outside.example/webhook"}}).status_code == 422
    assert save_demo(client, edited, template="a" * 4001).status_code == 422
    assert client.get(demo_path(private)).status_code == 404
    assert client.get(f"/api/demo/executions/{private_run['id']}").status_code == 404
    assert client.post("/api/demo/workspace/reset", headers={"Origin": "https://outside.example"}).status_code == 403
    run = client.post(f"{demo_path(first)}/test").json()
    client.cookies.clear()
    _, second = open_demo(client)
    assert first["id"] != second["id"]
    assert client.get(demo_path(first)).status_code == 404
    assert save_demo(client, first, template="Attempt to edit").status_code == 404
    assert client.post(f"{demo_path(first)}/test").status_code == 404
    assert client.post(f"{demo_path(first)}/destinations/discord/test").status_code == 404
    assert client.get(f"/api/demo/executions/{run['id']}").status_code == 404
    assert client.get("/api/demo/executions").json() == []
    assert client.get("/api/workflows", headers=admin).json()[0]["id"] == private["id"]
    assert [row["id"] for row in client.get("/api/executions", headers=admin).json()] == [private_run["id"]]
    client.cookies.clear()
    client.cookies.set(COOKIE, token)
    reset = client.post("/api/demo/workspace/reset").json()["workflow"]
    assert reset["id"] != first["id"] and reset["channel_id"] == DEMO_EXAMPLE_CHANNEL_ID and reset["layout"] == {}
    assert client.get("/api/demo/executions").json() == []
    assert "hourly" in client.post(f"{demo_path(reset)}/test").json()["demo_delivery"]["reason"]


def test_public_live_delivery_uses_fixed_payload_and_reports_provider_outcomes(demo_rig, caplog):
    client, state, provider = demo_rig
    provider.telegram = [(403, {"description": f"secret {BOT}"})]
    reply, saved = open_demo(client)
    template = "@everyone @channel https://outside.example {{video_title}}"
    assert save_demo(client, saved, template=template).status_code == 200
    queued = client.post(f"{demo_path(saved)}/test")
    assert queued.status_code == 202 and queued.json()["synthetic"] is True
    assert queued.json()["demo_delivery"] == {"mode": "live", "reason": None}
    drain_queue(client, state)
    result = client.get(f"/api/demo/executions/{queued.json()['id']}")
    run = result.json()
    assert run["status"] == "partial" and run["deliveries"]["telegram"]["status"] == "failed"
    assert run["deliveries"]["discord"]["status"] == "delivered"
    assert run["message"] == template.replace("{{video_title}}", "The Making of a Moment")
    assert run["steps"]["formatter"]["status"] == "complete"
    assert run["steps"]["websub"]["status"] == "skipped"
    assert client.post(f"/api/demo/executions/{run['id']}/retry/telegram").status_code == 404
    outbound = [request for request in provider.requests if request.method == "POST"]
    assert {str(request.url).split("?")[0] for request in outbound} == {
        WEBHOOK, f"https://api.telegram.org/bot{BOT}/sendPhoto",
    }
    assert all(b"[TEST]" in request.content and b"outside.example" not in request.content and b"@" not in request.content
               for request in outbound)
    discord_request = next(request for request in outbound if request.url.host == "discord.com")
    assert json.loads(discord_request.content)["allowed_mentions"] == {"parse": []}
    assert all(secret not in reply.text + queued.text + result.text + caplog.text
               for secret in (WEBHOOK, BOT, "-100123456789", TOKEN))
    limited = client.post(f"{demo_path(saved)}/test").json()
    assert limited["demo_delivery"]["mode"] == "dry_run" and "hourly" in limited["demo_delivery"]["reason"]
    drain_queue(client, state)
    assert client.get(f"/api/demo/executions/{limited['id']}").json()["status"] == "dry_run"
    assert provider.count("discord.com") == provider.count("api.telegram.org") == 1


def test_visitor_credentials_are_scoped_and_connection_tests_share_the_live_quota(demo_rig, caplog):
    client, state, provider = demo_rig
    state.settings.demo_max_test_runs_per_hour = 2
    _, first = open_demo(client)
    first_cookie = client.cookies.get(COOKIE)
    assert all(not dest["personal"] and dest["preconfigured"] for dest in first["destinations"].values())
    visitor = {"discord": {"webhook_url": VISITOR_WEBHOOK},
               "telegram": {"bot_token": VISITOR_BOT, "chat_id": VISITOR_CHAT}}
    edited = save_demo(client, first, destinations=visitor)
    assert edited.status_code == 200
    assert all(dest["configured"] and dest["personal"] for dest in edited.json()["destinations"].values())
    with state.session() as db:
        saved = list(db.scalars(select(Destination).where(Destination.workflow_id == first["id"])))
        assert len(saved) == 2
        assert all(dest.secret and dest.secret.startswith("gAAAA") for dest in saved)

    discord_test = client.post(f"{demo_path(first)}/destinations/discord/test")
    assert discord_test.status_code == 202
    drain_queue(client, state)
    discord_result = client.get(f"/api/demo/executions/{discord_test.json()['id']}")
    assert discord_result.json()["status"] == "delivered"
    assert set(discord_result.json()["deliveries"]) == {"discord"}
    assert str(provider.requests[-1].url).split("?")[0] == VISITOR_WEBHOOK
    after_test = client.get(demo_path(first)).json()["destinations"]
    assert after_test["discord"]["tested_at"] and not after_test["telegram"]["tested_at"]

    telegram_test = client.post(f"{demo_path(first)}/destinations/telegram/test")
    assert telegram_test.status_code == 202
    drain_queue(client, state)
    telegram_result = client.get(f"/api/demo/executions/{telegram_test.json()['id']}")
    assert telegram_result.json()["status"] == "delivered"
    assert set(telegram_result.json()["deliveries"]) == {"telegram"}
    assert str(provider.requests[-1].url) == f"https://api.telegram.org/bot{VISITOR_BOT}/sendPhoto"
    assert json.loads(provider.requests[-1].content)["chat_id"] == VISITOR_CHAT
    exhausted = client.post(f"{demo_path(first)}/test").json()["demo_delivery"]
    assert exhausted["mode"] == "dry_run" and "hourly" in exhausted["reason"]

    client.cookies.clear()
    _, second = open_demo(client)
    assert all(not dest["personal"] for dest in second["destinations"].values())
    assert client.get(demo_path(first)).status_code == 404
    assert save_demo(client, first, destinations=both()).status_code == 404
    assert state.settings.demo_destinations == {
        "discord": {"webhook_url": WEBHOOK}, "telegram": {"bot_token": BOT, "chat_id": "-100123456789"},
    }
    client.cookies.clear()
    client.cookies.set(COOKIE, first_cookie)
    cleared = save_demo(client, first, destinations={"discord": {"clear": True}, "telegram": {"clear": True}})
    assert all(dest["preconfigured"] and not dest["personal"] and not dest["tested_at"]
               for dest in cleared.json()["destinations"].values())
    responses = edited.text + discord_test.text + discord_result.text + telegram_result.text + cleared.text
    assert all(secret not in responses + caplog.text for secret in (VISITOR_WEBHOOK, VISITOR_BOT, VISITOR_CHAT))


def test_kill_switch_covers_queued_and_new_executions(demo_rig):
    client, state, provider = demo_rig
    _, saved = open_demo(client)
    assert save_demo(client, saved, destinations={"discord": {"webhook_url": VISITOR_WEBHOOK}}).status_code == 200
    waiting = client.post(f"{demo_path(saved)}/test").json()
    state.settings.demo_live_delivery_enabled = False
    dry_run = client.post(f"{demo_path(saved)}/test").json()
    drain_queue(client, state)
    runs = client.get("/api/demo/executions").json()
    assert {run["id"] for run in runs} == {waiting["id"], dry_run["id"]}
    assert all(run["status"] == "dry_run" and run["demo_delivery"]["mode"] == "dry_run"
               and "disabled" in run["demo_delivery"]["reason"] for run in runs)
    assert provider.requests == []


def test_public_websub_expiry_and_global_budget_for_uploads_and_tests(demo_rig):
    client, state, provider = demo_rig
    state.settings.demo_max_live_runs_per_day = 1
    _, saved = open_demo(client)
    first_cookie = client.cookies.get(COOKIE)
    assert save_demo(client, saved, channel_id=CHANNEL,
                     destinations={"discord": {"webhook_url": VISITOR_WEBHOOK}}).status_code == 200
    monitored = client.post(f"{demo_path(saved)}/activate").json()
    assert monitored["active"] and monitored["monitoring_until"]
    client.portal.call(reconcile, state.session, state.client, state.settings)
    fields = parse_qs(provider.requests[-1].content.decode())
    assert fields["hub.lease_seconds"] == ["1800"]
    assert fields["hub.callback"][0].startswith("https://relay.example/webhooks/youtube/")
    with state.session() as db:
        sub = db.get(Subscription, CHANNEL)
    assert client.get(demo_path(saved)).json()["subscription"]["status"] == "pending"
    assert verify(client, sub).status_code == 200
    assert client.get(demo_path(saved)).json()["subscription"]["status"] == "subscribed"
    assert post_event(client, sub, xml()).status_code == 204
    assert client.get("/api/demo/executions").json() == []
    fresh = xml("testing0002", now() + timedelta(seconds=2))
    assert post_event(client, sub, fresh, signature=False).status_code == 204
    assert client.get("/api/demo/executions").json() == []
    provider.feed = fresh
    assert post_event(client, sub, fresh, signature=False).status_code == 204
    assert post_event(client, sub, fresh).status_code == 204
    drain_queue(client, state)
    upload, = client.get("/api/demo/executions").json()
    assert upload["source"] == "websub" and upload["status"] == "delivered" and not upload["synthetic"]
    assert upload["steps"]["websub"]["status"] == "complete"
    assert any(request.url.host == "discord.com" and str(request.url).split("?")[0] == VISITOR_WEBHOOK
               for request in provider.requests)
    blocked = client.post(f"{demo_path(saved)}/test").json()
    assert blocked["demo_delivery"]["mode"] == "dry_run" and "daily" in blocked["demo_delivery"]["reason"]
    second_upload = xml("testing0003", now() + timedelta(seconds=3))
    assert post_event(client, sub, second_upload).status_code == 204
    drain_queue(client, state)
    assert client.get("/api/demo/executions").json()[0]["status"] == "dry_run"
    assert provider.count("discord.com") == provider.count("api.telegram.org") == 1
    client.cookies.clear()
    _, second = open_demo(client)
    assert save_demo(client, second, channel_id=CHANNEL).status_code == 200
    assert client.post(f"{demo_path(second)}/activate").status_code == 429
    other_run = client.post(f"{demo_path(second)}/test").json()
    assert other_run["demo_delivery"]["mode"] == "dry_run" and "daily" in other_run["demo_delivery"]["reason"]
    client.cookies.clear()
    client.cookies.set(COOKIE, first_cookie)
    with state.session.begin() as db:
        first = db.scalar(select(DemoWorkspace).where(DemoWorkspace.workflow_id == saved["id"]))
        first.monitoring_until = now() - timedelta(seconds=1)
    assert client.get(demo_path(saved)).json()["active"] is False
    client.portal.call(reconcile, state.session, state.client, state.settings)
    assert parse_qs(provider.requests[-1].content.decode())["hub.mode"] == ["unsubscribe"]
    assert verify(client, sub, mode="unsubscribe").status_code == 200
    client.portal.call(reconcile, state.session, state.client, state.settings)
    with state.session.begin() as db:
        assert db.get(Subscription, CHANNEL) is None
        first = db.scalar(select(DemoWorkspace).where(DemoWorkspace.workflow_id == saved["id"]))
        first.expires_at = now() - timedelta(seconds=1)
    assert client.get("/api/demo/executions").status_code == 410
    client.portal.call(reconcile, state.session, state.client, state.settings)
    with state.session() as db:
        assert db.get(Workflow, saved["id"]) is None
    _, reopened = open_demo(client)
    assert reopened["channel_id"] == DEMO_EXAMPLE_CHANNEL_ID
    assert client.get("/api/demo/executions").json() == []


def test_public_write_rate_and_request_size_limits(demo_rig, monkeypatch):
    client, state, provider = demo_rig
    monkeypatch.setattr("ytrelay.main.monotonic", lambda: 999.0)
    state.settings.demo_mutations_per_minute = 2
    _, saved = open_demo(client)
    assert client.post(f"{demo_path(saved)}/test").status_code == 202
    assert client.put(demo_path(saved), content=b"x" * 32769).status_code == 413
    too_many = client.post(f"{demo_path(saved)}/test")
    assert too_many.status_code == 429 and too_many.headers["retry-after"] == "60"
    assert len(client.get("/api/demo/executions").json()) == 1
    assert provider.requests == []
