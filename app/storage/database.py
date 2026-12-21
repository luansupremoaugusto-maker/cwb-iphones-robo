from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Index,
    String,
    Text,
    and_,
    case,
    create_engine,
    delete,
    func,
    inspect as sqlalchemy_inspect,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session, relationship
from sqlalchemy.pool import StaticPool

from app.config import normalize_phone, phone_variants

JOB_LEASE_SECONDS = 5 * 60
LLM_USAGE_RETENTION_DAYS = 400
LLM_USAGE_STAGES = frozenset(
    {"service_plan", "trade_profile", "sales_advice", "turn_interpreter", "offer_plan_low", "offer_plan_medium", "customer_agent", "audio_transcription", "image_analysis"}
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_datetime(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def conversation_protocol(conversation_id: int) -> str:
    """Return the short, non-sensitive support reference for a conversation."""
    return f"CWB-{int(conversation_id):08d}"


class Base(DeclarativeBase):
    pass


class ConversationRecord(Base):
    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True)
    phone = Column(String(32), unique=True, nullable=False, index=True)
    # Nullable keeps the ORM compatible with databases created before support
    # references existed; Repository.initialize backfills old rows.
    protocol = Column(String(32), nullable=True)
    chat_name = Column(String(255), nullable=True)
    status = Column(String(32), nullable=False, default="bot_active", index=True)
    paused_reason = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    messages = relationship("MessageRecord", back_populates="conversation", cascade="all, delete-orphan")


class ConversationPhoneAliasRecord(Base):
    __tablename__ = "conversation_phone_aliases"

    alias_type = Column(String(16), primary_key=True)
    alias_value = Column(String(255), primary_key=True)
    canonical_phone = Column(String(32), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


class RecoverySkipRecord(Base):
    __tablename__ = "recovery_skips"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False, unique=True, index=True)
    skipped_last_message_id = Column(Integer, nullable=False)
    operator = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class RecoverySendClaimRecord(Base):
    __tablename__ = "recovery_send_claims"

    conversation_id = Column(Integer, ForeignKey("conversations.id"), primary_key=True)
    expected_last_message_id = Column(Integer, nullable=False)
    token = Column(String(64), unique=True, nullable=False, index=True)
    status = Column(String(20), nullable=False, default="sending", index=True)
    invalidated = Column(Boolean, nullable=False, default=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class MessageRecord(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False, index=True)
    direction = Column(String(16), nullable=False)
    kind = Column(String(32), nullable=False)
    text = Column(Text, nullable=False, default="")
    provider_message_id = Column(String(255), nullable=True, index=True)
    raw = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)

    conversation = relationship("ConversationRecord", back_populates="messages")


class InboundEventRecord(Base):
    __tablename__ = "inbound_events"
    __table_args__ = (Index("ix_inbound_events_phone_received_at", "phone", "received_at"),)

    id = Column(Integer, primary_key=True)
    external_id = Column(String(255), unique=True, nullable=False, index=True)
    phone = Column(String(32), nullable=True)
    payload = Column(JSON, nullable=False)
    received_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    jobs = relationship("JobRecord", back_populates="event", cascade="all, delete-orphan")
    batch_links = relationship("BatchEventRecord", back_populates="event", cascade="all, delete-orphan")


class JobRecord(Base):
    """Legacy one-event job table kept for compatibility with existing data."""

    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("inbound_events.id"), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="pending", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    event = relationship("InboundEventRecord", back_populates="jobs")


class MessageBatchRecord(Base):
    __tablename__ = "message_batches"

    id = Column(Integer, primary_key=True)
    phone = Column(String(32), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="pending", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    event_links = relationship("BatchEventRecord", back_populates="batch", cascade="all, delete-orphan")


class BatchEventRecord(Base):
    __tablename__ = "message_batch_events"

    id = Column(Integer, primary_key=True)
    batch_id = Column(Integer, ForeignKey("message_batches.id"), nullable=False, index=True)
    event_id = Column(Integer, ForeignKey("inbound_events.id"), nullable=False, unique=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    batch = relationship("MessageBatchRecord", back_populates="event_links")
    event = relationship("InboundEventRecord", back_populates="batch_links")


class AuditEventRecord(Base):
    __tablename__ = "audit_events"

    id = Column(Integer, primary_key=True)
    event_type = Column(String(64), nullable=False, index=True)
    subject = Column(String(255), nullable=True)
    detail = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class LLMUsageRecord(Base):
    """Privacy-minimal usage metrics for one model/API invocation."""

    __tablename__ = "llm_usage_events"
    __table_args__ = (
        Index("ix_llm_usage_events_day_stage_model", "usage_day", "stage", "model"),
    )

    id = Column(Integer, primary_key=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)
    usage_day = Column(String(10), nullable=False, index=True)
    stage = Column(String(40), nullable=False, index=True)
    model = Column(String(128), nullable=False)
    status = Column(String(16), nullable=False, default="success", index=True)
    calls = Column(Integer, nullable=False, default=1)
    requests = Column(Integer, nullable=True)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    total_tokens = Column(Integer, nullable=True)
    cached_input_tokens = Column(Integer, nullable=True)
    reasoning_tokens = Column(Integer, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    error_type = Column(String(128), nullable=True)


class SystemSettingRecord(Base):
    __tablename__ = "system_settings"

    key = Column(String(64), primary_key=True)
    value = Column(JSON, nullable=False, default=dict)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


class AdminSessionRecord(Base):
    __tablename__ = "admin_sessions"

    id = Column(Integer, primary_key=True)
    session_id = Column(String(128), unique=True, nullable=False, index=True)
    operator = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    last_seen_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True, index=True)


def build_engine(database_url: str) -> Engine:
    kwargs: dict[str, Any] = {"future": True, "pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in database_url:
            kwargs["poolclass"] = StaticPool
    return create_engine(database_url, **kwargs)


class Repository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def initialize(self) -> None:
        with self.engine.begin() as connection:
            if self.engine.dialect.name == "postgresql":
                connection.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                    {"lock_key": "robo-schema-initialize"},
                )
            Base.metadata.create_all(connection)
            inspector = sqlalchemy_inspect(connection)
            conversation_columns = {
                column["name"] for column in inspector.get_columns("conversations")
            }
            if "protocol" not in conversation_columns:
                connection.execute(text("ALTER TABLE conversations ADD COLUMN protocol VARCHAR(32)"))
            event_columns = {
                column["name"] for column in inspector.get_columns("inbound_events")
            }
            if "phone" not in event_columns:
                connection.execute(text("ALTER TABLE inbound_events ADD COLUMN phone VARCHAR(32)"))
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_inbound_events_phone_received_at "
                    "ON inbound_events (phone, received_at)"
                )
            )
            # create_all does not add indexes to an already existing table.
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_conversations_protocol "
                    "ON conversations (protocol)"
                )
            )

        with Session(self.engine) as session:
            records = session.scalars(select(ConversationRecord).order_by(ConversationRecord.id)).all()
            for record in records:
                if not record.protocol:
                    record.protocol = conversation_protocol(record.id)
            unindexed_events = session.scalars(
                select(InboundEventRecord).where(InboundEventRecord.phone.is_(None))
            ).all()
            for event in unindexed_events:
                payload = dict(event.payload or {})
                phone = normalize_phone(
                    str(payload.get("phone") or payload.get("participantPhone") or "")
                )
                if phone:
                    event.phone = phone
            session.commit()

    def healthcheck(self) -> bool:
        try:
            with Session(self.engine) as session:
                session.execute(select(1)).scalar_one()
            return True
        except Exception:
            return False

    @staticmethod
    def session_expiry(seconds: int) -> datetime:
        return utc_now() + timedelta(seconds=max(1, int(seconds)))

    def get_setting(self, key: str, default: Any = None) -> Any:
        with Session(self.engine) as session:
            record = session.get(SystemSettingRecord, str(key))
            if record is None:
                return default
            return record.value

    def set_setting(self, key: str, value: Any) -> Any:
        normalized_key = str(key).strip()
        if not normalized_key:
            raise ValueError("Chave de configuração inválida")
        with Session(self.engine, expire_on_commit=False) as session:
            record = session.get(SystemSettingRecord, normalized_key)
            if record is None:
                record = SystemSettingRecord(key=normalized_key, value=value)
                session.add(record)
            else:
                record.value = value
                record.updated_at = utc_now()
            session.commit()
            return record.value

    def get_llm_daily_token_budget(self) -> int | None:
        value = self.get_setting("llm_daily_token_budget")
        try:
            budget = int(value)
        except (TypeError, ValueError):
            return None
        return budget if budget > 0 else None

    def set_llm_daily_token_budget(self, value: int | None) -> int | None:
        if value is None or int(value) == 0:
            normalized = None
        else:
            normalized = int(value)
            if normalized < 0 or normalized > 2**63 - 1:
                raise ValueError("Limite diário de tokens inválido")
        self.set_setting("llm_daily_token_budget", normalized)
        return normalized

    def record_llm_usage(
        self,
        *,
        stage: str,
        model: str,
        status: str = "success",
        requests: int | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
        cached_input_tokens: int | None = None,
        reasoning_tokens: int | None = None,
        duration_ms: int | None = None,
        error_type: str | None = None,
    ) -> None:
        normalized_stage = str(stage).strip()
        normalized_status = str(status).strip().lower()
        if normalized_stage not in LLM_USAGE_STAGES:
            raise ValueError("Etapa de uso do modelo inválida")
        if normalized_status not in {"success", "error"}:
            raise ValueError("Estado de uso do modelo inválido")

        def safe_count(value: int | None) -> int | None:
            if value is None:
                return None
            count = int(value)
            if count < 0 or count > 2**63 - 1:
                raise ValueError("Métrica de uso do modelo inválida")
            return count

        now = utc_now()
        with Session(self.engine) as session:
            session.add(
                LLMUsageRecord(
                    created_at=now,
                    usage_day=now.date().isoformat(),
                    stage=normalized_stage,
                    model=str(model or "desconhecido").strip()[:128] or "desconhecido",
                    status=normalized_status,
                    calls=1,
                    requests=safe_count(requests),
                    input_tokens=safe_count(input_tokens),
                    output_tokens=safe_count(output_tokens),
                    total_tokens=safe_count(total_tokens),
                    cached_input_tokens=safe_count(cached_input_tokens),
                    reasoning_tokens=safe_count(reasoning_tokens),
                    duration_ms=safe_count(duration_ms),
                    error_type=(str(error_type).strip()[:128] or None) if error_type else None,
                )
            )
            session.commit()

    def llm_usage_summary(self, days: int = 30) -> dict[str, Any]:
        today = utc_now().date()
        safe_days = max(1, min(int(days), 366))
        period_start = today - timedelta(days=safe_days - 1)
        month_start = today.replace(day=1)
        month_index = today.year * 12 + today.month - 1 - 11
        monthly_start_year, monthly_start_zero_month = divmod(month_index, 12)
        monthly_start = f"{monthly_start_year:04d}-{monthly_start_zero_month + 1:02d}-01"
        query_start = min(period_start.isoformat(), monthly_start)
        today_text = today.isoformat()
        month_text = month_start.isoformat()
        monthly_keys: list[str] = []
        for offset in range(11, -1, -1):
            index = today.year * 12 + today.month - 1 - offset
            year, zero_month = divmod(index, 12)
            monthly_keys.append(f"{year:04d}-{zero_month + 1:02d}")

        with Session(self.engine) as session:
            rows = session.execute(
                select(
                    LLMUsageRecord.usage_day,
                    LLMUsageRecord.stage,
                    LLMUsageRecord.model,
                    func.sum(LLMUsageRecord.calls).label("calls"),
                    func.sum(LLMUsageRecord.requests).label("requests"),
                    func.sum(case((LLMUsageRecord.requests.is_not(None), LLMUsageRecord.calls), else_=0)).label("request_calls"),
                    func.sum(LLMUsageRecord.input_tokens).label("input_tokens"),
                    func.sum(LLMUsageRecord.output_tokens).label("output_tokens"),
                    func.sum(LLMUsageRecord.total_tokens).label("total_tokens"),
                    func.sum(LLMUsageRecord.cached_input_tokens).label("cached_input_tokens"),
                    func.sum(LLMUsageRecord.reasoning_tokens).label("reasoning_tokens"),
                    func.sum(case((LLMUsageRecord.total_tokens.is_(None), LLMUsageRecord.calls), else_=0)).label("unknown_token_calls"),
                    func.sum(case((LLMUsageRecord.status == "error", LLMUsageRecord.calls), else_=0)).label("errors"),
                    func.sum(LLMUsageRecord.duration_ms).label("duration_ms_total"),
                )
                .where(LLMUsageRecord.usage_day >= query_start)
                .group_by(LLMUsageRecord.usage_day, LLMUsageRecord.stage, LLMUsageRecord.model)
                .order_by(LLMUsageRecord.usage_day, LLMUsageRecord.stage, LLMUsageRecord.model)
            ).all()

        def empty_totals() -> dict[str, int]:
            return {
                "calls": 0,
                "requests": 0,
                "request_calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "cached_input_tokens": 0,
                "reasoning_tokens": 0,
                "unknown_token_calls": 0,
                "errors": 0,
                "duration_ms_total": 0,
            }

        def add_row(target: dict[str, int], row: Any) -> None:
            for field in target:
                value = row.get(field, 0) if isinstance(row, dict) else getattr(row, field, 0)
                target[field] += int(value or 0)

        period = empty_totals()
        today_totals = empty_totals()
        month_totals = empty_totals()
        daily: dict[str, dict[str, int]] = {}
        stages: dict[tuple[str, str], dict[str, int]] = {}
        monthly = {month: empty_totals() for month in monthly_keys}
        monthly_stages: dict[tuple[str, str, str], dict[str, int]] = {}
        for row in rows:
            day = str(row.usage_day)
            month = day[:7]
            row_totals = {field: int(getattr(row, field) or 0) for field in empty_totals()}
            if day == today_text:
                add_row(today_totals, row_totals)
            if day >= month_text:
                add_row(month_totals, row_totals)
            if month in monthly:
                add_row(monthly[month], row_totals)
                add_row(
                    monthly_stages.setdefault(
                        (month, str(row.stage), str(row.model)), empty_totals()
                    ),
                    row_totals,
                )
            if day < period_start.isoformat():
                continue
            add_row(period, row_totals)
            add_row(daily.setdefault(day, empty_totals()), row_totals)
            add_row(stages.setdefault((str(row.stage), str(row.model)), empty_totals()), row_totals)

        stage_items = [
            {"stage": stage, "model": model, **totals}
            for (stage, model), totals in stages.items()
        ]
        for item in stage_items:
            # Standard GPT-6 Luna rates per million tokens. Excludes cache writes and tier adjustments.
            if item["model"] == "gpt-6-luna" and not item["unknown_token_calls"]:
                cached = min(item["input_tokens"], item["cached_input_tokens"])
                item["estimated_usd"] = (
                    (item["input_tokens"] - cached) * 0.10 + cached * 0.01 + item["output_tokens"] * 0.50
                ) / 1_000_000
        stage_items.sort(key=lambda item: (item["total_tokens"], item["calls"]), reverse=True)
        daily_items = [{"date": day, **totals} for day, totals in sorted(daily.items(), reverse=True)]
        monthly_items = [
            {"month": month, **monthly[month]} for month in reversed(monthly_keys)
        ]
        monthly_stage_items = [
            {"month": month, "stage": stage, "model": model, **totals}
            for (month, stage, model), totals in monthly_stages.items()
        ]
        monthly_stage_items.sort(
            key=lambda item: (item["month"], item["total_tokens"], item["calls"]),
            reverse=True,
        )

        budget = self.get_llm_daily_token_budget()
        used = today_totals["total_tokens"]
        percent = (used / budget * 100) if budget else None
        if budget is None:
            budget_status = "unconfigured"
        elif used >= budget:
            budget_status = "exceeded"
        elif used >= budget * 0.8:
            budget_status = "warning"
        else:
            budget_status = "ok"
        return {
            "generated_at": utc_now().isoformat(),
            "timezone": "UTC",
            "period_start": period_start.isoformat(),
            "period_end": today_text,
            "period_days": safe_days,
            "today": today_totals,
            "month_to_date": month_totals,
            "period": period,
            "daily": daily_items,
            "stages": stage_items,
            "monthly": monthly_items,
            "monthly_stages": monthly_stage_items,
            "budget": {
                "daily_token_limit": budget,
                "used_tokens": used,
                "percent": round(percent, 1) if percent is not None else None,
                "status": budget_status,
                "tracking_incomplete": today_totals["unknown_token_calls"] > 0,
            },
        }

    def get_bot_control_state(self) -> dict[str, Any]:
        value = self.get_setting(
            "bot_control",
            {"mode": "active", "reason": None, "operator": None, "updated_at": None},
        )
        if not isinstance(value, dict):
            value = {}
        mode = str(value.get("mode") or "active")
        if mode not in {"active", "paused", "maintenance"}:
            mode = "active"
        return {
            "mode": mode,
            "reason": value.get("reason"),
            "operator": value.get("operator"),
            "updated_at": value.get("updated_at"),
        }

    def set_bot_control_state(self, mode: str, reason: str | None, operator: str | None) -> dict[str, Any]:
        normalized_mode = str(mode or "").strip().lower()
        if normalized_mode not in {"active", "paused", "maintenance"}:
            raise ValueError("Estado global do robô inválido")
        state = {
            "mode": normalized_mode,
            "reason": str(reason or "").strip()[:255] or None,
            "operator": str(operator or "").strip()[:255] or None,
            "updated_at": utc_now().isoformat(),
        }
        self.set_setting("bot_control", state)
        return state

    def register_admin_session(self, session_id: str, operator: str, expires_at: datetime) -> None:
        normalized_id = str(session_id).strip()
        if not normalized_id:
            raise ValueError("Sessão administrativa inválida")
        with Session(self.engine) as session:
            record = session.scalar(
                select(AdminSessionRecord).where(AdminSessionRecord.session_id == normalized_id)
            )
            now = utc_now()
            if record is None:
                record = AdminSessionRecord(
                    session_id=normalized_id,
                    operator=str(operator),
                    created_at=now,
                    last_seen_at=now,
                    expires_at=expires_at,
                    revoked_at=None,
                )
                session.add(record)
            else:
                record.operator = str(operator)
                record.last_seen_at = now
                record.expires_at = expires_at
                record.revoked_at = None
            session.commit()

    def touch_admin_session(self, session_id: str) -> bool:
        with Session(self.engine) as session:
            record = session.scalar(
                select(AdminSessionRecord).where(AdminSessionRecord.session_id == str(session_id))
            )
            now = utc_now()
            if (
                record is None
                or record.revoked_at is not None
                or _utc_datetime(record.expires_at) <= now
            ):
                return False
            record.last_seen_at = now
            session.commit()
            return True

    def list_active_admin_sessions(self) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            now = utc_now()
            records = session.scalars(
                select(AdminSessionRecord)
                .where(
                    AdminSessionRecord.revoked_at.is_(None),
                    AdminSessionRecord.expires_at > now,
                )
                .order_by(AdminSessionRecord.last_seen_at.desc(), AdminSessionRecord.id.desc())
            ).all()
            return [
                {
                    "session_id": record.session_id,
                    "operator": record.operator,
                    "created_at": record.created_at,
                    "last_seen_at": record.last_seen_at,
                    "expires_at": record.expires_at,
                }
                for record in records
            ]

    def revoke_admin_sessions(self) -> int:
        with Session(self.engine) as session:
            now = utc_now()
            records = session.scalars(
                select(AdminSessionRecord).where(
                    AdminSessionRecord.revoked_at.is_(None),
                    AdminSessionRecord.expires_at > now,
                )
            ).all()
            for record in records:
                record.revoked_at = now
            session.commit()
            return len(records)

    @staticmethod
    def _find_conversation(session: Session, phone: str) -> ConversationRecord | None:
        variants = phone_variants(phone)
        if not variants:
            return None
        aliases = session.scalars(
            select(ConversationPhoneAliasRecord.canonical_phone)
            .where(
                ConversationPhoneAliasRecord.alias_type == "phone",
                ConversationPhoneAliasRecord.alias_value.in_(variants),
            )
            .order_by(ConversationPhoneAliasRecord.canonical_phone)
        ).all()
        for canonical_phone in aliases:
            if canonical_phone in variants:
                continue
            record = session.scalar(
                select(ConversationRecord).where(ConversationRecord.phone == canonical_phone)
            )
            if record is not None:
                return record
        record = session.scalar(
            select(ConversationRecord).where(ConversationRecord.phone == variants[0])
        )
        if record is not None or len(variants) == 1:
            return record
        return session.scalar(
            select(ConversationRecord).where(ConversationRecord.phone == variants[1])
        )

    @staticmethod
    def _set_phone_alias(
        session: Session,
        alias_type: str,
        alias_value: str,
        canonical_phone: str,
    ) -> None:
        normalized_type = str(alias_type or "").strip().lower()[:16]
        normalized_value = normalize_phone(alias_value) if normalized_type in {"phone", "lid"} else ""
        if not normalized_type or not normalized_value:
            return
        record = session.get(
            ConversationPhoneAliasRecord,
            (normalized_type, normalized_value),
        )
        if record is None:
            session.add(
                ConversationPhoneAliasRecord(
                    alias_type=normalized_type,
                    alias_value=normalized_value,
                    canonical_phone=normalize_phone(canonical_phone),
                )
            )
        else:
            record.canonical_phone = normalize_phone(canonical_phone)
            record.updated_at = utc_now()

    @staticmethod
    def _phone_values_for_conversation(session: Session, phone: str) -> tuple[str, ...]:
        variants = set(phone_variants(phone))
        aliases = session.scalars(
            select(ConversationPhoneAliasRecord.alias_value).where(
                ConversationPhoneAliasRecord.alias_type == "phone",
                ConversationPhoneAliasRecord.canonical_phone.in_(variants),
            )
        ).all()
        for alias in aliases:
            variants.update(phone_variants(alias))
        return tuple(sorted(variants))

    @staticmethod
    def _rekey_idle_conversation(session: Session, old_phone: str, new_phone: str) -> None:
        old_value = normalize_phone(old_phone)
        new_value = normalize_phone(new_phone)
        if not old_value or not new_value or old_value == new_value:
            return
        source = session.scalar(
            select(ConversationRecord).where(ConversationRecord.phone == old_value)
        )
        target = session.scalar(
            select(ConversationRecord).where(ConversationRecord.phone == new_value)
        )
        if source is None or target is not None:
            return
        active_batch = session.scalar(
            select(MessageBatchRecord.id)
            .where(
                MessageBatchRecord.phone == old_value,
                MessageBatchRecord.status.in_(("pending", "processing")),
            )
            .limit(1)
        )
        active_job = session.scalar(
            select(JobRecord.id)
            .join(InboundEventRecord, InboundEventRecord.id == JobRecord.event_id)
            .where(
                InboundEventRecord.phone == old_value,
                JobRecord.status.in_(("pending", "processing")),
            )
            .limit(1)
        )
        if active_batch is not None or active_job is not None:
            return
        source.phone = new_value
        source.updated_at = utc_now()
        session.execute(
            update(InboundEventRecord)
            .where(InboundEventRecord.phone == old_value)
            .values(phone=new_value)
        )
        session.execute(
            update(MessageBatchRecord)
            .where(MessageBatchRecord.phone == old_value)
            .values(phone=new_value)
        )
        session.execute(
            update(AuditEventRecord)
            .where(AuditEventRecord.subject == old_value)
            .values(subject=new_value)
        )

    def resolve_callback_phone(
        self,
        phone: str,
        identity_aliases: tuple[tuple[str, str], ...] | list[tuple[str, str]],
        *,
        from_me: bool,
    ) -> str:
        """Resolve Z-API phone/LID variants to one conversation phone.

        Z-API may identify the same direct chat by a phone number in one callback
        and by its WhatsApp LID in another. Prefer the phone number on customer
        messages, then connect prior LID-keyed history to it.
        """
        candidate = normalize_phone(phone)
        if not candidate:
            return ""

        aliases = list(dict.fromkeys(identity_aliases))
        aliases.extend(
            alias for alias in (("phone", item) for item in phone_variants(candidate)) if alias not in aliases
        )
        aliases = [
            (str(alias_type).strip().lower()[:16], normalize_phone(alias_value))
            for alias_type, alias_value in aliases
            if normalize_phone(alias_value)
        ]

        with Session(self.engine, expire_on_commit=False) as session:
            mapped: dict[tuple[str, str], str] = {}
            for alias_type, alias_value in aliases:
                record = session.get(
                    ConversationPhoneAliasRecord,
                    (alias_type, alias_value),
                )
                if record is not None:
                    mapped[(alias_type, alias_value)] = normalize_phone(record.canonical_phone)

            if from_me:
                phone_mapping = next(
                    (
                        mapped[("phone", variant)]
                        for variant in phone_variants(candidate)
                        if ("phone", variant) in mapped
                    ),
                    None,
                )
                canonical = phone_mapping or next(iter(mapped.values()), candidate)
            else:
                canonical = candidate
                old_canonicals = {
                    value
                    for (alias_type, alias_value), value in mapped.items()
                    if alias_type == "lid" and value != canonical
                }
                # Older callbacks can expose a peer's LID as `phone` without
                # an explicit @lid suffix. Match it only when the same digits
                # were declared as an LID in this callback.
                for alias_type, alias_value in aliases:
                    if alias_type != "lid":
                        continue
                    phone_mapping = session.get(
                        ConversationPhoneAliasRecord,
                        ("phone", alias_value),
                    )
                    if phone_mapping is not None:
                        old_phone = normalize_phone(phone_mapping.canonical_phone)
                        if old_phone != canonical:
                            old_canonicals.add(old_phone)
                    else:
                        # Link messages recorded before this alias table existed.
                        # In those rows, the LID was stored directly as the chat phone.
                        legacy_conversation = session.scalar(
                            select(ConversationRecord).where(
                                ConversationRecord.phone == alias_value
                            )
                        )
                        if legacy_conversation is not None:
                            old_canonicals.add(normalize_phone(legacy_conversation.phone))

                for old_phone in old_canonicals:
                    self._rekey_idle_conversation(session, old_phone, canonical)
                    session.execute(
                        update(ConversationPhoneAliasRecord)
                        .where(ConversationPhoneAliasRecord.canonical_phone == old_phone)
                        .values(canonical_phone=canonical, updated_at=utc_now())
                    )
                    for variant in phone_variants(old_phone):
                        self._set_phone_alias(session, "phone", variant, canonical)

            self._set_phone_alias(session, "phone", candidate, canonical)
            for variant in phone_variants(candidate):
                self._set_phone_alias(session, "phone", variant, canonical)
            for alias_type, alias_value in aliases:
                self._set_phone_alias(session, alias_type, alias_value, canonical)
            session.commit()
        return canonical

    @classmethod
    def _find_conversation_reference(cls, session: Session, reference: str) -> ConversationRecord | None:
        candidate = str(reference or "").strip()
        if candidate.upper().startswith("CWB-"):
            return session.scalar(
                select(ConversationRecord).where(
                    ConversationRecord.protocol == candidate.upper()
                )
            )
        return cls._find_conversation(session, candidate)

    @staticmethod
    def _ensure_protocol(session: Session, record: ConversationRecord) -> None:
        session.flush()
        if not record.protocol:
            record.protocol = conversation_protocol(record.id)

    def get_or_create_conversation(self, phone: str, chat_name: str | None = None) -> ConversationRecord:
        normalized_phone = normalize_phone(phone)
        with Session(self.engine, expire_on_commit=False) as session:
            record = self._find_conversation(session, normalized_phone)
            if record is None:
                record = ConversationRecord(
                    phone=normalized_phone,
                    chat_name=chat_name,
                    status="bot_active",
                )
                session.add(record)
                self._ensure_protocol(session, record)
            elif chat_name and not record.chat_name:
                record.chat_name = chat_name
                self._ensure_protocol(session, record)
            else:
                self._ensure_protocol(session, record)
            record.updated_at = utc_now()
            session.commit()
            return record

    def get_conversation(self, phone: str) -> ConversationRecord | None:
        with Session(self.engine, expire_on_commit=False) as session:
            return self._find_conversation(session, phone)

    def conversation_status_counts(self) -> dict[str, int]:
        with Session(self.engine) as session:
            rows = session.execute(
                select(ConversationRecord.status, func.count(ConversationRecord.id)).group_by(
                    ConversationRecord.status
                )
            ).all()
        counts = {str(status): int(total) for status, total in rows}
        for status in ("bot_active", "human_pending", "human_active", "closed"):
            counts.setdefault(status, 0)
        counts["total"] = sum(value for key, value in counts.items() if key != "total")
        return counts

    def list_conversations(
        self,
        statuses: tuple[str, ...] | None = None,
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with Session(self.engine) as session:
            latest_messages = (
                select(
                    MessageRecord.conversation_id.label("conversation_id"),
                    MessageRecord.id.label("id"),
                    MessageRecord.direction.label("direction"),
                    MessageRecord.text.label("text"),
                    MessageRecord.created_at.label("created_at"),
                    func.row_number()
                    .over(
                        partition_by=MessageRecord.conversation_id,
                        order_by=(MessageRecord.created_at.desc(), MessageRecord.id.desc()),
                    )
                    .label("row_number"),
                )
                .subquery()
            )
            statement = select(
                ConversationRecord,
                latest_messages.c.id,
                latest_messages.c.direction,
                latest_messages.c.text,
                latest_messages.c.created_at,
            ).outerjoin(
                latest_messages,
                (latest_messages.c.conversation_id == ConversationRecord.id)
                & (latest_messages.c.row_number == 1),
            )
            if statuses:
                statement = statement.where(ConversationRecord.status.in_(statuses))
            statement = statement.order_by(
                ConversationRecord.updated_at.desc(), ConversationRecord.id.desc()
            )
            rows = session.execute(statement.limit(safe_limit)).all()
            result: list[dict[str, Any]] = []
            for record, last_message_id, last_direction, last_text, last_created_at in rows:
                result.append(
                    {
                        "protocol": record.protocol,
                        "phone": record.phone,
                        "chat_name": record.chat_name,
                        "status": record.status,
                        "paused_reason": record.paused_reason,
                        "updated_at": record.updated_at,
                        "last_message_id": int(last_message_id) if last_message_id else None,
                        "last_message": (last_text or "")[:400],
                        "last_message_direction": last_direction,
                        "last_message_at": last_created_at,
                    }
                )
            return result

    @staticmethod
    def _recovery_filter() -> Any:
        skipped = select(RecoverySkipRecord.id).where(
            RecoverySkipRecord.conversation_id == ConversationRecord.id
        ).exists()
        has_customer_message = select(MessageRecord.id).where(
            MessageRecord.conversation_id == ConversationRecord.id,
            MessageRecord.direction == "inbound",
        ).exists()
        return and_(
            ~skipped,
            has_customer_message,
            ConversationRecord.status.in_(("human_pending", "bot_active")),
        )

    @staticmethod
    def _recovery_search_filter(search: str | None, latest_messages: Any) -> Any | None:
        term = str(search or "").strip()
        if not term:
            return None
        pattern = f"%{term}%"
        clauses = [
            ConversationRecord.chat_name.ilike(pattern),
            ConversationRecord.phone.ilike(pattern),
            latest_messages.c.text.ilike(pattern),
        ]
        normalized = normalize_phone(term)
        if normalized:
            clauses.append(ConversationRecord.phone.in_(phone_variants(normalized)))
        return or_(*clauses)

    def list_recovery_conversations(
        self,
        *,
        before: datetime,
        limit: int = 50,
        offset: int = 0,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        with Session(self.engine) as session:
            latest_messages = (
                select(
                    MessageRecord.conversation_id.label("conversation_id"),
                    MessageRecord.id.label("id"),
                    MessageRecord.direction.label("direction"),
                    MessageRecord.text.label("text"),
                    MessageRecord.created_at.label("created_at"),
                    func.row_number()
                    .over(
                        partition_by=MessageRecord.conversation_id,
                        order_by=(MessageRecord.created_at.desc(), MessageRecord.id.desc()),
                    )
                    .label("row_number"),
                )
                .subquery()
            )
            conditions = [
                ConversationRecord.updated_at < before,
                self._recovery_filter(),
            ]
            search_filter = self._recovery_search_filter(search, latest_messages)
            if search_filter is not None:
                conditions.append(search_filter)
            statement = (
                select(
                    ConversationRecord,
                    latest_messages.c.id,
                    latest_messages.c.direction,
                    latest_messages.c.text,
                    latest_messages.c.created_at,
                )
                .outerjoin(
                    latest_messages,
                    (latest_messages.c.conversation_id == ConversationRecord.id)
                    & (latest_messages.c.row_number == 1),
                )
                .where(*conditions)
                .order_by(ConversationRecord.updated_at.asc(), ConversationRecord.id.asc())
                .offset(safe_offset)
                .limit(safe_limit)
            )
            rows = session.execute(statement).all()
            return [
                {
                    "protocol": record.protocol,
                    "phone": record.phone,
                    "chat_name": record.chat_name,
                    "status": record.status,
                    "paused_reason": record.paused_reason,
                    "updated_at": record.updated_at,
                    "last_message_id": int(last_message_id) if last_message_id else None,
                    "last_message": (last_text or "")[:400],
                    "last_message_direction": last_direction,
                    "last_message_at": last_message_at,
                }
                for record, last_message_id, last_direction, last_text, last_message_at in rows
            ]

    def count_recovery_conversations(self, *, before: datetime, search: str | None = None) -> int:
        with Session(self.engine) as session:
            latest_messages = (
                select(
                    MessageRecord.conversation_id.label("conversation_id"),
                    MessageRecord.direction.label("direction"),
                    MessageRecord.text.label("text"),
                    func.row_number()
                    .over(
                        partition_by=MessageRecord.conversation_id,
                        order_by=(MessageRecord.created_at.desc(), MessageRecord.id.desc()),
                    )
                    .label("row_number"),
                )
                .subquery()
            )
            conditions = [
                ConversationRecord.updated_at < before,
                self._recovery_filter(),
            ]
            search_filter = self._recovery_search_filter(search, latest_messages)
            if search_filter is not None:
                conditions.append(search_filter)
            statement = (
                select(func.count(ConversationRecord.id))
                .outerjoin(
                    latest_messages,
                    (latest_messages.c.conversation_id == ConversationRecord.id)
                    & (latest_messages.c.row_number == 1),
                )
                .where(*conditions)
            )
            return int(session.scalar(statement) or 0)

    def conversation_detail(self, reference: str, *, limit: int = 80) -> dict[str, Any] | None:
        safe_limit = max(1, min(int(limit), 200))
        with Session(self.engine) as session:
            conversation = self._find_conversation_reference(session, reference)
            if conversation is None:
                return None
            self._ensure_protocol(session, conversation)
            phone_values = self._phone_values_for_conversation(session, conversation.phone)
            conversation_ids = session.scalars(
                select(ConversationRecord.id).where(ConversationRecord.phone.in_(phone_values))
            ).all()
            if int(conversation.id) not in conversation_ids:
                conversation_ids.append(int(conversation.id))
            records = session.scalars(
                select(MessageRecord)
                .where(MessageRecord.conversation_id.in_(conversation_ids))
                .order_by(MessageRecord.created_at.desc(), MessageRecord.id.desc())
                .limit(safe_limit)
            ).all()
            messages = [
                {
                    "id": int(item.id),
                    "direction": item.direction,
                    "kind": item.kind,
                    "text": item.text or "",
                    "origin": str((item.raw or {}).get("origin") or ""),
                    "provider_message_id": item.provider_message_id,
                    "created_at": item.created_at,
                }
                for item in reversed(records)
            ]
            audit_records = session.scalars(
                select(AuditEventRecord)
                .where(AuditEventRecord.subject.in_(phone_values))
                .order_by(AuditEventRecord.created_at.asc(), AuditEventRecord.id.asc())
                .limit(200)
            ).all()
            audit = [
                {
                    "id": int(item.id),
                    "event_type": item.event_type,
                    "subject": item.subject,
                    "detail": dict(item.detail or {}),
                    "created_at": item.created_at,
                }
                for item in audit_records
            ]
            error_count = sum("error" in str(item["event_type"]).lower() for item in audit)
            handoff_count = sum(
                "handoff" in str(item["event_type"]).lower()
                or bool(item["detail"].get("handoff"))
                for item in audit
            )
            latest = messages[-1] if messages else None
            return {
                "protocol": conversation.protocol,
                "phone": conversation.phone,
                "chat_name": conversation.chat_name,
                "status": conversation.status,
                "paused_reason": conversation.paused_reason,
                "created_at": conversation.created_at,
                "updated_at": conversation.updated_at,
                "last_message_id": latest["id"] if latest else None,
                "messages": messages,
                "audit": audit,
                "diagnostics": {
                    "message_count": len(messages),
                    "inbound_count": sum(item["direction"] == "inbound" for item in messages),
                    "outbound_count": sum(item["direction"] == "outbound" for item in messages),
                    "audit_count": len(audit),
                    "error_count": error_count,
                    "handoff_count": handoff_count,
                },
            }

    def set_conversation_status(self, phone: str, status: str, reason: str | None = None) -> None:
        normalized_phone = normalize_phone(phone)
        with Session(self.engine) as session:
            record = self._find_conversation(session, normalized_phone)
            if record is None:
                record = ConversationRecord(
                    phone=normalized_phone,
                    status=status,
                    paused_reason=reason,
                )
                session.add(record)
                self._ensure_protocol(session, record)
            else:
                self._ensure_protocol(session, record)
                record.status = status
                record.paused_reason = reason
                record.updated_at = utc_now()
            session.commit()

    def skip_recovery_conversation(
        self,
        phone: str,
        expected_last_message_id: int,
        operator: str | None = None,
    ) -> bool:
        with Session(self.engine) as session:
            conversation = self._find_conversation(session, phone)
            if conversation is None:
                return False
            latest_message_id = session.scalar(
                select(MessageRecord.id)
                .where(MessageRecord.conversation_id == conversation.id)
                .order_by(MessageRecord.created_at.desc(), MessageRecord.id.desc())
                .limit(1)
            )
            if int(latest_message_id or 0) != int(expected_last_message_id):
                return False
            record = session.scalar(
                select(RecoverySkipRecord).where(
                    RecoverySkipRecord.conversation_id == conversation.id
                )
            )
            if record is None:
                record = RecoverySkipRecord(
                    conversation_id=conversation.id,
                    skipped_last_message_id=int(expected_last_message_id),
                    operator=operator,
                )
                session.add(record)
            else:
                record.skipped_last_message_id = int(expected_last_message_id)
                record.operator = operator
                record.created_at = utc_now()
            session.commit()
            return True

    @staticmethod
    def _has_newer_inbound_event(session: Session, phone: str, after: datetime) -> bool:
        target_phones = set(phone_variants(phone)) or {normalize_phone(phone)}
        if not target_phones:
            return False
        event_id = session.scalar(
            select(InboundEventRecord.id)
            .where(
                InboundEventRecord.phone.in_(target_phones),
                InboundEventRecord.received_at >= _utc_datetime(after),
            )
            .limit(1)
        )
        if event_id is not None:
            return True

        # Keep compatibility for old or manually inserted rows whose payload
        # could not be backfilled into the indexed phone column.
        unindexed_events = session.scalars(
            select(InboundEventRecord)
            .where(
                InboundEventRecord.phone.is_(None),
                InboundEventRecord.received_at >= _utc_datetime(after),
            )
        ).all()
        return any(
            normalize_phone(
                str((event.payload or {}).get("phone") or (event.payload or {}).get("participantPhone") or "")
            )
            in target_phones
            for event in unindexed_events
        )

    def inbound_payloads_after(self, phone: str, event_id: str, fallback: datetime) -> list[dict]:
        target_phones = set(phone_variants(phone)) or {normalize_phone(phone)}
        with Session(self.engine) as session:
            received_at = (
                select(InboundEventRecord.received_at)
                .where(InboundEventRecord.external_id == event_id)
                .scalar_subquery()
            )
            return list(session.scalars(
                select(InboundEventRecord.payload).where(
                    InboundEventRecord.phone.in_(target_phones),
                    InboundEventRecord.received_at >= func.coalesce(received_at, _utc_datetime(fallback)),
                )
            ))

    def claim_recovery_send(
        self,
        phone: str,
        expected_last_message_id: int,
        allowed_statuses: set[str] | frozenset[str] | tuple[str, ...],
        *,
        lease_seconds: int = 300,
    ) -> tuple[str | None, str]:
        """Reserve one recovery send and reject stale or queued customer turns."""
        with Session(self.engine) as session:
            self._lock_pending_batch_phone(session, normalize_phone(phone))
            conversation = self._find_conversation(session, phone)
            if conversation is None:
                return None, "missing"
            conversation = session.scalar(
                select(ConversationRecord)
                .where(ConversationRecord.id == int(conversation.id))
                .with_for_update()
            )
            if conversation is None:
                return None, "missing"
            if conversation.status not in allowed_statuses:
                return None, "status"

            last_message = session.scalar(
                select(MessageRecord)
                .where(MessageRecord.conversation_id == int(conversation.id))
                .order_by(MessageRecord.created_at.desc(), MessageRecord.id.desc())
                .limit(1)
            )
            if last_message is None or int(last_message.id) != int(expected_last_message_id):
                return None, "stale"
            if self._has_newer_inbound_event(session, phone, last_message.created_at):
                return None, "stale"

            now = utc_now()
            claim = session.scalar(
                select(RecoverySendClaimRecord)
                .where(RecoverySendClaimRecord.conversation_id == int(conversation.id))
                .with_for_update()
            )
            if claim is not None:
                if (
                    int(claim.expected_last_message_id) == int(expected_last_message_id)
                    and claim.status in {"sent", "suppressed"}
                ):
                    return None, "already_sent"
                if claim.status == "sending" and _utc_datetime(claim.expires_at) > now:
                    return None, "sending"
                claim.expected_last_message_id = int(expected_last_message_id)
                claim.token = uuid4().hex
                claim.status = "sending"
                claim.invalidated = False
                claim.expires_at = now + timedelta(seconds=max(30, int(lease_seconds)))
                claim.updated_at = now
            else:
                claim = RecoverySendClaimRecord(
                    conversation_id=int(conversation.id),
                    expected_last_message_id=int(expected_last_message_id),
                    token=uuid4().hex,
                    status="sending",
                    invalidated=False,
                    expires_at=now + timedelta(seconds=max(30, int(lease_seconds))),
                    created_at=now,
                    updated_at=now,
                )
                session.add(claim)
            session.commit()
            return str(claim.token), "claimed"

    def recovery_send_claim_is_current(
        self,
        token: str,
        allowed_statuses: set[str] | frozenset[str] | tuple[str, ...],
        *,
        advisory_lock_held: bool = False,
    ) -> bool:
        now = utc_now()
        with Session(self.engine) as session:
            claim = session.scalar(
                select(RecoverySendClaimRecord).where(RecoverySendClaimRecord.token == str(token))
            )
            if claim is None:
                return False
            conversation = session.get(ConversationRecord, int(claim.conversation_id))
            if conversation is not None:
                if not advisory_lock_held:
                    self._lock_pending_batch_phone(session, conversation.phone)
                conversation = session.scalar(
                    select(ConversationRecord)
                    .where(ConversationRecord.id == int(claim.conversation_id))
                    .with_for_update()
                )
                claim = session.scalar(
                    select(RecoverySendClaimRecord)
                    .where(RecoverySendClaimRecord.token == str(token))
                    .with_for_update()
                )
            last_message = (
                session.scalar(
                    select(MessageRecord)
                    .where(MessageRecord.conversation_id == int(conversation.id))
                    .order_by(MessageRecord.created_at.desc(), MessageRecord.id.desc())
                    .limit(1)
                )
                if conversation is not None
                else None
            )
            return bool(
                claim is not None
                and conversation is not None
                and claim.status == "sending"
                and not claim.invalidated
                and _utc_datetime(claim.expires_at) > now
                and conversation.status in allowed_statuses
                and last_message is not None
                and int(last_message.id) == int(claim.expected_last_message_id)
                and not self._has_newer_inbound_event(session, conversation.phone, last_message.created_at)
            )

    def finish_recovery_send_claim(
        self,
        token: str,
        *,
        sent: bool,
        suppressed: bool = False,
    ) -> None:
        with Session(self.engine) as session:
            claim = session.scalar(
                select(RecoverySendClaimRecord)
                .where(RecoverySendClaimRecord.token == str(token))
                .with_for_update()
            )
            if claim is None or claim.status != "sending":
                return
            claim.status = "sent" if sent else "suppressed" if suppressed else "failed"
            claim.expires_at = utc_now()
            claim.updated_at = utc_now()
            session.commit()

    def claim_human_handoff(self, phone: str, reason: str | None = None) -> bool:
        """Atomically claim the first handoff for an active bot conversation.

        The conditional update prevents concurrent/retried processing from
        sending the same attendant notification more than once. A later
        handoff is allowed after an attendant explicitly releases the
        conversation back to bot_active.
        """
        with Session(self.engine) as session:
            now = utc_now()
            conversation = self._find_conversation(session, phone)
            if conversation is None:
                return False
            result = session.execute(
                update(ConversationRecord)
                .where(
                    ConversationRecord.id == conversation.id,
                    ConversationRecord.status == "bot_active",
                )
                .values(
                    status="human_pending",
                    paused_reason=reason,
                    updated_at=now,
                )
            )
            session.commit()
            return int(result.rowcount or 0) == 1

    def release_all_human_conversations(self, reason: str | None = None) -> int:
        """Reactivate conversations waiting for or receiving human service.

        Intentionally leaves closed conversations untouched.
        """
        with Session(self.engine) as session:
            records = session.scalars(
                select(ConversationRecord).where(
                    ConversationRecord.status.in_(("human_pending", "human_active"))
                )
            ).all()
            now = utc_now()
            for record in records:
                record.status = "bot_active"
                record.paused_reason = reason
                record.updated_at = now
            session.commit()
            return len(records)

    def add_message(
        self,
        phone: str,
        direction: str,
        kind: str,
        text: str = "",
        provider_message_id: str | None = None,
        raw: dict | None = None,
    ) -> int:
        normalized_phone = normalize_phone(phone)
        with Session(self.engine) as session:
            conversation = self._find_conversation(session, normalized_phone)
            if conversation is None:
                conversation = ConversationRecord(phone=normalized_phone, status="bot_active")
                session.add(conversation)
                self._ensure_protocol(session, conversation)
            else:
                self._ensure_protocol(session, conversation)
            record = MessageRecord(
                conversation_id=conversation.id,
                direction=direction,
                kind=kind,
                text=text,
                provider_message_id=provider_message_id,
                raw=raw or {},
            )
            session.add(record)
            if direction == "inbound":
                session.execute(
                    delete(RecoverySkipRecord).where(
                        RecoverySkipRecord.conversation_id == conversation.id
                    )
                )
            conversation.updated_at = utc_now()
            session.commit()
            return int(record.id)

    def outbound_message_exists(
        self,
        phone: str,
        *,
        kind: str,
        text: str | None,
        reply_to: str,
        source_message_id: str | None = None,
        content_digest: str | None = None,
    ) -> bool:
        with Session(self.engine) as session:
            conversation = self._find_conversation(session, phone)
            if conversation is None:
                return False
            expected_source = str(source_message_id or reply_to)
            statement = select(MessageRecord.id).where(
                MessageRecord.conversation_id == int(conversation.id),
                MessageRecord.direction == "outbound",
                MessageRecord.kind == kind,
                or_(
                    MessageRecord.raw["source_message_id"].as_string() == expected_source,
                    MessageRecord.raw["reply_to"].as_string() == expected_source,
                ),
            )
            if text is not None:
                statement = statement.where(MessageRecord.text == text)
            if content_digest is not None:
                statement = statement.where(
                    MessageRecord.raw["content_digest"].as_string() == content_digest
                )
            if session.scalar(statement.limit(1)) is not None:
                return True

            # Before source IDs were stored on outbound rows, a successful
            # provider response could still be recognized by its provider ID
            # and the inbound message interval. This avoids replaying confirmed
            # legacy text sends while leaving ambiguous/failed attempts retryable.
            if kind != "text" or text is not None or content_digest is not None:
                return False
            inbound_id = session.scalar(
                select(MessageRecord.id)
                .where(
                    MessageRecord.conversation_id == int(conversation.id),
                    MessageRecord.direction == "inbound",
                    MessageRecord.provider_message_id == expected_source,
                )
                .order_by(MessageRecord.id)
                .limit(1)
            )
            if inbound_id is None:
                return False
            prior_inbound_id = session.scalar(
                select(MessageRecord.id)
                .where(
                    MessageRecord.conversation_id == int(conversation.id),
                    MessageRecord.direction == "inbound",
                    MessageRecord.id < int(inbound_id),
                    or_(
                        MessageRecord.provider_message_id.is_(None),
                        MessageRecord.provider_message_id != expected_source,
                    ),
                )
                .limit(1)
            )
            if prior_inbound_id is not None:
                # Older records do not identify which turn a response belongs
                # to. Do not infer a match once the conversation has multiple
                # turns; a false positive would suppress a current reply.
                return False
            next_inbound_id = session.scalar(
                select(MessageRecord.id)
                .where(
                    MessageRecord.conversation_id == int(conversation.id),
                    MessageRecord.direction == "inbound",
                    MessageRecord.id > int(inbound_id),
                    or_(
                        MessageRecord.provider_message_id.is_(None),
                        MessageRecord.provider_message_id != expected_source,
                    ),
                )
                .order_by(MessageRecord.id)
                .limit(1)
            )
            legacy_send = select(MessageRecord.id).where(
                MessageRecord.conversation_id == int(conversation.id),
                MessageRecord.direction == "outbound",
                MessageRecord.kind == "text",
                MessageRecord.id > int(inbound_id),
                MessageRecord.provider_message_id.is_not(None),
            )
            if next_inbound_id is not None:
                legacy_send = legacy_send.where(MessageRecord.id < int(next_inbound_id))
            return session.scalar(legacy_send.limit(1)) is not None

    def has_message_provider_id(self, phone: str, provider_message_id: str | None) -> bool:
        if not provider_message_id:
            return False
        normalized_phone = normalize_phone(phone)
        with Session(self.engine) as session:
            conversation = self._find_conversation(session, normalized_phone)
            if conversation is None:
                return False
            message_id = session.scalar(
                select(MessageRecord.id)
                .where(
                    MessageRecord.conversation_id == conversation.id,
                    MessageRecord.provider_message_id == str(provider_message_id),
                )
                .limit(1)
            )
            return message_id is not None

    def update_message_text(self, message_id: int, text: str) -> None:
        """Update derived text for an already stored media message.

        Media descriptions are produced after the inbound event is persisted.
        Keeping the description in the message text makes it available to a
        later turn without storing the original media or exposing it in raw
        webhook data.
        """
        with Session(self.engine) as session:
            record = session.get(MessageRecord, int(message_id))
            if record is None:
                return
            record.text = text or ""
            conversation = session.get(ConversationRecord, record.conversation_id)
            if conversation is not None:
                conversation.updated_at = utc_now()
            session.commit()

    def sent_notice(self, phone: str, notice: str) -> bool:
        with Session(self.engine) as session:
            conversation = self._find_conversation(session, phone)
            if conversation is None:
                return False
            phones = self._phone_values_for_conversation(session, conversation.phone)
            return session.scalar(
                select(MessageRecord.id).join(ConversationRecord).where(
                    ConversationRecord.phone.in_(phones),
                    MessageRecord.direction == "outbound",
                    MessageRecord.raw["notice"].as_string() == notice,
                    MessageRecord.raw["suppressed"].as_boolean().is_(False),
                ).limit(1)
            ) is not None

    def recent_messages(
        self,
        phone: str,
        limit: int = 20,
        *,
        newer_than: datetime | None = None,
        outbound_provider_id: str | None = None,
    ) -> list[dict[str, str]]:
        with Session(self.engine) as session:
            conversation = self._find_conversation(session, phone)
            if conversation is None:
                return []
            phone_values = self._phone_values_for_conversation(session, conversation.phone)
            conversation_ids = session.scalars(
                select(ConversationRecord.id).where(ConversationRecord.phone.in_(phone_values))
            ).all()
            if int(conversation.id) not in conversation_ids:
                conversation_ids.append(int(conversation.id))
            query = select(MessageRecord).where(MessageRecord.conversation_id.in_(conversation_ids))
            if outbound_provider_id is not None:
                query = query.where(
                    MessageRecord.direction == "outbound",
                    MessageRecord.provider_message_id == outbound_provider_id,
                )
            records = session.scalars(
                query
                .order_by(MessageRecord.created_at.desc(), MessageRecord.id.desc())
                .limit(limit)
            ).all()
            if newer_than is not None:
                cutoff = _utc_datetime(newer_than)
                records = [
                    item for item in records if _utc_datetime(item.created_at) >= cutoff
                ]
            return [
                {"role": "user" if item.direction == "inbound" else "assistant", "content": item.text}
                for item in reversed(records)
                if item.text
            ]

    def register_inbound_event(
        self,
        external_id: str,
        payload: dict,
        *,
        phone: str | None = None,
    ) -> tuple[int, bool]:
        normalized_phone = normalize_phone(
            phone or str(payload.get("phone") or payload.get("participantPhone") or "")
        )
        with Session(self.engine, expire_on_commit=False) as session:
            existing = session.scalar(select(InboundEventRecord).where(InboundEventRecord.external_id == external_id))
            if existing is not None:
                if not existing.phone and normalized_phone:
                    existing.phone = normalized_phone
                    session.commit()
                return int(existing.id), False
            record = InboundEventRecord(
                external_id=external_id,
                phone=normalized_phone or None,
                payload=payload,
            )
            session.add(record)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = session.scalar(select(InboundEventRecord).where(InboundEventRecord.external_id == external_id))
                if existing is None:
                    raise
                if not existing.phone and normalized_phone:
                    existing.phone = normalized_phone
                    session.commit()
                return int(existing.id), False
            return int(record.id), True

    def unlinked_inbound_events(self, *, limit: int = 100) -> list[tuple[int, dict[str, Any]]]:
        """Return durable webhook receipts that still need a queue link."""
        has_job = select(JobRecord.id).where(JobRecord.event_id == InboundEventRecord.id).exists()
        has_batch = select(BatchEventRecord.id).where(BatchEventRecord.event_id == InboundEventRecord.id).exists()
        with Session(self.engine) as session:
            events = session.scalars(
                select(InboundEventRecord)
                .where(~has_job, ~has_batch)
                .order_by(InboundEventRecord.received_at, InboundEventRecord.id)
                .limit(max(1, int(limit)))
            ).all()
            return [(int(event.id), dict(event.payload or {})) for event in events]

    @staticmethod
    def _lock_pending_batch_phone(session: Session, phone: str) -> None:
        bind = session.get_bind()
        if bind.dialect.name == "postgresql":
            lock_key = f"message-batch:{phone}"
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                {"lock_key": lock_key},
            )

    def acquire_recovery_send_lock(self, phone: str):
        """Hold the per-phone advisory lock across one external recovery send."""
        if self.engine.dialect.name != "postgresql":
            return None
        connection = self.engine.connect()
        lock_key = f"message-batch:{normalize_phone(phone)}"
        acquired = False
        try:
            connection.execute(
                text("SELECT pg_advisory_lock(hashtextextended(:lock_key, 0))"),
                {"lock_key": lock_key},
            )
            acquired = True
            connection.commit()
            return connection
        except Exception:
            if acquired:
                try:
                    connection.execute(
                        text("SELECT pg_advisory_unlock(hashtextextended(:lock_key, 0))"),
                        {"lock_key": lock_key},
                    )
                    connection.commit()
                except Exception:
                    connection.invalidate()
            connection.close()
            raise

    @staticmethod
    def release_recovery_send_lock(phone: str, connection) -> None:
        if connection is None:
            return
        lock_key = f"message-batch:{normalize_phone(phone)}"
        try:
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtextextended(:lock_key, 0))"),
                {"lock_key": lock_key},
            )
            connection.commit()
        except Exception:
            connection.invalidate()
            raise
        finally:
            connection.close()

    def _enqueue_job_in_session(
        self,
        session: Session,
        event_id: int,
        phone: str | None,
        debounce_seconds: int,
    ) -> int:
        if phone is not None or debounce_seconds > 0:
            batch_phone = phone or f"event:{event_id}"
            self._lock_pending_batch_phone(session, batch_phone)

        existing_link = session.scalar(
            select(BatchEventRecord).where(BatchEventRecord.event_id == event_id)
        )
        if existing_link is not None:
            return int(existing_link.batch_id)

        existing_job = session.scalar(
            select(JobRecord).where(JobRecord.event_id == event_id).order_by(JobRecord.id).limit(1)
        )
        if existing_job is not None:
            return int(existing_job.id)

        if phone is None and debounce_seconds <= 0:
            job = JobRecord(event_id=event_id, status="pending", available_at=utc_now())
            session.add(job)
            session.flush()
            return int(job.id)

        due_at = utc_now() + timedelta(seconds=max(0, int(debounce_seconds)))
        batch_phone = phone or f"event:{event_id}"
        batch = session.scalar(
            select(MessageBatchRecord)
            .where(MessageBatchRecord.phone == batch_phone, MessageBatchRecord.status == "pending")
            .order_by(MessageBatchRecord.id.desc())
            .limit(1)
            .with_for_update()
        )
        if batch is None:
            batch = MessageBatchRecord(
                phone=batch_phone,
                status="pending",
                available_at=due_at,
                updated_at=utc_now(),
            )
            session.add(batch)
            session.flush()
        else:
            batch.available_at = due_at
            batch.updated_at = utc_now()
        session.add(BatchEventRecord(batch_id=batch.id, event_id=event_id))
        session.flush()
        return int(batch.id)

    @staticmethod
    def _invalidate_recovery_send_claim_in_session(session: Session, phone: str) -> None:
        conversation = Repository._find_conversation(session, phone)
        if conversation is None:
            return
        claim = session.scalar(
            select(RecoverySendClaimRecord)
            .where(RecoverySendClaimRecord.conversation_id == int(conversation.id))
            .with_for_update()
        )
        if claim is not None and claim.status == "sending":
            claim.invalidated = True
            claim.updated_at = utc_now()

    def register_inbound_event_and_enqueue(
        self,
        external_id: str,
        payload: dict,
        *,
        phone: str,
        debounce_seconds: int,
    ) -> tuple[int, bool, int]:
        """Persist a callback and its queue link in the same transaction.

        Replayed callbacks also repair an older orphan event that has no job or
        batch link, while existing queued/processed events remain idempotent.
        """
        for attempt in range(3):
            with Session(self.engine, expire_on_commit=False) as session:
                try:
                    self._lock_pending_batch_phone(session, phone)
                    record = session.scalar(
                        select(InboundEventRecord).where(InboundEventRecord.external_id == external_id)
                    )
                    created = record is None
                    if record is None:
                        record = InboundEventRecord(
                            external_id=external_id,
                            phone=normalize_phone(phone) or None,
                            payload=payload,
                        )
                        session.add(record)
                        session.flush()
                    elif not record.phone:
                        record.phone = normalize_phone(phone) or None
                    event_id = int(record.id)
                    job_id = self._enqueue_job_in_session(
                        session,
                        event_id,
                        phone,
                        debounce_seconds,
                    )
                    if created:
                        self._invalidate_recovery_send_claim_in_session(session, phone)
                    session.commit()
                    return event_id, created, job_id
                except IntegrityError:
                    session.rollback()
                    if attempt == 2:
                        raise
        raise RuntimeError("Could not register inbound event after concurrent retries")

    def enqueue_job(
        self,
        event_id: int,
        phone: str | None = None,
        debounce_seconds: int = 0,
    ) -> int:
        """Queue a durable per-phone debounce batch.

        Calls without a phone and without a delay retain the legacy one-event
        behavior used by older integrations and tests.
        """
        for attempt in range(3):
            with Session(self.engine, expire_on_commit=False) as session:
                try:
                    job_id = self._enqueue_job_in_session(
                        session,
                        event_id,
                        phone,
                        debounce_seconds,
                    )
                    session.commit()
                    return job_id
                except IntegrityError:
                    session.rollback()
                    if attempt == 2:
                        raise
        raise RuntimeError("Could not enqueue inbound event after concurrent retries")

    def _claim_legacy_job(self, session: Session, now: datetime) -> tuple[int, dict, int] | None:
        job = session.scalar(
            select(JobRecord)
            .where(JobRecord.status == "pending", JobRecord.available_at <= now)
            .order_by(JobRecord.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        job.status = "processing"
        job.attempts += 1
        job.available_at = now + timedelta(seconds=JOB_LEASE_SECONDS)
        attempts = int(job.attempts)
        event = session.get(InboundEventRecord, job.event_id)
        session.commit()
        return int(job.id), dict(event.payload) if event is not None else {}, attempts

    @staticmethod
    def _reclaim_expired_jobs(session: Session, now: datetime) -> None:
        expired_jobs = session.scalars(
            select(JobRecord)
            .where(JobRecord.status == "processing", JobRecord.available_at <= now)
            .order_by(JobRecord.id)
            .with_for_update(skip_locked=True)
        ).all()
        for job in expired_jobs:
            job.error = "Worker lease expired before completion"
            if job.attempts < 3:
                job.status = "pending"
                job.available_at = now
            else:
                job.status = "failed"
                job.finished_at = now

        expired_batches = session.scalars(
            select(MessageBatchRecord)
            .where(MessageBatchRecord.status == "processing", MessageBatchRecord.available_at <= now)
            .order_by(MessageBatchRecord.id)
            .with_for_update(skip_locked=True)
        ).all()
        for batch in expired_batches:
            batch.error = "Worker lease expired before completion"
            batch.updated_at = now
            if batch.attempts < 3:
                batch.status = "pending"
                batch.available_at = now
            else:
                batch.status = "failed"
                batch.finished_at = now

    def claim_next_job(
        self,
        *,
        include_attempt: bool = False,
    ) -> tuple[int, dict] | tuple[int, dict, int] | None:
        with Session(self.engine, expire_on_commit=False) as session:
            now = utc_now()
            self._reclaim_expired_jobs(session, now)
            session.commit()
            legacy = self._claim_legacy_job(session, now)
            if legacy is not None:
                return legacy if include_attempt else legacy[:2]
            batch = session.scalar(
                select(MessageBatchRecord)
                .where(MessageBatchRecord.status == "pending", MessageBatchRecord.available_at <= now)
                .order_by(MessageBatchRecord.available_at, MessageBatchRecord.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if batch is None:
                return None
            batch.status = "processing"
            batch.attempts += 1
            attempts = int(batch.attempts)
            batch.updated_at = now
            batch.available_at = now + timedelta(seconds=JOB_LEASE_SECONDS)
            links = session.scalars(
                select(BatchEventRecord)
                .where(BatchEventRecord.batch_id == batch.id)
                .order_by(BatchEventRecord.event_id)
            ).all()
            payloads = [dict(link.event.payload) for link in links if link.event is not None]
            session.commit()
            if len(payloads) == 1:
                payload: dict = payloads[0]
            else:
                payload = {"_batch_payloads": payloads}
            claimed = (-int(batch.id), payload, attempts)
            return claimed if include_attempt else claimed[:2]

    def renew_job_lease(self, job_id: int, expected_attempts: int | None = None) -> bool:
        now = utc_now()
        with Session(self.engine) as session:
            if job_id < 0:
                conditions = [
                    MessageBatchRecord.id == -job_id,
                    MessageBatchRecord.status == "processing",
                ]
                if expected_attempts is not None:
                    conditions.append(MessageBatchRecord.attempts == int(expected_attempts))
                result = session.execute(
                    update(MessageBatchRecord)
                    .where(*conditions)
                    .values(available_at=now + timedelta(seconds=JOB_LEASE_SECONDS), updated_at=now)
                )
            else:
                conditions = [JobRecord.id == job_id, JobRecord.status == "processing"]
                if expected_attempts is not None:
                    conditions.append(JobRecord.attempts == int(expected_attempts))
                result = session.execute(
                    update(JobRecord)
                    .where(*conditions)
                    .values(available_at=now + timedelta(seconds=JOB_LEASE_SECONDS))
                )
            session.commit()
            return int(result.rowcount or 0) == 1

    def finish_job(self, job_id: int, expected_attempts: int | None = None) -> None:
        with Session(self.engine) as session:
            if job_id < 0:
                batch = session.get(MessageBatchRecord, -job_id)
                if batch and (
                    expected_attempts is None
                    or (batch.status == "processing" and batch.attempts == int(expected_attempts))
                ):
                    batch.status = "done"
                    batch.finished_at = utc_now()
                    batch.updated_at = utc_now()
                    batch.error = None
                    session.commit()
                return
            job = session.get(JobRecord, job_id)
            if job and (
                expected_attempts is None
                or (job.status == "processing" and job.attempts == int(expected_attempts))
            ):
                job.status = "done"
                job.finished_at = utc_now()
                job.error = None
                session.commit()

    def fail_job(
        self,
        job_id: int,
        error: str,
        retry: bool = True,
        expected_attempts: int | None = None,
    ) -> None:
        with Session(self.engine) as session:
            if job_id < 0:
                batch = session.get(MessageBatchRecord, -job_id)
                if batch and (
                    expected_attempts is None
                    or (batch.status == "processing" and batch.attempts == int(expected_attempts))
                ):
                    batch.status = "pending" if retry and batch.attempts < 3 else "failed"
                    batch.error = error[:4000]
                    batch.available_at = utc_now() + timedelta(seconds=min(30, max(1, 2**batch.attempts)))
                    batch.updated_at = utc_now()
                    if batch.status == "failed":
                        batch.finished_at = utc_now()
                    session.commit()
                return
            job = session.get(JobRecord, job_id)
            if job and (
                expected_attempts is None
                or (job.status == "processing" and job.attempts == int(expected_attempts))
            ):
                job.status = "pending" if retry and job.attempts < 3 else "failed"
                job.error = error[:4000]
                job.available_at = utc_now()
                if job.status == "failed":
                    job.finished_at = utc_now()
                session.commit()

    def audit(self, event_type: str, subject: str | None, detail: dict | None = None) -> None:
        with Session(self.engine) as session:
            session.add(AuditEventRecord(event_type=event_type, subject=subject, detail=detail or {}))
            session.commit()

    def recent_agent_tokens(self, phone: str, protocol: str | None, since: datetime) -> int:
        with Session(self.engine) as session:
            events = session.scalars(
                select(AuditEventRecord.detail).where(
                    AuditEventRecord.event_type == "agent_response",
                    AuditEventRecord.created_at >= since,
                    AuditEventRecord.subject.in_(phone_variants(phone)),
                )
            )
            return sum(int(event.get("llm_tokens") or 0) for event in events
                       if event and event.get("protocol") == protocol)

    def audit_error_summary(self, hours: int = 24) -> dict[str, Any]:
        since = utc_now() - timedelta(hours=max(1, int(hours)))
        with Session(self.engine) as session:
            rows = session.execute(
                select(AuditEventRecord.event_type, func.count(AuditEventRecord.id))
                .where(
                    AuditEventRecord.created_at >= since,
                    AuditEventRecord.event_type.ilike("%error%"),
                )
                .group_by(AuditEventRecord.event_type)
                .order_by(func.count(AuditEventRecord.id).desc(), AuditEventRecord.event_type)
            ).all()
            latest = session.scalar(
                select(AuditEventRecord)
                .where(
                    AuditEventRecord.created_at >= since,
                    AuditEventRecord.event_type.ilike("%error%"),
                )
                .order_by(AuditEventRecord.created_at.desc(), AuditEventRecord.id.desc())
                .limit(1)
            )
        return {
            "window_hours": max(1, int(hours)),
            "count": sum(int(total) for _event_type, total in rows),
            "by_type": {str(event_type): int(total) for event_type, total in rows},
            "last_event": (
                {
                    "event_type": latest.event_type,
                    "created_at": latest.created_at,
                }
                if latest is not None
                else None
            ),
        }

    def list_audit_events(
        self,
        *,
        limit: int = 50,
        event_type: str | None = None,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with Session(self.engine) as session:
            statement = select(AuditEventRecord).order_by(
                AuditEventRecord.created_at.desc(), AuditEventRecord.id.desc()
            )
            if event_type:
                statement = statement.where(AuditEventRecord.event_type == event_type)
            records = session.scalars(statement.limit(safe_limit)).all()
            return [
                {
                    "id": int(record.id),
                    "event_type": record.event_type,
                    "subject": record.subject,
                    "detail": dict(record.detail or {}),
                    "created_at": record.created_at,
                }
                for record in records
            ]

    def cleanup(self, older_than: datetime) -> dict[str, int]:
        with Session(self.engine) as session:
            old_conversations = session.scalars(
                select(ConversationRecord).where(ConversationRecord.updated_at < older_than)
            ).all()
            old_events = session.scalars(
                select(InboundEventRecord).where(InboundEventRecord.received_at < older_than)
            ).all()
            old_audits = session.scalars(select(AuditEventRecord).where(AuditEventRecord.created_at < older_than)).all()
            old_batches = session.scalars(
                select(MessageBatchRecord).where(MessageBatchRecord.updated_at < older_than)
            ).all()
            usage_cutoff = utc_now() - timedelta(days=LLM_USAGE_RETENTION_DAYS)
            old_usage_count = session.execute(
                delete(LLMUsageRecord).where(LLMUsageRecord.created_at < usage_cutoff)
            ).rowcount or 0
            old_conversation_ids = [int(record.id) for record in old_conversations]
            if old_conversation_ids:
                session.execute(
                    delete(RecoverySkipRecord).where(
                        RecoverySkipRecord.conversation_id.in_(old_conversation_ids)
                    )
                )
                session.execute(
                    delete(RecoverySendClaimRecord).where(
                        RecoverySendClaimRecord.conversation_id.in_(old_conversation_ids)
                    )
                )
            for record in old_conversations:
                session.delete(record)
            for record in old_events:
                session.delete(record)
            for record in old_audits:
                session.delete(record)
            for record in old_batches:
                session.delete(record)
            session.commit()
            return {
                "conversations": len(old_conversations),
                "events": len(old_events),
                "audits": len(old_audits),
                "batches": len(old_batches),
                "llm_usage": int(old_usage_count),
            }
