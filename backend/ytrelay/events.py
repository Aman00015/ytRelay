import logging
from dataclasses import asdict
from datetime import timedelta
from uuid import uuid4

from cryptography.fernet import InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import demo
from .config import Settings
from .models import Delivery, DemoWorkspace, Destination, Execution, VideoEvent, Workflow, now
from .notifications import Result, credentials, render, send
from .youtube import Upload

logger = logging.getLogger("ytrelay.delivery")
PENDING = {"queued", "retrying", "sending"}
MAX_RETRIES = 3
STEPS = ("trigger", "websub", "filter", "formatter")


def stamp() -> str:
    return now().isoformat() + "Z"


def create_execution(db: Session, workflow: Workflow, event: VideoEvent, settings: Settings | None = None,
                     workspace: DemoWorkspace | None = None, *, platform: str | None = None) -> Execution:
    query = select(Destination).where(
        Destination.workflow_id == workflow.id, Destination.enabled.is_(True),
    )
    if platform:
        query = query.where(Destination.platform == platform)
    destinations = list(db.scalars(query))
    steps = {}
    if workspace and settings:
        destinations = [dest for dest in destinations if dest.secret or dest.platform in settings.demo_destinations]
        reason = (demo.reserve_delivery(db, settings, workspace, event) if destinations else
                  "No configured destination is enabled for this run. No external notification was sent.")
        steps[demo.DELIVERY_STEP] = {"mode": "dry_run" if reason else "live", "reason": reason}
        if reason:
            destinations = []
    else:
        destinations = [dest for dest in destinations if dest.secret]
    execution = Execution(workflow_id=workflow.id, workflow_name=workflow.name, video_event_id=event.id,
                          template=workflow.template, steps=steps)
    db.add(execution)
    db.flush()
    for dest in destinations:
        db.add(Delivery(execution_id=execution.id, destination_id=dest.id, platform=dest.platform,
                        destination_revision=dest.revision))
    return execution


def ingest(db: Session, uploads: list[Upload], source: str, settings: Settings | None = None,
           verified_demo_ids: set[str] | None = None) -> int:
    created = 0
    for upload in uploads:
        workflows = []
        for workflow, workspace in db.execute(select(Workflow, DemoWorkspace).outerjoin(DemoWorkspace).where(
            Workflow.channel_id == upload.channel_id, Workflow.active.is_(True),
        )):
            if workspace and (not settings or not settings.public_demo_mode or not demo.monitoring(workspace)
                              or (verified_demo_ids is not None and upload.video_id not in verified_demo_ids)):
                continue
            workflows.append((workflow, workspace))
        if not workflows:
            continue
        event = db.scalar(select(VideoEvent).where(VideoEvent.video_id == upload.video_id))
        if event is None:
            event = VideoEvent(**asdict(upload), source=source)
            db.add(event)
            db.flush()
        elif event.channel_id != upload.channel_id:
            continue
        elif upload.updated_at > event.updated_at:
            event.title = upload.title
            event.channel_name = upload.channel_name
            event.updated_at = upload.updated_at
        for workflow, workspace in workflows:
            if (workflow.activated_at is None or event.published_at < workflow.activated_at
                    or event.video_id in workflow.baseline):
                continue
            if db.scalar(select(Execution.id).where(
                Execution.workflow_id == workflow.id, Execution.video_event_id == event.id,
            )) is not None:
                continue
            create_execution(db, workflow, event, settings, workspace)
            created += 1
    return created


def sample_event(workflow: Workflow | None = None) -> VideoEvent:
    demo_video = demo.SAMPLE_VIDEO
    return VideoEvent(video_id=f"test-{uuid4().hex}", channel_id=workflow.channel_id if workflow and workflow.channel_id else "",
                      channel_name=workflow.channel_name if workflow and workflow.channel_name else "Studio North",
                      title="The Making of a Moment", url=f"https://www.youtube.com/watch?v={demo_video}",
                      thumbnail_url=f"https://i.ytimg.com/vi/{demo_video}/hqdefault.jpg",
                      published_at=now(), updated_at=now(), source="test")


def queue_test(db: Session, workflow: Workflow, settings: Settings | None = None,
               workspace: DemoWorkspace | None = None, *, platform: str | None = None) -> Execution:
    event = sample_event(workflow)
    db.add(event)
    db.flush()
    return create_execution(db, workflow, event, settings, workspace, platform=platform)


def get_deliveries(db: Session, execution_id: int) -> list[Delivery]:
    return list(db.scalars(select(Delivery).where(Delivery.execution_id == execution_id).order_by(Delivery.id)))


def reflect(db: Session, execution: Execution):
    deliveries = get_deliveries(db, execution.id)
    statuses = {delivery.status for delivery in deliveries}
    if statuses & PENDING:
        execution.status = "running"
        execution.current_step = next(d.platform for d in deliveries if d.status in PENDING)
        execution.finished_at = None
        return
    if statuses <= {"skipped"}:
        dry_run = demo.DELIVERY_STEP in execution.steps or db.get(VideoEvent, execution.video_event_id).source == "test"
        execution.status = "dry_run" if dry_run else "cancelled"
    elif statuses == {"delivered"}:
        execution.status = "delivered"
    elif "delivered" in statuses:
        execution.status = "partial"
    elif "uncertain" in statuses:
        execution.status = "uncertain"
    elif statuses == {"cancelled"}:
        execution.status = "cancelled"
    else:
        execution.status = "failed"
    execution.current_step = "complete"
    execution.finished_at = now()


