import uuid
from datetime import datetime, timezone

from sqlalchemy import ARRAY, DateTime, ForeignKey, Index, LargeBinary, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


def pk():
    return mapped_column(primary_key=True, default=uuid.uuid4)


def user_fk():
    return mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


def ts(**kw):
    return mapped_column(DateTime(timezone=True), **kw)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = pk()
    email: Mapped[str] = mapped_column(String(320), unique=True)
    email_verified: Mapped[bool] = mapped_column(default=False)
    password_hash: Mapped[str | None]
    google_sub: Mapped[str | None] = mapped_column(unique=True)
    next_number: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = ts(default=now)


class WebSession(Base):
    __tablename__ = "web_sessions"
    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = user_fk()
    expires_at: Mapped[datetime] = ts()


class PasswordReset(Base):
    __tablename__ = "password_resets"
    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = user_fk()
    expires_at: Mapped[datetime] = ts()


class File(Base):
    __tablename__ = "files"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = user_fk()
    name: Mapped[str] = mapped_column(String(120))
    template: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(JSONB)
    assets: Mapped[dict] = mapped_column(JSONB, default=dict)  # nome -> id do blob
    revision: Mapped[int] = mapped_column(default=0)
    page_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = ts(default=now)
    updated_at: Mapped[datetime] = ts(default=now)
    deleted_at: Mapped[datetime | None] = ts()


class Blob(Base):
    __tablename__ = "blobs"
    id: Mapped[uuid.UUID] = pk()
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"), index=True)
    mime: Mapped[str] = mapped_column(String(40))
    size: Mapped[int]
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class Render(Base):
    """PDF e páginas da revisão atual."""
    __tablename__ = "renders"
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int]
    pdf: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    pages: Mapped[list[bytes]] = mapped_column(ARRAY(LargeBinary), deferred=True)


class Version(Base):
    __tablename__ = "versions"
    __table_args__ = (Index("ix_versions_file_revision", "file_id", "revision"),)
    id: Mapped[uuid.UUID] = pk()
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    revision: Mapped[int]
    name: Mapped[str | None] = mapped_column(String(120))
    origin: Mapped[str] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(Text, deferred=True)
    data: Mapped[dict] = mapped_column(JSONB, deferred=True)
    assets: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = ts(default=now)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = user_fk()
    client: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(40))
    file_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    revision: Mapped[int | None]
    at: Mapped[datetime] = ts(default=now)


class OAuthClient(Base):
    __tablename__ = "oauth_clients"
    client_id: Mapped[str] = mapped_column(String(2048), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    redirect_uris: Mapped[list] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = ts(default=now)


class OAuthRequest(Base):
    """Pedido de autorização que espera a decisão do usuário."""
    __tablename__ = "oauth_requests"
    id: Mapped[str] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(2048))
    redirect_uri: Mapped[str] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(Text)
    code_challenge: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = ts()


class Grant(Base):
    """Cliente MCP conectado a uma conta."""
    __tablename__ = "grants"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = user_fk()
    client_id: Mapped[str] = mapped_column(String(2048))
    client_name: Mapped[str] = mapped_column(String(120))
    resource: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = ts(default=now)
    last_used_at: Mapped[datetime | None] = ts()


class OAuthCode(Base):
    __tablename__ = "oauth_codes"
    code_hash: Mapped[str] = mapped_column(primary_key=True)
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grants.id", ondelete="CASCADE"))
    redirect_uri: Mapped[str] = mapped_column(Text)
    code_challenge: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = ts()
    used_at: Mapped[datetime | None] = ts()


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"
    token_hash: Mapped[str] = mapped_column(primary_key=True)
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grants.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # access | refresh
    expires_at: Mapped[datetime] = ts()
    used_at: Mapped[datetime | None] = ts()
