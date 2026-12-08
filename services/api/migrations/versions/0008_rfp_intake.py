"""Add PHI-minimized RFP intake ticket and workstream tables.

Revision ID: 0008_rfp_intake
Revises: 0007_task_dead_letters
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0008_rfp_intake"
down_revision: Union[str, Sequence[str], None] = "0007_task_dead_letters"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rfp_tickets",
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rfp_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("raw_pdf_path", sa.Text(), nullable=False),
        sa.Column("created_by_uuid", postgresql.UUID(
            as_uuid=True), nullable=False),
        sa.Column("reason_code", sa.Text(), nullable=True),
        sa.Column("phi_detected", sa.Boolean(), nullable=False),
        sa.Column("compliance_review_required", sa.Boolean(), nullable=False),
        sa.Column("handoff_summary", sa.Text(), nullable=True),
        sa.Column("handoff_payload", postgresql.JSONB(astext_type=sa.Text()),
                  nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('analyzing', 'discarded', 'intake_complete')",
            name="ck_rfp_tickets_status",
        ),
        sa.CheckConstraint(
            "reason_code IS NULL OR reason_code IN "
            "('not_rfp', 'phi_detected', 'processing_failed')",
            name="ck_rfp_tickets_reason_code",
        ),
        sa.PrimaryKeyConstraint("ticket_id"),
        sa.UniqueConstraint("rfp_id", name="uq_rfp_tickets_rfp_id"),
    )
    op.create_index("ix_rfp_tickets_status_created", "rfp_tickets",
                    ["status", "created_at"])
    op.create_index("ix_rfp_tickets_created_by_uuid", "rfp_tickets",
                    ["created_by_uuid"])
    op.create_index("ix_rfp_tickets_created_at", "rfp_tickets", ["created_at"])

    op.create_table(
        "rfp_metadata",
        sa.Column("rfp_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_name", sa.Text(), nullable=True),
        sa.Column("client_country", sa.Text(), nullable=True),
        sa.Column("program_type", sa.Text(), nullable=True),
        sa.Column("covered_population", sa.Integer(), nullable=True),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("deadline_text", sa.Text(), nullable=True),
        sa.Column("budget_range", sa.Text(), nullable=True),
        sa.Column("currency", sa.Text(), nullable=True),
        sa.Column("departments_needed", postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False),
        sa.Column("readability_metrics", postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False),
        sa.CheckConstraint(
            "client_country IS NULL OR client_country IN ('US', 'UK')",
            name="ck_rfp_metadata_client_country",
        ),
        sa.CheckConstraint(
            "currency IS NULL OR currency IN ('USD', 'GBP')",
            name="ck_rfp_metadata_currency",
        ),
        sa.CheckConstraint(
            "covered_population IS NULL OR covered_population >= 0",
            name="ck_rfp_metadata_covered_population",
        ),
        sa.ForeignKeyConstraint(["ticket_id"], ["rfp_tickets.ticket_id"],
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("rfp_id"),
        sa.UniqueConstraint("ticket_id", name="uq_rfp_metadata_ticket_id"),
    )
    op.create_table(
        "rfp_department_sections",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", sa.Text(), nullable=False),
        sa.Column("owner_name", sa.Text(), nullable=False),
        sa.Column("key_aspects", postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False),
        sa.Column("open_questions", postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False),
        sa.CheckConstraint(
            "department_id IN ('revenue', 'clinical', 'compliance')",
            name="ck_rfp_department_sections_department",
        ),
        sa.ForeignKeyConstraint(["ticket_id"], ["rfp_tickets.ticket_id"],
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ticket_id", "department_id",
                            name="uq_rfp_department_sections_ticket_department"),
    )
    op.create_index("ix_rfp_department_sections_ticket_id",
                    "rfp_department_sections", ["ticket_id"])


def downgrade() -> None:
    raise RuntimeError(
        "Downgrading RFP intake tables would discard submitted ticket data; "
        "use a reviewed forward migration.")
