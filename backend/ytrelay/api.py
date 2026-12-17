import hmac
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import desc, select

from . import demo, discord, events, telegram, websub
from .config import DEFAULT_TEMPLATE, MAX_XML_BYTES
from .models import Delivery, DemoWorkspace, Destination, Execution, Preference, Subscription, VideoEvent, Workflow, now
from .notifications import credentials, protect, render, send
from .schemas import Platform, PreferenceInput, ResolveInput, WorkflowInput
from .youtube import YouTubeError, get_feed, parse_feed, resolve_channel


def authorize(request: Request):
    settings = request.app.state.settings
    if settings.admin_token:
        wanted = f"Bearer {settings.admin_token}".encode()
        if hmac.compare_digest(request.headers.get("Authorization", "").encode(), wanted):
            return
        raise HTTPException(401, "Enter the workspace access token.")
    if settings.public_demo_mode:
        raise HTTPException(401, "Set ADMIN_TOKEN to access the administrative API.")
    host = request.url.hostname
    origin = request.headers.get("origin")
    loopback = {"localhost", "127.0.0.1", "::1"}
    allowed = {v.strip() for v in settings.cors_origins.split(",")}
    if (request.client and request.client.host in loopback and host in loopback
            and (not origin or origin in allowed or origin == str(request.base_url).rstrip("/"))):
        return
    raise HTTPException(401, "Set ADMIN_TOKEN to access this workspace remotely.")


router = APIRouter(prefix="/api", dependencies=[Depends(authorize)])
public = APIRouter(prefix="/api")
callbacks = APIRouter(prefix="/webhooks/youtube")


def database(request: Request):
    return request.app.state.session


def settings_for(request: Request):
    return request.app.state.settings


def timestamp(value):
    return value.isoformat() + "Z" if value is not None else None


def get_row(db, model, key):
    row = db.get(model, key)
    if row is None:
        raise HTTPException(404, "This item could not be found.")
    return row


def demo_workspace(db, request):
    key = getattr(request.state, "demo_session", None)
    return demo.workspace_for(db, key) if key else None


def workflow_access(db, workflow_id, workspace):
    if workspace:
        return workflow_id == workspace.workflow_id
    return db.scalar(select(DemoWorkspace.id).where(DemoWorkspace.workflow_id == workflow_id)) is None


def scoped_row(db, request, model, key):
    row = get_row(db, model, key)
    workflow_id = row.id if model is Workflow else row.workflow_id
    if not workflow_access(db, workflow_id, demo_workspace(db, request)):
        raise HTTPException(404, "This item could not be found.")
    return row


def status_for(db, workflow, active):
    if not active:
        return {"status": "inactive", "expires_at": None, "error": None}
    row = db.get(Subscription, workflow.channel_id)
    return {"status": row.status if row else "polling",
            "expires_at": timestamp(row.expires_at) if row else None,
            "error": row.error if row else None}


def show_destination(destination, preconfigured=None):
    status = {"enabled": destination.enabled, "configured": bool(destination.secret),
              "tested_at": timestamp(destination.tested_at)}
    if preconfigured is not None:
        status.update(configured=status["configured"] or preconfigured,
                      personal=bool(destination.secret), preconfigured=preconfigured)
    return status


def show_workflow(db, workflow, settings=None, workspace=None):
    destinations = db.scalars(select(Destination).where(Destination.workflow_id == workflow.id))
    last = db.scalar(select(Execution).where(Execution.workflow_id == workflow.id).order_by(desc(Execution.id)).limit(1))
    active = workflow.active and (workspace is None or demo.monitoring(workspace))
    return {
        "id": workflow.id, "name": workflow.name, "channel_id": workflow.channel_id,
        "channel_name": workflow.channel_name, "active": active, "template": workflow.template,
        "layout": workflow.layout, "created_at": timestamp(workflow.created_at),
        "updated_at": timestamp(workflow.updated_at), "subscription": status_for(db, workflow, active),
        "monitoring_until": timestamp(workspace.monitoring_until) if workspace and active else None,
        "last_execution": {"id": last.id, "status": last.status, "created_at": timestamp(last.created_at)} if last else None,
        "destinations": {d.platform: show_destination(d, d.platform in settings.demo_destinations if workspace else None)
                         for d in destinations},
    }


