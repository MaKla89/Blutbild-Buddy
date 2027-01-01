"""Tables. A change here needs a new file in migrations/versions."""

import secrets
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    false,
    text,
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
    type_annotation_map = {datetime: UtcDateTime, dict: JSON(none_as_null=True),
                           list: JSON(none_as_null=True)}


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
    # Marker to unit. What is missing is shown as it was printed.
    units: Mapped[dict | None]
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
    # A doctor explained the BMI: date, note, by, and the weight reading and BMI of that moment.
    bmi_clarified: Mapped[dict | None]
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


def _person_id(**options):
    return mapped_column(ForeignKey("people.id", ondelete="CASCADE"), **options)


class Report(Base):
    """An uploaded file. Its values count only after the review."""

    __tablename__ = "reports"
    __table_args__ = (UniqueConstraint("person_id", "sha256", name="uq_reports_file"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    person_id: Mapped[str] = _person_id()
    file_name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(4))  # pdf, jpg, png, webp
    size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    pages: Mapped[int | None]
    state: Mapped[str] = mapped_column(String(10), default="waiting")
    # waiting, reading, review, done, failed, or home: it holds readings from home
    error: Mapped[str | None] = mapped_column(String(40))
    date: Mapped[date | None]  # of the sample, or else of the report
    date_source: Mapped[str] = mapped_column(String(6), default="sample")  # sample, report
    lab: Mapped[str] = mapped_column(String(120), default="")
    # What the model read about the report as a whole, and questions about it.
    printed: Mapped[dict | None]
    reading: Mapped[int] = mapped_column(default=0)  # counts how often it was read
    created_at: Mapped[datetime] = mapped_column(default=now)
    created_by: Mapped[str] = mapped_column(String(60))
    imported_at: Mapped[datetime | None]
    imported_by: Mapped[str | None] = mapped_column(String(60))


class Entry(Base):
    """One line of a report, as read, with questions and the decision."""

    __tablename__ = "entries"
    __table_args__ = (
        Index("ix_entries_report_id", "report_id"),
        CheckConstraint("kind IN ('value', 'finding')", name="ck_entries_kind"),
        CheckConstraint("decision IN ('use', 'skip')", name="ck_entries_decision"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    reading: Mapped[int]
    page: Mapped[int]
    position: Mapped[int]
    kind: Mapped[str] = mapped_column(String(7))  # value, finding
    printed: Mapped[dict]  # exactly as on the page, never changed
    content: Mapped[dict]  # what it will be saved as
    questions: Mapped[list]
    decision: Mapped[str | None] = mapped_column(String(4))  # use, skip
    edited: Mapped[bool] = mapped_column(default=False)
    # The result or finding that was made of it.
    item_id: Mapped[str | None] = mapped_column(String(16))
    # What the AI review did with it, see aireview.py, or that it was accepted unchecked.
    ai: Mapped[dict | None]


class Check(Base):
    """The last check of a finished report: its pages were read again, see recheck.py."""

    __tablename__ = "checks"

    report_id: Mapped[str] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), primary_key=True)
    reading: Mapped[int] = mapped_column(default=0)  # of the report, when it was compared
    rules: Mapped[int] = mapped_column(default=0)
    model: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime | None]  # None: not finished
    values: Mapped[int] = mapped_column(default=0)  # how many were compared
    found: Mapped[list] = mapped_column(default=list)
    kept: Mapped[list] = mapped_column(default=list)  # what a person has answered
    unread: Mapped[list] = mapped_column(default=list)  # pages that the model could not read
    work: Mapped[dict] = mapped_column(default=dict)  # pages and answers of a check that goes on


