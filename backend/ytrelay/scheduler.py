import asyncio
import logging
from datetime import timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from .events import STEPS, advance_execution, ingest, process_delivery
from .models import Delivery, Execution, Preference, Workflow, now
from .websub import reconcile
from .youtube import YouTubeError, get_feed

logger = logging.getLogger("ytrelay.scheduler")


async def drain(session, client, settings):
    with session.begin() as db:
        pending = db.scalars(select(Execution).where(
            Execution.current_step.in_(STEPS), Execution.status.in_(("queued", "running")),
        ).order_by(Execution.id).limit(50)).all()
        for execution in pending:
            advance_execution(db, execution)
        ready = list(db.scalars(select(Delivery.id).join(Execution).where(
            Execution.message.is_not(None), Delivery.status.in_(("queued", "retrying")),
            Delivery.next_attempt_at <= now(),
        ).order_by(Delivery.next_attempt_at, Delivery.id).limit(15)))
    await asyncio.gather(*(process_delivery(session, client, settings, delivery_id) for delivery_id in ready))


async def poll(session, client, settings=None):
    with session.begin() as db:
        pref = db.get(Preference, 1)
        if pref.last_poll_at and now() < pref.last_poll_at + timedelta(minutes=pref.poll_interval_minutes):
            return
        channels = list(db.scalars(select(Workflow.channel_id).where(Workflow.active.is_(True)).distinct()))
        if not channels:
            return
        pref.last_poll_at = now()
    for channel_id in channels:
        try:
            feed = await get_feed(client, channel_id)
        except YouTubeError as exc:
            logger.warning("poll channel=%s error=%s", channel_id, exc)
            continue
        with session.begin() as db:
            ingest(db, feed.uploads, "rss", settings)


def start_scheduler(session, client, settings):
    scheduler = AsyncIOScheduler(timezone="UTC", job_defaults={"max_instances": 1, "coalesce": True})
    running = set()

    async def run(job):
        task = asyncio.current_task()
        running.add(task)
        try:
            await job(session, client, settings)
        finally:
            running.discard(task)

    scheduler.add_job(run, "interval", id="delivery", seconds=0.75, args=(drain,))
    scheduler.add_job(run, "interval", id="rss", seconds=15, args=(poll,))
    scheduler.add_job(run, "interval", id="websub", seconds=4, args=(reconcile,))
    scheduler.start()
    return scheduler, running


async def stop_scheduler(scheduler, running):
    scheduler.pause()
    await asyncio.sleep(0)
    if running:
        await asyncio.wait(running, timeout=10)
    scheduler.shutdown(wait=False)
    await asyncio.sleep(0)
    if running:
        await asyncio.gather(*running, return_exceptions=True)