def workflow_response(db, request, workflow):
    return show_workflow(db, workflow, settings_for(request), demo_workspace(db, request))


def update_destination(db, settings, workflow, platform, change):
    dest = db.scalar(select(Destination).where(Destination.workflow_id == workflow.id, Destination.platform == platform))
    if dest is None:
        dest = Destination(workflow_id=workflow.id, platform=platform, enabled=True, revision=0)
        db.add(dest)
    changed = False
    if change.clear:
        changed = bool(dest.secret)
        dest.secret = None
    elif change.webhook_url or change.bot_token or change.chat_id:
        try:
            if platform == "discord":
                config = {"webhook_url": discord.validate_webhook(change.webhook_url or "")}
            else:
                try:
                    stored = credentials(settings, dest)
                except (InvalidToken, ValueError):
                    stored = {}
                config = telegram.validate_bot(change.bot_token or stored.get("bot_token", ""),
                                               change.chat_id or stored.get("chat_id", ""))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        dest.secret = protect(settings, config)
        changed = True
    if changed:
        dest.tested_at = None
    if changed or dest.enabled != change.enabled:
        dest.revision += 1
    dest.enabled = change.enabled


def show_execution(db, execution, event):
    return {
        "id": execution.id, "workflow_id": execution.workflow_id, "workflow_name": execution.workflow_name,
        "title": event.title, "video_id": event.video_id, "video_url": event.url, "thumbnail_url": event.thumbnail_url,
        "channel_name": event.channel_name, "published_at": timestamp(event.published_at),
        "source": event.source, "synthetic": event.source == "test", "status": execution.status,
        "current_step": execution.current_step, "message": execution.message,
        "steps": {key: step for key, step in execution.steps.items() if key != demo.DELIVERY_STEP},
        "demo_delivery": execution.steps.get(demo.DELIVERY_STEP),
        "created_at": timestamp(execution.created_at), "finished_at": timestamp(execution.finished_at),
        "deliveries": {d.platform: {"status": d.status, "attempts": d.attempts, "retry_count": d.retry_count,
                                    "error": d.error, "next_attempt_at": timestamp(d.next_attempt_at)}
                       for d in events.get_deliveries(db, execution.id)},
    }


@router.get("/workflows")
async def list_workflows(request: Request):
    with database(request)() as db:
        rows = db.scalars(select(Workflow).where(Workflow.id.not_in(select(DemoWorkspace.workflow_id)))
                          .order_by(desc(Workflow.updated_at), desc(Workflow.id))).all()
        return [show_workflow(db, row) for row in rows]


@router.get("/workflows/{workflow_id}")
async def read_workflow(workflow_id: int, request: Request):
    with database(request)() as db:
        return workflow_response(db, request, scoped_row(db, request, Workflow, workflow_id))


@router.post("/channels/resolve")
async def resolve(body: ResolveInput, request: Request):
    try:
        channel_id, feed = await resolve_channel(request.app.state.client, body.value, settings_for(request).youtube_api_key)
    except YouTubeError as exc:
        raise HTTPException(422, str(exc)) from exc
    if getattr(request.state, "demo_session", None):
        with database(request).begin() as db:
            workspace = demo_workspace(db, request)
            workflow = db.get(Workflow, workspace.workflow_id)
            if workflow.channel_id == channel_id:
                workflow.channel_name = feed.name
    return {"channel_id": channel_id, "channel_name": feed.name, "recent_uploads": len(feed.uploads)}


