"""Pydantic supplier models and SQLModel persistence tables."""

from datetime import date, datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Identity,
    Integer,
    Index,
    JSON,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field as SQLField
from sqlmodel import Relationship, SQLModel

# These tables are migration-managed operational records rather than SQLModel
# classes. Register their schema so Alembic recognizes them as application
# tables instead of proposing destructive drops during metadata comparisons.
Table(
    "job_runs",
    SQLModel.metadata,
    Column("id", Uuid(), primary_key=True,
           server_default=text("gen_random_uuid()")),
    Column("job_name", Text, nullable=False),
    Column("target_date", Date, nullable=False),
    Column("status", Text, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=True),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    Column("error_message", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False,
           server_default=text("now()")),
    CheckConstraint(
        "status IN ('pending', 'processing', 'completed', 'failed')",
        name="ck_job_runs_status",
    ),
    UniqueConstraint("job_name", "target_date",
                     name="uq_job_runs_job_name_target_date"),
    Index("ix_job_runs_job_name_target_date", "job_name", "target_date"),
)
Table(
    "task_dead_letters",
    SQLModel.metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("task_id", String(255), nullable=False, unique=True),
    Column("attempt", Integer, nullable=False),
    Column("error_message", Text, nullable=False),
    Column("failed_at", DateTime(timezone=True), nullable=False,
           server_default=text("now()")),
    CheckConstraint("attempt >= 1", name="ck_task_dead_letters_attempt"),
    Index("ix_task_dead_letters_failed_at", "failed_at"),
)

SupplierCountry = Literal["USA", "UK"]
SupplierStatus = Literal["active", "suspended"]
ComplianceAgreement = Literal["BAA", "DPA", "both"] | None

VALID_STATUSES = ["active", "suspended"]

VALID_CATEGORIES = [
    "medical_supplies",
    "laboratory_services",
    "pharmaceutical",
    "clinical_software",
    "it_infrastructure",
    "hr_and_payroll_software",
    "cleaning_and_facilities",
    "patient_communication",
    "billing_and_coding_software",
    "training_platforms",
]


