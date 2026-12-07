"""Add Part 2 response-generation state to RFP tickets and sections.

Revision ID: 0009_rfp_response_generation
Revises: 0008_rfp_intake
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0009_rfp_response_generation"
down_revision: Union[str, Sequence[str], None] = "0008_rfp_intake"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_rfp_tickets_status", "rfp_tickets", type_="check")
    op.create_check_constraint(
        "ck_rfp_tickets_status",
        "rfp_tickets",
        "status IN ('analyzing', 'discarded', 'intake_complete', 'drafting', "
        "'under_evaluation', 'needs_human_review')",
    )
    op.add_column(
        "rfp_department_sections",
        sa.Column("draft_content", sa.Text(), nullable=True),
    )
    op.add_column(
        "rfp_department_sections",
        sa.Column(
            "evaluation_results",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "rfp_department_sections",
        sa.Column(
            "needs_human_review",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    raise RuntimeError(
        "Downgrading RFP response generation would discard submitted drafts; "
        "use a reviewed forward migration.")
