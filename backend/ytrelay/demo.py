import hashlib
import re
import secrets
from datetime import timedelta

from fastapi import HTTPException, Request
from sqlalchemy import delete, exists, func, select

from .config import DEFAULT_TEMPLATE, DEMO_EXAMPLE_CHANNEL_ID, Settings
from .models import DemoLiveRun, DemoTopic, DemoWorkspace, Destination, Execution, Subscription, VideoEvent, Workflow, now
from .youtube import CHANNEL, VIDEO

COOKIE = "__Host-ytrelay-demo"
MAX_WORKSPACES = 500
DELIVERY_STEP = "demo_delivery"
LIVE_OFF = "Live demo delivery is disabled. No external notification was sent."
SAMPLE_VIDEO = "aqz-KE-bpKQ"


def session_id(token: str | None) -> str | None:
    if token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return hashlib.sha256(token.encode()).hexdigest()
    return None


def check_origin(request: Request):
    origin = request.headers.get("origin")
    allowed = {str(request.base_url).rstrip("/"), request.app.state.settings.public_base_url}
    if request.headers.get("sec-fetch-site") not in {None, "same-origin", "none"} or (origin and origin not in allowed):
        raise HTTPException(403, "Open the demo on its own origin.")


def workspace_for(db, key: str | None):
    workspace = db.get(DemoWorkspace, key) if key else None
    if not workspace or workspace.expires_at <= now():
        raise HTTPException(410, "Your demo workspace expired. Refresh the page to start again.")
    return workspace


def create_workspace(db, settings: Settings, key: str):
    count = db.scalar(select(func.count()).select_from(DemoWorkspace).where(DemoWorkspace.expires_at > now()))
    if count >= MAX_WORKSPACES:
        raise HTTPException(429, "All demo workspaces are in use. Try again in a few minutes.")
    workflow = example_workflow(db, settings)
    workspace = DemoWorkspace(id=key, workflow_id=workflow.id, expires_at=now() + ttl(settings))
    db.add(workspace)
    db.flush()
    return workspace, workflow


def example_workflow(db, settings: Settings):
    channel_id = settings.demo_default_youtube_channel_id
    workflow = Workflow(name="YouTube upload announcements", template=DEFAULT_TEMPLATE, channel_id=channel_id,
                        channel_name="Blender" if channel_id == DEMO_EXAMPLE_CHANNEL_ID else "Example YouTube channel")
    db.add(workflow)
    db.flush()
    db.add_all(Destination(workflow_id=workflow.id, platform=platform) for platform in ("discord", "telegram"))
    db.flush()
    return workflow


def ttl(settings: Settings) -> timedelta:
    return timedelta(minutes=settings.demo_session_ttl_minutes)


def open_workspace(db, settings: Settings, token: str | None):
    key = session_id(token)
    if key is None:
        token = secrets.token_urlsafe(32)
        key = session_id(token)
    workspace = db.get(DemoWorkspace, key)
    if workspace and workspace.expires_at > now():
        workspace.expires_at = now() + ttl(settings)
        return token, workspace, db.get(Workflow, workspace.workflow_id)
    if workspace:
        remove_workspace(db, workspace)
    workspace, workflow = create_workspace(db, settings, key)
    return token, workspace, workflow


def remove_workspace(db, workspace):
    delete_workflow(db, workspace.workflow_id)
    db.expunge(workspace)


def reset_workspace(db, settings: Settings, workspace):
    old_id = workspace.workflow_id
    workflow = example_workflow(db, settings)
    workspace.workflow_id, workspace.monitoring_until = workflow.id, None
    workspace.expires_at = now() + ttl(settings)
    db.flush()
    delete_workflow(db, old_id)
    return workflow


