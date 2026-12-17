import logging
from dataclasses import asdict
from datetime import timedelta
from uuid import uuid4

from cryptography.fernet import InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .models import Delivery, Destination, Execution, VideoEvent, Workflow, now
from .notifications import Result, credentials, render, send
from .youtube import Upload

logger = logging.getLogger("ytrelay.delivery")
PENDING = {"queued", "retrying", "sending"}
MAX_RETRIES = 3
STEPS = ("trigger", "websub", "filter", "formatter")


def stamp() -> str:
    return now().isoformat() + "Z"


def create_execution(db: Session, workflow: Workflow, event: VideoEvent) -> Execution:
    execution = Execution(workflow_id=workflow.id, workflow_name=workflow.name, video_event_id=event.id,
                          template=workflow.template, steps={})
    db.add(execution)
    db.flush()
    destinations = db.scalars(select(Destination).where(
        Destination.workflow_id == workflow.id, Destination.enabled.is_(True), Destination.secret.is_not(None),
    ))
    for dest in destinations:
        db.add(Delivery(execution_id=execution.id, destination_id=dest.id, platform=dest.platform,
                        destination_revision=dest.revision))
    return execution


def ingest(db: Session, uploads: list[Upload], source: str) -> int:
    created = 0
    for upload in uploads:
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
        workflows = db.scalars(select(Workflow).where(
            Workflow.channel_id == upload.channel_id, Workflow.active.is_(True),
        ))
        for workflow in workflows:
            if (workflow.activated_at is None or event.published_at < workflow.activated_at
                    or event.video_id in workflow.baseline):
                continue
            if db.scalar(select(Execution.id).where(
                Execution.workflow_id == workflow.id, Execution.video_event_id == event.id,
            )) is not None:
                continue
            create_execution(db, workflow, event)
            created += 1
    return created


def sample_event(workflow: Workflow | None = None) -> VideoEvent:
    demo_video = "aqz-KE-bpKQ"
    return VideoEvent(video_id=f"test-{uuid4().hex}", channel_id=workflow.channel_id if workflow and workflow.channel_id else "",
                      channel_name=workflow.channel_name if workflow and workflow.channel_name else "Studio North",
                      title="The Making of a Moment", url=f"https://www.youtube.com/watch?v={demo_video}",
                      thumbnail_url=f"https://i.ytimg.com/vi/{demo_video}/hqdefault.jpg",
                      published_at=now(), updated_at=now(), source="test")


def queue_test(db: Session, workflow: Workflow) -> Execution:
    event = sample_event(workflow)
    db.add(event)
    db.flush()
    return create_execution(db, workflow, event)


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
    if not statuses:
        execution.status = "dry_run" if db.get(VideoEvent, execution.video_event_id).source == "test" else "cancelled"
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
        if (workflow is None or (event.source != "test" and not workflow.active) or not dest or not dest.enabled
                or not dest.secret or dest.revision != delivery.destination_revision):
            stop_delivery(db, delivery, "The saved destination or workflow changed before delivery.")
            return
        try:
            config = credentials(settings, dest)
        except (InvalidToken, ValueError):
            record_result(db, delivery, Result("failed", "Stored credentials could not be decrypted. Reconnect the destination."))
            return
        delivery.status = "sending"
        execution.current_step = delivery.platform
        execution.status = "running"
    result = await send(client, delivery.platform, config, event, execution.message)
    with session.begin() as db:
        record_result(db, db.get(Delivery, delivery_id), result)
