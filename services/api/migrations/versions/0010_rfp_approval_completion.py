"""Add durable Part 3 approvals, checkpoint namespaces, traces and final document.

Revision ID: 0010_rfp_approval_completion
Revises: 0009_rfp_response_generation
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0010_rfp_approval_completion"
down_revision: Union[str, Sequence[str], None] = "0009_rfp_response_generation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_rfp_tickets_status", "rfp_tickets", type_="check")
    op.create_check_constraint(
        "ck_rfp_tickets_status", "rfp_tickets",
        "status IN ('analyzing', 'discarded', 'intake_complete', 'drafting', "
        "'under_evaluation', 'needs_human_review', 'waiting_for_approval', 'done')",
    )
    op.add_column("rfp_department_sections", sa.Column(
        "approval_status", sa.Text(), nullable=False, server_default="pending"))
    op.add_column("rfp_department_sections", sa.Column(
        "approver", sa.Text(), nullable=True))
    op.add_column("rfp_department_sections", sa.Column(
        "approved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("rfp_department_sections", sa.Column(
        "approval_feedback", sa.Text(), nullable=True))

    op.create_table(
        "rfp_department_checkpoints",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), sa.ForeignKey(
            "rfp_tickets.ticket_id", ondelete="CASCADE"), nullable=False),
        sa.Column("department_id", sa.Text(), nullable=False),
        sa.Column("thread_id", sa.Text(), nullable=False, unique=True),
        sa.Column("checkpoint_status", sa.Text(), nullable=False),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "department_id IN ('revenue', 'clinical', 'compliance')",
            name="ck_rfp_checkpoint_department"),
        sa.UniqueConstraint("ticket_id", "department_id",
                            name="uq_rfp_checkpoint_ticket_department"),
    )
    op.create_index("ix_rfp_department_checkpoints_ticket_id",
                    "rfp_department_checkpoints", ["ticket_id"])
    op.create_table(
        "rfp_workflow_traces",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), sa.ForeignKey(
            "rfp_tickets.ticket_id", ondelete="CASCADE"), nullable=False),
        sa.Column("department_id", sa.Text(), nullable=True),
        sa.Column("agent", sa.Text(), nullable=False),
        sa.Column("input_summary", postgresql.JSONB(
            astext_type=sa.Text()), nullable=False),
        sa.Column("output_summary", postgresql.JSONB(
            astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rfp_workflow_traces_ticket_id",
                    "rfp_workflow_traces", ["ticket_id"])
    op.create_index("ix_rfp_workflow_traces_created_at",
                    "rfp_workflow_traces", ["created_at"])
    op.create_table(
        "rfp_final_documents",
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), sa.ForeignKey(
            "rfp_tickets.ticket_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("sections", postgresql.JSONB(
            astext_type=sa.Text()), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rfp_final_documents_generated_at",
                    "rfp_final_documents", ["generated_at"])


def downgrade() -> None:
    raise RuntimeError(
        "Downgrading RFP approval completion would discard decisions and artifacts; "
        "use a reviewed forward migration.")