class Result(Base):
    """One value of one marker on one day."""

    __tablename__ = "results"
    __table_args__ = (
        Index("ix_results_person_id", "person_id", "marker_id", "date"),
        Index("ix_results_report_id", "report_id"),
        CheckConstraint("kind IN ('number', 'words', 'titer', 'none')", name="ck_results_kind"),
        CheckConstraint("kind != 'number' OR value IS NOT NULL", name="ck_results_value"),
        CheckConstraint("sign IN ('<', '>')", name="ck_results_sign"),
        CheckConstraint("date_source IN ('sample', 'report')", name="ck_results_date_source"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    person_id: Mapped[str] = _person_id()
    report_id: Mapped[str | None] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    page: Mapped[int | None]
    # None: the knowledge package has no such marker.
    marker_id: Mapped[str | None] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(100))
    date: Mapped[date]
    # "08:10". Only if it was printed or typed in: several samples can be of one day.
    time: Mapped[str | None] = mapped_column(String(5))
    date_source: Mapped[str] = mapped_column(String(6), default="sample")
    kind: Mapped[str] = mapped_column(String(6))  # number, words, titer, none
    sign: Mapped[str | None] = mapped_column(String(1))
    value: Mapped[float | None]
    word: Mapped[str | None] = mapped_column(String(60))
    titer: Mapped[int | None]
    unit: Mapped[str | None] = mapped_column(String(40))
    # The range that was printed beside it, in the same unit.
    low: Mapped[float | None]
    high: Mapped[float | None]
    expected: Mapped[list | None]
    highest_titer: Mapped[int | None]
    printed: Mapped[dict]  # value, unit, range and name as they were read or typed in
    note: Mapped[str] = mapped_column(String(500), default="")
    used: Mapped[bool] = mapped_column(default=True)
    corrected: Mapped[bool] = mapped_column(default=False)
    # Counts because of an AI review or "accept all suggestions". No person has confirmed it yet.
    ai: Mapped[bool | None]
    # A doctor explained why this one value is unusual: date, note, by. The status stays the same.
    clarified: Mapped[dict | None]
    created_at: Mapped[datetime] = mapped_column(default=now)


class Finding(Base):
    """Something that a doctor wrote."""

    __tablename__ = "findings"
    __table_args__ = (
        Index("ix_findings_person_id", "person_id"),
        CheckConstraint("follow_up IN ('needed', 'planned', 'none')", name="ck_findings_follow_up"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    person_id: Mapped[str] = _person_id()
    report_id: Mapped[str | None] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    page: Mapped[int | None]
    date: Mapped[date]
    title: Mapped[str] = mapped_column(String(200))
    quote: Mapped[str] = mapped_column(String(2000), default="")
    area: Mapped[str] = mapped_column(String(60))
    follow_up: Mapped[str] = mapped_column(String(7), default="none")
    due: Mapped[date | None]
    note: Mapped[str] = mapped_column(String(500), default="")
    ai: Mapped[bool | None]  # as for results
    created_at: Mapped[datetime] = mapped_column(default=now)


class ReadingFile(Base):
    """An imported table with blood pressure readings. The file itself is not kept."""

    __tablename__ = "reading_files"
    __table_args__ = (Index("ix_reading_files_person_id", "person_id"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    person_id: Mapped[str] = _person_id()
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(default=now)
    created_by: Mapped[str] = mapped_column(String(60))


class BloodPressure(Base):
    """One reading at home: blood pressure in mmHg, pulse in beats per minute."""

    __tablename__ = "readings"
    __table_args__ = (
        Index("ix_readings_person_id", "person_id", "day"),
        Index("ix_readings_file_id", "file_id"),
        # Without a time, two equal readings of one day can both be real.
        Index("uq_readings_once", "person_id", "day", "time", "systolic", "diastolic", "pulse",
              unique=True, sqlite_where=text("time IS NOT NULL")),
        CheckConstraint("systolic > diastolic", name="ck_readings_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[str] = _person_id()
    # Manual entries have no file. Imported readings can occur in several files.
    file_id: Mapped[str | None] = mapped_column(
        ForeignKey("reading_files.id", ondelete="CASCADE"))
    day: Mapped[date]
    time: Mapped[str | None] = mapped_column(String(5))  # 07:30, as the device showed it
    part: Mapped[str] = mapped_column(String(7), default="")  # morning, evening, without a time
    systolic: Mapped[int]
    diastolic: Mapped[int]
    pulse: Mapped[int | None]
    irregular: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str] = mapped_column(String(200), default="")
    # Deleted by a person. It is kept until its file is removed, so that the next import
    # does not bring it back.
    removed: Mapped[bool] = mapped_column(default=False, server_default=false())


class ReadingSource(Base):
    """Another imported file that holds the same reading."""

    __tablename__ = "reading_sources"
    __table_args__ = (Index("ix_reading_sources_file_id", "file_id"),)

    reading_id: Mapped[int] = mapped_column(
        ForeignKey("readings.id", ondelete="CASCADE"), primary_key=True)
    file_id: Mapped[str] = mapped_column(
        ForeignKey("reading_files.id", ondelete="CASCADE"), primary_key=True)


class GlucoseFile(Base):
    """An imported table with home blood glucose readings."""

    __tablename__ = "glucose_files"
    __table_args__ = (Index("ix_glucose_files_person_id", "person_id"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    person_id: Mapped[str] = _person_id()
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(default=now)
    created_by: Mapped[str] = mapped_column(String(60))


class GlucoseReading(Base):
    """One home meter reading, with its measurement context and original unit."""

    __tablename__ = "glucose_readings"
    __table_args__ = (
        Index("ix_glucose_readings_person_id", "person_id", "day"),
        Index("ix_glucose_readings_file_id", "file_id"),
        CheckConstraint("context IN ('fasting', 'before_meal', 'after_meal', 'bedtime', 'random')",
                        name="ck_glucose_readings_context"),
        CheckConstraint("value > 0", name="ck_glucose_readings_value"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[str] = _person_id()
    # Manual entries have no file. Imported readings can occur in several files.
    file_id: Mapped[str | None] = mapped_column(
        ForeignKey("glucose_files.id", ondelete="CASCADE"))
    day: Mapped[date]
    time: Mapped[str | None] = mapped_column(String(5))
    context: Mapped[str] = mapped_column(String(20))
    value: Mapped[float]
    unit: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(String(200), default="")
    removed: Mapped[bool] = mapped_column(default=False, server_default=false())


class GlucoseSource(Base):
    """Another imported file that holds the same glucose reading."""

    __tablename__ = "glucose_sources"
    __table_args__ = (Index("ix_glucose_sources_file_id", "file_id"),)

    reading_id: Mapped[int] = mapped_column(
        ForeignKey("glucose_readings.id", ondelete="CASCADE"), primary_key=True)
    file_id: Mapped[str] = mapped_column(
        ForeignKey("glucose_files.id", ondelete="CASCADE"), primary_key=True)


class WeightFile(Base):
    """An imported table with home weight readings."""

    __tablename__ = "weight_files"
    __table_args__ = (Index("ix_weight_files_person_id", "person_id"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    person_id: Mapped[str] = _person_id()
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(default=now)
    created_by: Mapped[str] = mapped_column(String(60))


class WeightReading(Base):
    """One home scale reading, in the original unit."""

    __tablename__ = "weight_readings"
    __table_args__ = (
        Index("ix_weight_readings_person_id", "person_id", "day"),
        Index("ix_weight_readings_file_id", "file_id"),
        CheckConstraint("value > 0", name="ck_weight_readings_value"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[str] = _person_id()
    # Manual entries have no file. Imported readings can occur in several files.
    file_id: Mapped[str | None] = mapped_column(
        ForeignKey("weight_files.id", ondelete="CASCADE"))
    day: Mapped[date]
    time: Mapped[str | None] = mapped_column(String(5))
    value: Mapped[float]
    unit: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(String(200), default="")
    removed: Mapped[bool] = mapped_column(default=False, server_default=false())


class WeightSource(Base):
    """Another imported file that holds the same weight reading."""

    __tablename__ = "weight_sources"
    __table_args__ = (Index("ix_weight_sources_file_id", "file_id"),)

    reading_id: Mapped[int] = mapped_column(
        ForeignKey("weight_readings.id", ondelete="CASCADE"), primary_key=True)
    file_id: Mapped[str] = mapped_column(
        ForeignKey("weight_files.id", ondelete="CASCADE"), primary_key=True)


class Medication(Base):
    """Something that a person takes or took. What was taken when stands in its steps."""

    __tablename__ = "medications"
    __table_args__ = (Index("ix_medications_person_id", "person_id"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    person_id: Mapped[str] = _person_id()
    name: Mapped[str] = mapped_column(String(100))
    substance: Mapped[str] = mapped_column(String(100), default="")  # the active ingredient
    created_at: Mapped[datetime] = mapped_column(default=now)


class MedicationStep(Base):
    """The dose from one day on, until the next step. The amount 0 ends the medication."""

    __tablename__ = "medication_steps"
    __table_args__ = (
        UniqueConstraint("medication_id", "day", name="uq_medication_steps_day"),
        CheckConstraint("precision IN ('day', 'month', 'year')",
                        name="ck_medication_steps_precision"),
        CheckConstraint("amount >= 0", name="ck_medication_steps_amount"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    medication_id: Mapped[str] = mapped_column(ForeignKey("medications.id", ondelete="CASCADE"))
    # If only the month or the year is known, the first day of it.
    day: Mapped[date]
    precision: Mapped[str] = mapped_column(String(5), default="day")
    amount: Mapped[float | None]  # None: not known
    unit: Mapped[str | None] = mapped_column(String(20))
    frequency: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(300), default="")


class Change(Base):
    """What was changed by hand, so that it can be undone."""

    __tablename__ = "changes"
    __table_args__ = (Index("ix_changes_person_id", "person_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[str] = _person_id()
    kind: Mapped[str] = mapped_column(String(7))  # result, finding, range
    item_id: Mapped[str] = mapped_column(String(60))
    before: Mapped[dict | None]  # None: it was added
    after: Mapped[dict | None]  # None: it was deleted
    at: Mapped[datetime] = mapped_column(default=now)
    by: Mapped[str] = mapped_column(String(60))
    undone: Mapped[bool] = mapped_column(default=False)


class PersonalRange(Base):
    """A range that a doctor set for this one person."""

    __tablename__ = "personal_ranges"

    person_id: Mapped[str] = _person_id(primary_key=True)
    marker_id: Mapped[str] = mapped_column(String(60), primary_key=True)
    low: Mapped[float | None]
    high: Mapped[float | None]
    unit: Mapped[str | None] = mapped_column(String(40))
    expected: Mapped[list | None]
    highest_titer: Mapped[int | None]
    printed: Mapped[str] = mapped_column(String(100))
    note: Mapped[str] = mapped_column(String(500), default="")


class RiskMark(Base):
    """A risk that was discussed with a doctor."""

    __tablename__ = "risk_marks"

    person_id: Mapped[str] = _person_id(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    date: Mapped[date]
    note: Mapped[str] = mapped_column(String(500), default="")
    by: Mapped[str] = mapped_column(String(60))


class Dismissal(Base):
    """A suggestion of the data check that somebody declined."""

    __tablename__ = "dismissals"

    person_id: Mapped[str] = _person_id(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)


class Task(Base):
    """Long work for the background worker."""

    __tablename__ = "tasks"
    __table_args__ = (Index("ix_tasks_state", "state"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(12))
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    person_id: Mapped[str | None] = _person_id()
    report_id: Mapped[str | None] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    payload: Mapped[dict]
    state: Mapped[str] = mapped_column(String(8), default="waiting")
    # waiting, running, no_model, done, failed, stopped
    priority: Mapped[int] = mapped_column(default=5)  # smaller comes first
    done: Mapped[int] = mapped_column(default=0)
    total: Mapped[int | None]
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(String(40))
    outcome: Mapped[dict | None]
    stop: Mapped[bool] = mapped_column(default=False)
    next_try_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class Setting(Base):
    """Settings of the whole server, such as the language model."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[dict]


class WrittenText(Base):
    """A text by the language model. Without a person it is shared by everyone."""

    __tablename__ = "texts"
    __table_args__ = (Index("ix_texts_lookup", "person_id", "kind", "key", "language"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    person_id: Mapped[str | None] = _person_id()
    kind: Mapped[str] = mapped_column(String(12))
    # explanation, interpretation, area, overall, risk, holistic
    key: Mapped[str] = mapped_column(String(80))
    language: Mapped[str] = mapped_column(String(2))
    content: Mapped[dict]
    # A checksum of everything the model was given. Another one now: outdated.
    basis: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(default=now)


class Conversation(Base):
    """Belongs to the account that wrote it. Nobody else can read it."""

    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_account_id", "account_id", "person_id"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    person_id: Mapped[str] = _person_id()
    title: Mapped[str] = mapped_column(String(120))
    areas: Mapped[list]  # empty: all results
    # Where it began, if at a risk or the holistic analysis, and what stood there. See topic.py.
    topic: Mapped[dict | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_id", "conversation_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(9))  # user, assistant
    text: Mapped[str] = mapped_column(Text, default="")
    sources: Mapped[list | None]  # results behind the answer
    # Changes that the assistant offers, and what became of them. See suggest.py.
    suggestions: Mapped[list | None]
    # How many earlier questions and answers had no room when this answer was written.
    forgotten: Mapped[dict | None]
    task_id: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(default=now)