async def persist_workflow(request: Request, body: WorkflowInput, workflow_id: int | None = None):
    session = database(request)
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Give your workflow a name.")
    previous_id = previous_name = None
    if workflow_id is not None:
        with session() as db:
            workflow = scoped_row(db, request, Workflow, workflow_id)
            workspace = demo_workspace(db, request)
            previous_id, previous_name = workflow.channel_id, workflow.channel_name
            if workflow.active and (not workspace or demo.monitoring(workspace)) and body.channel_id != previous_id:
                raise HTTPException(409, "Deactivate the workflow before changing its channel.")
    channel_name = previous_name
    if body.channel_id != previous_id:
        channel_name = None
        if body.channel_id:
            try:
                channel_name = (await get_feed(request.app.state.client, body.channel_id)).name
            except YouTubeError as exc:
                raise HTTPException(422, str(exc)) from exc
    with session.begin() as db:
        if workflow_id is None:
            workflow = Workflow(name=name, template=body.template)
            db.add(workflow)
            db.flush()
        else:
            workflow = scoped_row(db, request, Workflow, workflow_id)
            workspace = demo_workspace(db, request)
            if workspace and not demo.monitoring(workspace):
                workflow.active, workspace.monitoring_until = False, None
            if workflow.channel_id != previous_id or (workflow.active and workflow.channel_id != body.channel_id):
                raise HTTPException(409, "The selected channel changed. Reload the workflow and try again.")
        workflow.name, workflow.template = name, body.template
        workflow.channel_id, workflow.channel_name = body.channel_id, channel_name
        workflow.layout = {key: value.model_dump() for key, value in body.layout.items()}
        workflow.updated_at = now()
        for platform, change in body.destinations.items():
            update_destination(db, settings_for(request), workflow, platform, change)
        db.flush()
        return workflow_response(db, request, workflow)


@router.post("/workflows", status_code=201)
async def create(request: Request, body: WorkflowInput):
    return await persist_workflow(request, body)


@router.put("/workflows/{workflow_id}")
async def save(workflow_id: int, request: Request, body: WorkflowInput):
    return await persist_workflow(request, body, workflow_id)


@router.post("/workflows/{workflow_id}/activate")
async def activate(workflow_id: int, request: Request):
    session = database(request)
    settings = settings_for(request)
    with session() as db:
        workflow = scoped_row(db, request, Workflow, workflow_id)
        workspace = demo_workspace(db, request)
        if workflow.active and (not workspace or demo.monitoring(workspace)):
            return workflow_response(db, request, workflow)
        channel_id = workflow.channel_id
    if not channel_id:
        raise HTTPException(422, "Resolve a public YouTube channel before activating.")
    if not settings.public_base_url:
        message = ("Upload monitoring requires a public HTTPS callback. You can still run a synthetic test." if workspace
                   else "Set PUBLIC_BASE_URL to your backend HTTPS address and restart to enable WebSub.")
        raise HTTPException(409, message)
    cutoff = now().replace(microsecond=0)
    try:
        feed = await get_feed(request.app.state.client, channel_id)
    except YouTubeError as exc:
        raise HTTPException(422, str(exc)) from exc
    with session.begin() as db:
        workflow = scoped_row(db, request, Workflow, workflow_id)
        workspace = demo_workspace(db, request)
        if workflow.channel_id != channel_id:
            raise HTTPException(409, "The selected channel changed. Save and try again.")
        if not workflow.active or (workspace and not demo.monitoring(workspace)):
            if workspace:
                current = now()
                if demo.monitoring_slots_used(db, channel_id) >= settings.demo_max_monitoring_subscriptions:
                    raise HTTPException(429, "All demo monitoring slots are in use. Try later or run a synthetic test.")
                workspace.monitoring_until = current + demo.ttl(settings)
                workspace.expires_at = workspace.monitoring_until
            else:
                destination = db.scalar(select(Destination.id).where(
                    Destination.workflow_id == workflow_id, Destination.enabled.is_(True), Destination.secret.is_not(None),
                ).limit(1))
                if destination is None:
                    raise HTTPException(422, "Connect and enable at least one destination before activating.")
            workflow.active = True
            workflow.activated_at = cutoff
            workflow.baseline = [upload.video_id for upload in feed.uploads]
            workflow.channel_name = feed.name
            websub.subscription(db, channel_id, temporary=workspace is not None)
            db.flush()
        return workflow_response(db, request, workflow)