def delete_workflow(db, workflow_id):
    event_ids = list(db.scalars(select(Execution.video_event_id).where(Execution.workflow_id == workflow_id)))
    db.execute(delete(Execution).where(Execution.workflow_id == workflow_id))
    db.execute(delete(Workflow).where(Workflow.id == workflow_id))
    if event_ids:
        db.execute(delete(VideoEvent).where(VideoEvent.id.in_(event_ids), ~exists().where(
            Execution.video_event_id == VideoEvent.id,
        )))


def expire_workspaces(db, settings: Settings):
    current = now()
    query = select(DemoWorkspace)
    if settings.public_demo_mode:
        query = query.where(DemoWorkspace.expires_at <= current)
    for workspace in db.scalars(query).all():
        remove_workspace(db, workspace)
    active = db.scalars(select(DemoWorkspace).where(DemoWorkspace.monitoring_until <= current)).all()
    for workspace in active:
        db.get(Workflow, workspace.workflow_id).active = False
        workspace.monitoring_until = None
    db.execute(delete(DemoLiveRun).where(DemoLiveRun.created_at < current.replace(hour=0, minute=0, second=0, microsecond=0)
                                        - timedelta(hours=1)))


def monitoring(workspace):
    current = now()
    return workspace.expires_at > current and workspace.monitoring_until is not None and workspace.monitoring_until > current


def monitoring_slots_used(db, channel_id: str) -> int:
    current = now()
    active_topics = select(Workflow.channel_id).join(DemoWorkspace).where(
        Workflow.active.is_(True), DemoWorkspace.expires_at > current, DemoWorkspace.monitoring_until > current,
    )
    sessions = db.scalar(select(func.count()).select_from(active_topics.subquery()))
    private_topics = select(Workflow.channel_id).where(
        Workflow.active.is_(True), Workflow.id.not_in(select(DemoWorkspace.workflow_id)),
    )
    closing_topics = db.scalar(select(func.count()).select_from(DemoTopic).join(Subscription).where(
        DemoTopic.channel_id != channel_id, DemoTopic.channel_id.not_in(active_topics),
        DemoTopic.channel_id.not_in(private_topics), Subscription.status.not_in(("polling", "unsubscribed")),
        (Subscription.expires_at > current) | (Subscription.pending_mode == "subscribe"),
    ))
    return sessions + closing_topics


def reserve_delivery(db, settings: Settings, workspace, event) -> str | None:
    if not settings.public_demo_mode or not settings.demo_live_delivery_enabled:
        return LIVE_OFF
    synthetic = event.source == "test"
    if not synthetic and not (VIDEO.fullmatch(event.video_id) and CHANNEL.fullmatch(event.channel_id)):
        return "The upload metadata could not be validated. No external notification was sent."
    current = now()
    runs = select(func.count()).select_from(DemoLiveRun)
    if synthetic and db.scalar(runs.where(
        DemoLiveRun.session_id == workspace.id, DemoLiveRun.synthetic.is_(True),
        DemoLiveRun.created_at > current - timedelta(hours=1),
    )) >= settings.demo_max_test_runs_per_hour:
        return "This workspace reached its hourly live test limit. No external notification was sent."
    start_of_day = current.replace(hour=0, minute=0, second=0, microsecond=0)
    if db.scalar(runs.where(DemoLiveRun.created_at >= start_of_day)) >= settings.demo_max_live_runs_per_day:
        return "The demo reached its daily live delivery limit. No external notification was sent."
    # Flush so subsequent executions in the same upload batch count this reservation.
    db.add(DemoLiveRun(session_id=workspace.id, synthetic=synthetic, created_at=current))
    db.flush()
    return None


def announcement(event):
    synthetic = event.source == "test"
    video_id = SAMPLE_VIDEO if synthetic else event.video_id
    title = "Synthetic YouTube upload" if synthetic else "New YouTube upload"
    return VideoEvent(source=event.source, title=title, channel_name="ytRelay Public Demo",
                      published_at=event.published_at, url=f"https://www.youtube.com/watch?v={video_id}",
                      thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"), f"ytRelay Public Demo · {title}"