def stop_delivery(db: Session, delivery: Delivery, error: str, *, update_execution: bool = True):
    delivery.status = "cancelled"
    delivery.error = error
    if update_execution:
        execution = db.get(Execution, delivery.execution_id)
        if execution.message is not None:
            reflect(db, execution)


def cancel_workflow(db: Session, workflow: Workflow, *, include_tests: bool = False):
    for execution, event in db.execute(select(Execution, VideoEvent).join(VideoEvent).where(
        Execution.workflow_id == workflow.id, Execution.status.in_(("queued", "running")),
    )):
        if event.source == "test" and not include_tests:
            continue
        for delivery in get_deliveries(db, execution.id):
            if delivery.status in {"queued", "retrying"}:
                stop_delivery(db, delivery, "Workflow stopped before delivery.", update_execution=False)
        reflect(db, execution)


def advance_execution(db: Session, execution: Execution):
    event = db.get(VideoEvent, execution.video_event_id)
    step = execution.current_step
    state = "complete"
    if step == "websub" and event.source != "websub":
        state = "skipped"
    execution.steps = {**execution.steps, step: {"status": state, "at": stamp()}}
    execution.status = "running"
    if step == "formatter":
        execution.message = render(execution.template, event)
        reflect(db, execution)
    else:
        execution.current_step = STEPS[STEPS.index(step) + 1]


def record_result(db: Session, delivery: Delivery, result: Result):
    delivery.error = result.error
    delivery.status = result.status
    if result.status == "retrying":
        if delivery.retry_count < MAX_RETRIES:
            delay = max(5 * 2 ** delivery.retry_count, result.retry_after or 0)
            delivery.retry_count += 1
            delivery.next_attempt_at = now() + timedelta(seconds=delay)
        else:
            delivery.status = "failed"
            delivery.error = f"{result.error} Automatic retries exhausted."
    delivery.attempts = [*delivery.attempts, {
        "at": stamp(), "status": delivery.status, "error": delivery.error, "http_status": result.http_status,
    }]
    reflect(db, db.get(Execution, delivery.execution_id))
    logger.info("delivery execution=%d platform=%s status=%s", delivery.execution_id, delivery.platform, delivery.status)


def recover(db: Session):
    for delivery in db.scalars(select(Delivery).where(Delivery.status == "sending")).all():
        record_result(db, delivery, Result("uncertain", "The service restarted during delivery. Check the channel before retrying."))


async def process_delivery(session, client, settings: Settings, delivery_id: int):
    with session.begin() as db:
        delivery = db.get(Delivery, delivery_id)
        if delivery is None or delivery.status not in {"queued", "retrying"}:
            return
        execution = db.get(Execution, delivery.execution_id)
        event = db.get(VideoEvent, execution.video_event_id)
        workflow = db.get(Workflow, execution.workflow_id) if execution.workflow_id else None
        dest = db.get(Destination, delivery.destination_id) if delivery.destination_id else None
        delivery_policy = execution.steps.get(demo.DELIVERY_STEP)
        if (workflow is None or (event.source != "test" and not workflow.active) or not dest or not dest.enabled
                or dest.revision != delivery.destination_revision):
            stop_delivery(db, delivery, "The saved destination or workflow changed before delivery.")
            return
        message = execution.message
        config = None
        if delivery_policy:
            workspace = db.scalar(select(DemoWorkspace).where(DemoWorkspace.workflow_id == workflow.id))
            if not workspace or workspace.expires_at <= now() or (event.source != "test" and not demo.monitoring(workspace)):
                stop_delivery(db, delivery, "Demo monitoring or the workspace expired before delivery.")
                return
            config = settings.demo_destinations.get(delivery.platform)
            reason = None
            if not settings.public_demo_mode or not settings.demo_live_delivery_enabled:
                reason = demo.LIVE_OFF
            elif not dest.secret and not config:
                reason = "The demo destination is no longer configured."
            if reason:
                delivery.status, delivery.error = "skipped", reason
                if all(item.status == "skipped" for item in get_deliveries(db, execution.id)):
                    execution.steps = {**execution.steps, demo.DELIVERY_STEP: {"mode": "dry_run", "reason": reason}}
                reflect(db, execution)
                return
            event, message = demo.announcement(event)
        elif not dest.secret:
            stop_delivery(db, delivery, "The saved destination or workflow changed before delivery.")
            return
        if dest.secret:
            try:
                config = credentials(settings, dest)
            except (InvalidToken, ValueError):
                record_result(db, delivery, Result("failed", "Stored credentials could not be decrypted. Reconnect the destination."))
                return
        delivery.status = "sending"
        execution.current_step = delivery.platform
        execution.status = "running"
    result = await send(client, delivery.platform, config, event, message)
    if delivery_policy and result.status == "retrying":
        result = Result("failed", result.error, http_status=result.http_status)
    with session.begin() as db:
        delivery_row = db.get(Delivery, delivery_id)
        if delivery_row is not None and delivery_row.execution_id == execution.id and delivery_row.status == "sending":
            record_result(db, delivery_row, result)
            if delivery_policy and event.source == "test" and result.status == "delivered":
                destination = db.get(Destination, dest.id)
                if destination and destination.revision == delivery_row.destination_revision:
                    destination.tested_at = now()