@router.post("/workflows/{workflow_id}/deactivate")
async def deactivate(workflow_id: int, request: Request):
    with database(request).begin() as db:
        workflow = scoped_row(db, request, Workflow, workflow_id)
        workspace = demo_workspace(db, request)
        if workspace:
            workspace.monitoring_until = None
        workflow.active = False
        events.cancel_workflow(db, workflow)
        return workflow_response(db, request, workflow)


@router.delete("/workflows/{workflow_id}", status_code=204)
async def delete(workflow_id: int, request: Request):
    with database(request).begin() as db:
        workflow = scoped_row(db, request, Workflow, workflow_id)
        events.cancel_workflow(db, workflow, include_tests=True)
        db.delete(workflow)
    return Response(status_code=204)


def queue_workflow_test(workflow_id: int, request: Request, platform: Platform | None = None):
    with database(request).begin() as db:
        workflow = scoped_row(db, request, Workflow, workflow_id)
        execution = events.queue_test(db, workflow, settings_for(request), demo_workspace(db, request), platform=platform)
        return show_execution(db, execution, db.get(VideoEvent, execution.video_event_id))


@router.post("/workflows/{workflow_id}/test", status_code=202)
async def test_workflow(workflow_id: int, request: Request):
    return queue_workflow_test(workflow_id, request)


@router.post("/workflows/{workflow_id}/destinations/{platform}/test")
async def test_connection(workflow_id: int, platform: Platform, request: Request):
    session, settings = database(request), settings_for(request)
    with session() as db:
        workflow = scoped_row(db, request, Workflow, workflow_id)
        dest = db.scalar(select(Destination).where(Destination.workflow_id == workflow_id, Destination.platform == platform))
        if not dest or not dest.secret:
            raise HTTPException(422, "Save the connection credentials before testing.")
        try:
            config = credentials(settings, dest)
        except (InvalidToken, ValueError) as exc:
            raise HTTPException(422, "Stored credentials could not be decrypted. Reconnect the destination.") from exc
        event = events.sample_event(workflow)
        dest_id, revision, text = dest.id, dest.revision, render(workflow.template, event)
    result = await send(request.app.state.client, platform, config, event, text)
    if result.status != "delivered":
        code = 429 if result.http_status == 429 else 502
        raise HTTPException(code, result.error, headers={"Retry-After": str(result.retry_after)} if code == 429 else None)
    with session.begin() as db:
        dest = db.get(Destination, dest_id)
        if dest and dest.revision == revision:
            dest.tested_at = now()
    return {"status": result.status}


@router.get("/executions")
async def list_executions(request: Request, workflow_id: int | None = None,
                          limit: int = Query(50, ge=1, le=100), before: int | None = Query(None, ge=1)):
    with database(request)() as db:
        query = select(Execution, VideoEvent).join(VideoEvent).order_by(desc(Execution.id)).limit(limit)
        workspace = demo_workspace(db, request)
        if workspace:
            query = query.where(Execution.workflow_id == workspace.workflow_id)
        else:
            query = query.where(Execution.workflow_id.is_(None) | Execution.workflow_id.not_in(select(DemoWorkspace.workflow_id)))
        if workflow_id is not None:
            query = query.where(Execution.workflow_id == workflow_id)
        if before is not None:
            query = query.where(Execution.id < before)
        return [show_execution(db, execution, event) for execution, event in db.execute(query)]


@router.get("/executions/{execution_id}")
async def read_execution(execution_id: int, request: Request):
    with database(request)() as db:
        execution = scoped_row(db, request, Execution, execution_id)
        return show_execution(db, execution, db.get(VideoEvent, execution.video_event_id))


