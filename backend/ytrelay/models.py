from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    """Use naive UTC consistently because SQLite drops timezone information."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Workflow(Base):
    __tablename__ = "workflows"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    channel_id: Mapped[str | None] = mapped_column(String(24), index=True)
    channel_name: Mapped[str | None] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime)
    baseline: Mapped[list] = mapped_column(JSON, default=list)
    template: Mapped[str] = mapped_column(Text)
    layout: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Subscription(Base):
    __tablename__ = "subscriptions"
    channel_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    topic: Mapped[str] = mapped_column(Text)
    callback_id: Mapped[str] = mapped_column(String(80), unique=True)
    secret: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="polling")
    pending_mode: Mapped[str | None] = mapped_column(String(16))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_renewal_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_request_at: Mapped[datetime | None] = mapped_column(DateTime)
    error: Mapped[str | None] = mapped_column(Text)


class Destination(Base):
    __tablename__ = "destinations"
    __table_args__ = (UniqueConstraint("workflow_id", "platform"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    platform: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    secret: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    tested_at: Mapped[datetime | None] = mapped_column(DateTime)


class VideoEvent(Base):
    __tablename__ = "video_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[str] = mapped_column(String(64), unique=True)
    channel_id: Mapped[str] = mapped_column(String(24))
    channel_name: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    thumbnail_url: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(12))


class Execution(Base):
    __tablename__ = "executions"
    __table_args__ = (UniqueConstraint("workflow_id", "video_event_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int | None] = mapped_column(ForeignKey("workflows.id", ondelete="SET NULL"), index=True)
    workflow_name: Mapped[str] = mapped_column(String(100))
    video_event_id: Mapped[int] = mapped_column(ForeignKey("video_events.id"))
    status: Mapped[str] = mapped_column(String(24), default="queued")
    current_step: Mapped[str] = mapped_column(String(24), default="trigger")
    steps: Mapped[dict] = mapped_column(JSON, default=dict)
    template: Mapped[str] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class Delivery(Base):
    __tablename__ = "deliveries"
    __table_args__ = (UniqueConstraint("execution_id", "platform"), Index("ix_delivery_queue", "status", "next_attempt_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    execution_id: Mapped[int] = mapped_column(ForeignKey("executions.id", ondelete="CASCADE"))
    destination_id: Mapped[int | None] = mapped_column(ForeignKey("destinations.id", ondelete="SET NULL"))
    destination_revision: Mapped[int] = mapped_column(Integer)
    platform: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24), default="queued")
    attempts: Mapped[list] = mapped_column(JSON, default=list)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Preference(Base):
    __tablename__ = "preferences"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    poll_interval_minutes: Mapped[int] = mapped_column(Integer)
    default_template: Mapped[str] = mapped_column(Text)
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime)


class DemoWorkspace(Base):
    __tablename__ = "demo_workspaces"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    monitoring_until: Mapped[datetime | None] = mapped_column(DateTime)


class DemoLiveRun(Base):
    __tablename__ = "demo_live_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    synthetic: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class DemoTopic(Base):
    __tablename__ = "demo_topics"
    channel_id: Mapped[str] = mapped_column(ForeignKey("subscriptions.channel_id", ondelete="CASCADE"), primary_key=True)
