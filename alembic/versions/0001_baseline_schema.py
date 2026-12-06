"""Baseline schema for users, applications, predictions, and audit_log.

Revision ID: 0001_baseline_schema
Revises: 
Create Date: 2026-12-04 16:35:00

NOTE FOR EXISTING DATABASES:
Do not automatically stamp an existing database with this revision.
Review the existing database schema (columns, nullability, enum values,
indexes, foreign keys, and server defaults) against this baseline first,
and take a backup before deciding whether `alembic stamp 0001_baseline_schema`
is appropriate.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0001_baseline_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("full_name", sa.String(length=100), nullable=True),
        sa.Column("email", sa.String(length=100), nullable=False),
        sa.Column("hashed_pw", sa.String(length=255), nullable=False),
        sa.Column("role", sa.Enum("admin", "analyst"), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=True),
        sa.Column("token_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )
    op.create_index("ix_users_id", "users", ["id"], unique=False)
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    op.create_table(
        "applications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("customer_ref", sa.String(length=50), nullable=False),
        sa.Column("ext_source_2", sa.Float(), nullable=True),
        sa.Column("ext_source_3", sa.Float(), nullable=True),
        sa.Column("amt_credit", sa.Float(), nullable=True),
        sa.Column("amt_annuity", sa.Float(), nullable=True),
        sa.Column("amt_income_total", sa.Float(), nullable=True),
        sa.Column("days_birth", sa.Float(), nullable=True),
        sa.Column("days_employed", sa.Float(), nullable=True),
        sa.Column("days_id_publish", sa.Float(), nullable=True),
        sa.Column("region_rating", sa.Integer(), nullable=True),
        sa.Column("cnt_fam_members", sa.Integer(), nullable=True),
        sa.Column("code_gender", sa.String(length=5), nullable=True),
        sa.Column("education_type", sa.String(length=100), nullable=True),
        sa.Column("status", sa.Enum("pending", "approved", "rejected", "review"), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_applications_customer_ref", "applications", ["customer_ref"], unique=True)
    op.create_index("ix_applications_id", "applications", ["id"], unique=False)

    op.create_table(
        "predictions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=True),
        sa.Column("default_probability", sa.Float(), nullable=False),
        sa.Column("threshold_used", sa.Float(), nullable=False),
        sa.Column("prediction", sa.SmallInteger(), nullable=False),
        sa.Column("result_text", sa.String(length=255), nullable=True),
        sa.Column("cost_at_threshold", sa.Float(), nullable=True),
        sa.Column("predicted_by", sa.Integer(), nullable=True),
        sa.Column("predicted_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["application_id"], ["applications.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["predicted_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_predictions_id", "predictions", ["id"], unique=False)

    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column(
            "action",
            sa.Enum("CREATE", "READ", "UPDATE", "DELETE", "LOGIN", "LOGOUT"),
            nullable=False,
        ),
        sa.Column("entity", sa.String(length=50), nullable=True),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("timestamp", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_log_id", "audit_log", ["id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_audit_log_id", table_name="audit_log")
    op.drop_table("audit_log")

    op.drop_index("ix_predictions_id", table_name="predictions")
    op.drop_table("predictions")

    op.drop_index("ix_applications_id", table_name="applications")
    op.drop_index("ix_applications_customer_ref", table_name="applications")
    op.drop_table("applications")

    op.drop_index("ix_users_username", table_name="users")
    op.drop_index("ix_users_id", table_name="users")
    op.drop_table("users")