@router.post("/executions/{execution_id}/retry/{platform}", status_code=202)
async def retry(execution_id: int, platform: Platform, request: Request):
    with database(request).begin() as db:
        execution = scoped_row(db, request, Execution, execution_id)
        event = db.get(VideoEvent, execution.video_event_id)
        workflow = db.get(Workflow, execution.workflow_id) if execution.workflow_id else None
        if not workflow or (event.source != "test" and not workflow.active):
            raise HTTPException(409, "Activate the original workflow before retrying.")
        delivery = db.scalar(select(Delivery).where(
            Delivery.execution_id == execution_id, Delivery.platform == platform,
        ))
        if not delivery or delivery.status not in {"failed", "uncertain"}:
            raise HTTPException(409, "Only failed or unconfirmed deliveries can be retried.")
        dest = db.get(Destination, delivery.destination_id) if delivery.destination_id else None
        if not dest or not dest.enabled or not dest.secret:
            raise HTTPException(409, "Connect and enable this destination before retrying.")
        delivery.destination_revision = dest.revision
        delivery.status, delivery.error, delivery.retry_count = "queued", None, 0
        delivery.next_attempt_at = now()
        events.reflect(db, execution)
        return show_execution(db, execution, event)


@router.get("/settings")
async def get_settings(request: Request):
    with database(request)() as db:
        pref = db.get(Preference, 1)
        return {"poll_interval_minutes": pref.poll_interval_minutes, "default_template": pref.default_template,
                "last_poll_at": timestamp(pref.last_poll_at), "websub_available": bool(settings_for(request).public_base_url),
                "handle_lookup": bool(settings_for(request).youtube_api_key)}


@router.put("/settings")
async def save_settings(request: Request, body: PreferenceInput):
    with database(request).begin() as db:
        pref = db.get(Preference, 1)
        pref.poll_interval_minutes, pref.default_template = body.poll_interval_minutes, body.default_template
    return await get_settings(request)


@public.get("/mode")
async def mode(request: Request):
    return {"public_demo": settings_for(request).public_demo_mode}


async def demo_enabled(request: Request):
    if not settings_for(request).public_demo_mode:
        raise HTTPException(404, "Public demo mode is disabled.")
    demo.check_origin(request)


async def demo_scope(request: Request):
    key = demo.session_id(request.cookies.get(demo.COOKIE))
    with database(request).begin() as db:
        workspace = demo.workspace_for(db, key)
        if request.method != "GET":
            workspace.expires_at = now() + demo.ttl(settings_for(request))
    request.state.demo_session = key


demo_router = APIRouter(prefix="/demo", dependencies=[Depends(demo_enabled)])


def demo_bootstrap(db, settings, workflow, workspace):
    pref = db.get(Preference, 1)
    return {
        "workflow": show_workflow(db, workflow, settings, workspace),
        "settings": {"default_template": DEFAULT_TEMPLATE, "poll_interval_minutes": pref.poll_interval_minutes,
                     "last_poll_at": None, "websub_available": bool(settings.public_base_url),
                     "handle_lookup": bool(settings.youtube_api_key), "public_demo": True,
                     "live_delivery_enabled": settings.demo_live_delivery_enabled,
                     "session_ttl_minutes": settings.demo_session_ttl_minutes},
    }


@demo_router.post("/workspace")
async def open_demo(request: Request, response: Response):
    settings = settings_for(request)
    with database(request).begin() as db:
        token, workspace, workflow = demo.open_workspace(db, settings, request.cookies.get(demo.COOKIE))
        response.set_cookie(demo.COOKIE, token, secure=True, httponly=True, samesite="strict")
        return demo_bootstrap(db, settings, workflow, workspace)


@demo_router.post("/workspace/reset", dependencies=[Depends(demo_scope)])
async def reset_demo(request: Request):
    settings = settings_for(request)
    with database(request).begin() as db:
        workspace = demo_workspace(db, request)
        workflow = demo.reset_workspace(db, settings, workspace)
        return demo_bootstrap(db, settings, workflow, workspace)


