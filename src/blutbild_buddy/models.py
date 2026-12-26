"""Tables. A change here needs a new file in migrations/versions."""

import secrets
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    TypeDecorator,
    UniqueConstraint,
    types,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    """Random, so that nobody can guess or count records from an address."""
    return secrets.token_hex(8)


class UtcDateTime(TypeDecorator):
    """Always UTC, in Python with time zone, in SQLite without."""

    impl = types.DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UtcDateTime, dict: JSON(none_as_null=True)}


class Account(Base):
    """Someone who signs in."""

    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(60))
    name_key: Mapped[str] = mapped_column(String(180), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    is_admin: Mapped[bool] = mapped_column(default=False)
    language: Mapped[str | None] = mapped_column(String(2))  # None: as in the browser
    theme: Mapped[str | None] = mapped_column(String(5))  # None: as on the device
    created_at: Mapped[datetime] = mapped_column(default=now)
    password_changed_at: Mapped[datetime] = mapped_column(default=now)
    last_sign_in_at: Mapped[datetime | None]
    blocked_at: Mapped[datetime | None]
    # Set when somebody else made a reset link; shown until the account confirms it.
    reset_notice_at: Mapped[datetime | None]


class SignIn(Base):
    """One signed-in device."""

    __tablename__ = "sign_ins"
    __table_args__ = (Index("ix_sign_ins_account_id", "account_id"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    device: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)
    last_used_at: Mapped[datetime] = mapped_column(default=now)


class Link(Base):
    """A link that works once: an invitation, or a new password for an account."""

    __tablename__ = "links"
    __table_args__ = (
        CheckConstraint("(kind = 'invite') = (account_id IS NULL)", name="ck_links_kind"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(6))  # invite, reset
    name: Mapped[str] = mapped_column(String(60))
    is_admin: Mapped[bool] = mapped_column(default=False)
    account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(default=now)
    expires_at: Mapped[datetime]


class Person(Base):
    """Someone whose results are kept. Has exactly one owner."""

    __tablename__ = "people"
    __table_args__ = (
        Index("ix_people_owner_id", "owner_id"),
        CheckConstraint("sex IN ('female', 'male', 'diverse')", name="ck_people_sex"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    # RESTRICT: an account that owns people cannot be deleted.
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(80))
    birth_date: Mapped[date | None]
    sex: Mapped[str | None] = mapped_column(String(7))
    height_cm: Mapped[float | None]
    weight_kg: Mapped[float | None]
    context: Mapped[str] = mapped_column(String(4000), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)

    owner: Mapped[Account] = relationship()
    shares: Mapped[list["Share"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="Share.created_at"
    )


class Share(Base):
    """Access that the owner gave to another account."""

    __tablename__ = "shares"
    __table_args__ = (
        Index("ix_shares_account_id", "account_id"),
        CheckConstraint("role IN ('view', 'edit')", name="ck_shares_role"),
    )

    person_id: Mapped[str] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(4))
    created_at: Mapped[datetime] = mapped_column(default=now)

    account: Mapped[Account] = relationship()


class Activity(Base):
    """What happened to accounts and access. Never holds a person's name or data."""

    __tablename__ = "activity"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)
    actor: Mapped[str | None] = mapped_column(String(60))  # None: the server itself
    action: Mapped[str] = mapped_column(String(40))
    target: Mapped[str | None] = mapped_column(String(60))  # name of an account


class KnowledgePackage(Base):
    """The package that an admin loaded. There is at most one, with the ID 1."""

    __tablename__ = "knowledge_packages"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(40))
    content: Mapped[dict]
    loaded_at: Mapped[datetime] = mapped_column(default=now)
    loaded_by: Mapped[str] = mapped_column(String(60))


class KnowledgeChange(Base):
    """One entry of the package as an admin of this server changed it."""

    __tablename__ = "knowledge_changes"
    __table_args__ = (UniqueConstraint("kind", "entry_id", name="uq_knowledge_changes_entry"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    entry_id: Mapped[str] = mapped_column(String(60))
    content: Mapped[dict]
    # The entry of the package at that time. None: the package had no such entry.
    base: Mapped[dict | None]
    changed_at: Mapped[datetime] = mapped_column(default=now)
    changed_by: Mapped[str] = mapped_column(String(60))
