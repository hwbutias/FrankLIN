"""Relational storage. Every row carries tenant_id, and reads go through `owned`."""

import uuid
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import JSON, DateTime, ForeignKey, LargeBinary, Select, String, create_engine, event, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.types import TypeDecorator

from .config import get_settings
from .crypto import decrypt, encrypt


class EncryptedText(TypeDecorator):
    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(value.encode())

    def process_result_value(self, value, dialect):
        return None if value is None else decrypt(value).decode()


class EncryptedBytes(TypeDecorator):
    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(value)

    def process_result_value(self, value, dialect):
        return None if value is None else decrypt(value)


class Base(DeclarativeBase):
    pass


class TenantRow:
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None))


class Conversation(TenantRow, Base):
    __tablename__ = "conversations"
    title: Mapped[str] = mapped_column(EncryptedText)
    framework: Mapped[str] = mapped_column(String(16))
    # One-way: once True, nothing in this conversation may reach a cloud model.
    local_only: Mapped[bool] = mapped_column(default=False)


class Message(TenantRow, Base):
    __tablename__ = "messages"
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(EncryptedText)
    document_ids: Mapped[list] = mapped_column(JSON, default=list)
    # Tool runs, citations and generated files shown beside an assistant reply.
    activity: Mapped[str] = mapped_column(EncryptedText, default="[]")
    provider: Mapped[str | None] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(128))
    input_tokens: Mapped[int] = mapped_column(default=0)
    cached_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)


class Document(TenantRow, Base):
    __tablename__ = "documents"
    name: Mapped[str] = mapped_column(EncryptedText)
    category: Mapped[str] = mapped_column(String(32))
    confidential: Mapped[bool] = mapped_column(default=False)
    text: Mapped[str] = mapped_column(EncryptedText, deferred=True)
    blob: Mapped[bytes] = mapped_column(EncryptedBytes, deferred=True)


class Artifact(TenantRow, Base):
    __tablename__ = "artifacts"
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(EncryptedText)
    blob: Mapped[bytes] = mapped_column(EncryptedBytes, deferred=True)


@lru_cache
def engine():
    settings = get_settings()
    url = settings.database_url or f"sqlite:///{settings.data_dir / 'franklin.db'}"
    eng = create_engine(url)
    if eng.dialect.name == "sqlite":

        @event.listens_for(eng, "connect")
        def _foreign_keys(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    return eng


def session() -> Session:
    return Session(engine(), expire_on_commit=False)


def owned[T: TenantRow](model: type[T], tenant_id: str) -> Select[tuple[T]]:
    return select(model).where(model.tenant_id == tenant_id)


def get_owned[T: TenantRow](db: Session, model: type[T], tenant_id: str, row_id: str) -> T | None:
    return db.scalar(owned(model, tenant_id).where(model.id == row_id))