@demo_router.post("/workflows/{workflow_id}/destinations/{platform}/test", status_code=202,
                  dependencies=[Depends(demo_scope)])
async def test_demo_connection(workflow_id: int, platform: Platform, request: Request):
    return queue_workflow_test(workflow_id, request, platform)


# Only these operations have a cookie-scoped public equivalent.
for path, handler, method, code in (
    ("/channels/resolve", resolve, "POST", 200),
    ("/workflows/{workflow_id}", read_workflow, "GET", 200),
    ("/workflows/{workflow_id}", save, "PUT", 200),
    ("/workflows/{workflow_id}/activate", activate, "POST", 200),
    ("/workflows/{workflow_id}/deactivate", deactivate, "POST", 200),
    ("/workflows/{workflow_id}/test", test_workflow, "POST", 202),
    ("/executions", list_executions, "GET", 200),
    ("/executions/{execution_id}", read_execution, "GET", 200),
):
    demo_router.add_api_route(path, handler, methods=[method], status_code=code, dependencies=[Depends(demo_scope)])
public.include_router(demo_router)


def lookup_callback(db, callback_id):
    return db.scalar(select(Subscription).where(Subscription.callback_id == callback_id))


@callbacks.get("/{callback_id}")
async def verify_subscription(callback_id: str, request: Request):
    query = request.query_params
    challenge = query.get("hub.challenge", "")
    try:
        lease = int(query["hub.lease_seconds"]) if "hub.lease_seconds" in query else None
    except ValueError:
        raise HTTPException(404, "Subscription verification declined.")
    with database(request).begin() as db:
        row = lookup_callback(db, callback_id)
        if not row or not challenge or len(challenge) > 1024 or not websub.verify(
            row, query.get("hub.mode", ""), query.get("hub.topic", ""), lease,
        ):
            raise HTTPException(404, "Subscription verification declined.")
    return Response(content=challenge, media_type="text/plain", headers={"X-Content-Type-Options": "nosniff"})


@callbacks.post("/{callback_id}", status_code=204)
async def receive(callback_id: str, request: Request):
    session = database(request)
    settings = settings_for(request)
    with session() as db:
        row = lookup_callback(db, callback_id)
        current = now()
        if not row or row.status in {"polling", "unsubscribed", "unsubscribing"}:
            raise HTTPException(404, "Unknown subscription.")
        if not row.expires_at or row.expires_at < current:
            raise HTTPException(404, "Subscription is awaiting verification.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_XML_BYTES:
            raise HTTPException(413, "Feed exceeds 512 KiB.")
        data.extend(chunk)
    signature = request.headers.get("X-Hub-Signature")
    if not websub.accepts_signature(row, signature, bytes(data), settings.require_websub_signature):
        raise HTTPException(403, "Invalid hub signature.")
    try:
        feed = parse_feed(bytes(data), row.channel_id)
    except YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc
    verified_demo_ids = None
    if not signature and settings.public_demo_mode and feed.uploads:
        with session() as db:
            interested = db.scalar(select(DemoWorkspace.id).join(Workflow).where(
                Workflow.channel_id == row.channel_id, Workflow.active.is_(True),
                DemoWorkspace.expires_at > now(), DemoWorkspace.monitoring_until > now(),
            ).limit(1))
        if interested:
            # An unsigned callback must match YouTube's own feed before it can trigger a demo run.
            try:
                rss = await get_feed(request.app.state.client, row.channel_id)
                confirmed = {upload.video_id: upload for upload in rss.uploads}
                verified_demo_ids = set(confirmed)
                feed.uploads[:] = [confirmed.get(upload.video_id, upload) for upload in feed.uploads]
            except YouTubeError:
                verified_demo_ids = set()
        else:
            verified_demo_ids = set()
    with session.begin() as db:
        events.ingest(db, feed.uploads, "websub", settings, verified_demo_ids)
    return Response(status_code=204)