class SupplierFields(BaseModel):
    """Fields shared by supplier create and response representations."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1)
    country: SupplierCountry
    categories: list[Literal[
        "medical_supplies",
        "laboratory_services",
        "pharmaceutical",
        "clinical_software",
        "it_infrastructure",
        "hr_and_payroll_software",
        "cleaning_and_facilities",
        "patient_communication",
        "billing_and_coding_software",
        "training_platforms",
    ]] = Field(min_length=1)
    monthly_rate: float = Field(gt=0)
    currency: Literal["USD", "GBP"]
    status: SupplierStatus
    compliance_agreement: ComplianceAgreement = None
    contract_renewal_date: str | None = Field(
        default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    contact_email: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def currency_matches_country(self) -> "SupplierFields":
        expected = "USD" if self.country == "USA" else "GBP"
        if self.currency != expected:
            raise ValueError(
                f"currency must be {expected} for country {self.country}")
        return self


class SupplierCreate(SupplierFields):
    """Client-supplied fields. updated_at is deliberately not accepted."""


class SupplierRateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monthly_rate: float = Field(gt=0)


class SupplierStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: SupplierStatus


class SupplierResponse(SupplierFields):
    """Stored supplier with system-managed metadata and TinyDB identifier."""

    id: int
    updated_at: datetime


class MedicalSupply(SQLModel, table=True):
    """A catalogue item; stock is derived from deliveries and consumptions."""

    __tablename__ = "medical_supplies"

    id: int | None = SQLField(default=None, primary_key=True)
    name: str
    sku: str = SQLField(index=True, unique=True)
    category: str
    unit: str
    country: str
    expiry_date: date | None = None
    deliveries: list["SupplyDelivery"] = Relationship(back_populates="supply")
    consumptions: list["SupplyConsumption"] = Relationship(
        back_populates="supply")


class SupplyDelivery(SQLModel, table=True):
    """Inbound stock movement from a vendor to one clinic."""

    __tablename__ = "supply_deliveries"

    id: int | None = SQLField(default=None, primary_key=True)
    supply_id: int = SQLField(foreign_key="medical_supplies.id", index=True)
    quantity: int
    vendor_name: str
    clinic_id: int
    created_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc), index=True)
    user_uuid: str
    supply: "MedicalSupply" = Relationship(back_populates="deliveries")


class SupplyConsumption(SQLModel, table=True):
    """Outbound stock movement recorded by clinic staff."""

    __tablename__ = "supply_consumptions"

    id: int | None = SQLField(default=None, primary_key=True)
    supply_id: int = SQLField(foreign_key="medical_supplies.id", index=True)
    quantity: int
    consumption_type: str
    clinic_id: int
    created_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc), index=True)
    user_uuid: str
    supply: "MedicalSupply" = Relationship(back_populates="consumptions")


class ManagedIncident(SQLModel, table=True):
    """Operational incident record without patient-identifying fields."""

    __tablename__ = "managed_incidents"

    id: int | None = SQLField(default=None, primary_key=True)
    title: str = SQLField(max_length=120, index=True)
    description: str
    category: str = SQLField(index=True)
    branch: str = SQLField(index=True)
    status: str = SQLField(default="open", index=True)
    origin: str = SQLField(index=True)
    is_critical: bool = SQLField(default=False, index=True)
    corrective_action: str | None = None
    created_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc), index=True)
    updated_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc))
    created_by_uuid: str | None = None
    updated_by_uuid: str | None = None
    source_key: str | None = SQLField(default=None, unique=True, index=True)


class IncidentAuditEvent(SQLModel, table=True):
    """Append-only lifecycle metadata; deliberately excludes free-text fields."""

    __tablename__ = "incident_audit_events"

    id: int | None = SQLField(default=None, primary_key=True)
    incident_id: int = SQLField(foreign_key="managed_incidents.id", index=True)
    action: str
    from_status: str | None = None
    to_status: str
    actor_uuid: str | None = None
    created_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc), index=True)


class TelemetryRecord(SQLModel, table=True):
    """Append-only operational telemetry with allowlisted properties in tags."""

    __tablename__ = "telemetry_events"
    __table_args__ = (
        Index("ix_telemetry_events_event_type", "event_type"),
        Index("ix_telemetry_events_tags", "tags", postgresql_using="gin"),
    )

    id: UUID = SQLField(default_factory=uuid4, primary_key=True)
    timestamp: datetime = SQLField(index=True)
    service: str = SQLField(sa_column=Column(
        Text, nullable=False))
    event_type: str = SQLField(sa_column=Column(
        Text, nullable=False))
    level: str = SQLField(default="info", sa_column=Column(
        Text, nullable=False, server_default="info"))
    value: float | None = SQLField(
        default=None, sa_column=Column(Numeric, nullable=True))
    message: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    tags: dict[str, object] = SQLField(
        default_factory=dict,
        sa_column=Column(
            JSON().with_variant(JSONB, "postgresql"),
            nullable=False,
            server_default=text("'{}'"),
        ),
    )


class RfpTicket(SQLModel, table=True):
    """PHI-minimized intake lifecycle; the source PDF stays outside the DB."""

    __tablename__ = "rfp_tickets"
    __table_args__ = (
        Index("ix_rfp_tickets_status_created", "status", "created_at"),
        UniqueConstraint("rfp_id", name="uq_rfp_tickets_rfp_id"),
        CheckConstraint(
            "status IN ('analyzing', 'discarded', 'intake_complete', "
            "'drafting', 'under_evaluation', 'needs_human_review', "
            "'waiting_for_approval', 'done')",
            name="ck_rfp_tickets_status",
        ),
        CheckConstraint(
            "reason_code IS NULL OR reason_code IN "
            "('not_rfp', 'phi_detected', 'processing_failed')",
            name="ck_rfp_tickets_reason_code",
        ),
    )

    ticket_id: UUID = SQLField(default_factory=uuid4, primary_key=True)
    rfp_id: UUID = SQLField(default_factory=uuid4)
    status: str = SQLField(
        default="analyzing", sa_column=Column(Text, nullable=False))
    raw_pdf_path: str = SQLField(
        sa_column=Column(Text, nullable=False))
    created_by_uuid: UUID = SQLField(index=True)
    reason_code: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    phi_detected: bool = False
    compliance_review_required: bool = False
    handoff_summary: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    handoff_payload: dict[str, Any] | None = SQLField(
        default=None,
        sa_column=Column(
            JSON().with_variant(JSONB, "postgresql"), nullable=True))
    created_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc), index=True)
    updated_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc))


class RfpMetadata(SQLModel, table=True):
    """Institutional RFP metadata; no patient-level fields are modeled."""

    __tablename__ = "rfp_metadata"
    __table_args__ = (
        UniqueConstraint("ticket_id", name="uq_rfp_metadata_ticket_id"),
        CheckConstraint(
            "client_country IS NULL OR client_country IN ('US', 'UK')",
            name="ck_rfp_metadata_client_country",
        ),
        CheckConstraint(
            "currency IS NULL OR currency IN ('USD', 'GBP')",
            name="ck_rfp_metadata_currency",
        ),
        CheckConstraint(
            "covered_population IS NULL OR covered_population >= 0",
            name="ck_rfp_metadata_covered_population",
        ),
    )

    rfp_id: UUID = SQLField(primary_key=True)
    ticket_id: UUID = SQLField(
        foreign_key="rfp_tickets.ticket_id", ondelete="CASCADE")
    client_name: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    client_country: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    program_type: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    covered_population: int | None = None
    deadline: date | None = None
    deadline_text: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    budget_range: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    currency: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    departments_needed: list[str] = SQLField(
        default_factory=list,
        sa_column=Column(
            JSON().with_variant(JSONB, "postgresql"), nullable=False))
    readability_metrics: dict[str, float | int | None] = SQLField(
        default_factory=dict,
        sa_column=Column(
            JSON().with_variant(JSONB, "postgresql"), nullable=False))


class RfpDepartmentSection(SQLModel, table=True):
    """Sales-facing department handoff produced by the intake workers."""

    __tablename__ = "rfp_department_sections"
    __table_args__ = (
        UniqueConstraint(
            "ticket_id", "department_id",
            name="uq_rfp_department_sections_ticket_department",
        ),
        CheckConstraint(
            "department_id IN ('revenue', 'clinical', 'compliance')",
            name="ck_rfp_department_sections_department",
        ),
    )

    id: UUID = SQLField(default_factory=uuid4, primary_key=True)
    ticket_id: UUID = SQLField(
        foreign_key="rfp_tickets.ticket_id", index=True, ondelete="CASCADE")
    department_id: str = SQLField(
        sa_column=Column(Text, nullable=False))
    owner_name: str = SQLField(
        sa_column=Column(Text, nullable=False))
    key_aspects: list[str] = SQLField(
        default_factory=list,
        sa_column=Column(
            JSON().with_variant(JSONB, "postgresql"), nullable=False))
    open_questions: list[str] = SQLField(
        default_factory=list,
        sa_column=Column(
            JSON().with_variant(JSONB, "postgresql"), nullable=False))
    draft_content: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    evaluation_results: dict[str, Any] | None = SQLField(
        default=None,
        sa_column=Column(JSON().with_variant(JSONB, "postgresql"), nullable=True))
    needs_human_review: bool = False
    approval_status: str = SQLField(
        default="pending", sa_column=Column(Text, nullable=False,
                                            server_default="pending"))
    approver: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    approved_at: datetime | None = SQLField(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    approval_feedback: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))


class RfpDepartmentCheckpoint(SQLModel, table=True):
    """Durable per-department pause/resume state, isolated by ticket namespace."""

    __tablename__ = "rfp_department_checkpoints"
    __table_args__ = (
        UniqueConstraint("ticket_id", "department_id",
                         name="uq_rfp_checkpoint_ticket_department"),
        CheckConstraint(
            "department_id IN ('revenue', 'clinical', 'compliance')",
            name="ck_rfp_checkpoint_department",
        ),
    )

    id: UUID = SQLField(default_factory=uuid4, primary_key=True)
    ticket_id: UUID = SQLField(
        foreign_key="rfp_tickets.ticket_id", index=True, ondelete="CASCADE")
    department_id: str = SQLField(sa_column=Column(Text, nullable=False))
    thread_id: str = SQLField(sa_column=Column(
        Text, nullable=False, unique=True))
    checkpoint_status: str = SQLField(
        default="interrupted", sa_column=Column(Text, nullable=False))
    iteration: int = SQLField(default=0)
    updated_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc))


class RfpWorkflowTrace(SQLModel, table=True):
    """Append-only safe node trace; payloads are summaries, never raw RFP text."""

    __tablename__ = "rfp_workflow_traces"
    id: UUID = SQLField(default_factory=uuid4, primary_key=True)
    ticket_id: UUID = SQLField(
        foreign_key="rfp_tickets.ticket_id", index=True, ondelete="CASCADE")
    department_id: str | None = SQLField(
        default=None, sa_column=Column(Text, nullable=True))
    agent: str = SQLField(sa_column=Column(Text, nullable=False))
    input_summary: dict[str, Any] = SQLField(
        default_factory=dict, sa_column=Column(JSON().with_variant(JSONB, "postgresql"), nullable=False))
    output_summary: dict[str, Any] = SQLField(
        default_factory=dict, sa_column=Column(JSON().with_variant(JSONB, "postgresql"), nullable=False))
    created_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc), index=True)


class RfpFinalDocument(SQLModel, table=True):
    """Completed artifact, created only after validated unanimous approval."""

    __tablename__ = "rfp_final_documents"
    ticket_id: UUID = SQLField(
        foreign_key="rfp_tickets.ticket_id", primary_key=True, ondelete="CASCADE")
    sections: list[dict[str, str]] = SQLField(
        default_factory=list,
        sa_column=Column(JSON().with_variant(JSONB, "postgresql"), nullable=False))
    currency: str = SQLField(sa_column=Column(Text, nullable=False))
    generated_at: datetime = SQLField(
        default_factory=lambda: datetime.now(timezone.utc), index=True)


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp for system-managed updates."""
    return datetime.now(timezone.utc)
