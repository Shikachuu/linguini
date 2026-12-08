"""household memories

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07 10:30:40.536156
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op

import linguini.db
from linguini.memory.allergens import canonical_allergens

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "household_memories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "allergy",
                "intolerance",
                "diet",
                "like",
                "dislike",
                "equipment",
                "note",
                name="memorykind",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("person", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("person_normalized", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("value", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("value_normalized", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("allergen", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("detail", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column(
            "source",
            sa.Enum("manual", "chat", "job", name="memorysource", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("created_at", linguini.db.UTCDateTime(), nullable=False),
        sa.Column("updated_at", linguini.db.UTCDateTime(), nullable=False),
        sa.Column("deleted_at", linguini.db.UTCDateTime(), nullable=True),
        sa.Column(
            "deleted_reason",
            sa.Enum("user", "merged", "superseded", name="memoryremoval", native_enum=False, length=20),
            nullable=True,
        ),
        sa.Column("superseded_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_household_memories_household_id_households")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_household_memories")),
        sa.UniqueConstraint(
            "household_id",
            "kind",
            "person_normalized",
            "value_normalized",
            name=op.f("uq_household_memories_household_id_kind_person_normalized_value_normalized"),
        ),
    )
    with op.batch_alter_table("household_memories", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_household_memories_household_id"), ["household_id"], unique=False)

    op.create_table(
        "memory_changes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("memory_id", sa.Uuid(), nullable=False),
        sa.Column(
            "action",
            sa.Enum("add", "update", "remove", "restore", name="memoryaction", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column(
            "reason",
            sa.Enum("user", "merged", "superseded", name="memoryremoval", native_enum=False, length=20),
            nullable=True,
        ),
        sa.Column(
            "source",
            sa.Enum("manual", "chat", "job", name="memorysource", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("thread_id", sa.Uuid(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("tool_call_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("created_at", linguini.db.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], name=op.f("fk_memory_changes_actor_user_id_users")),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_memory_changes_household_id_households")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_changes")),
    )
    with op.batch_alter_table("memory_changes", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_memory_changes_household_id"), ["household_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_memory_changes_memory_id"), ["memory_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_memory_changes_tool_call_id"), ["tool_call_id"], unique=False)

    op.create_table(
        "memory_operations",
        sa.Column("operation_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("fingerprint", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("existed", sa.Boolean(), nullable=False),
        sa.Column("created_at", linguini.db.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_memory_operations_household_id_households")
        ),
        sa.PrimaryKeyConstraint("operation_id", name=op.f("pk_memory_operations")),
    )
    with op.batch_alter_table("memory_operations", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_memory_operations_household_id"), ["household_id"], unique=False)

    op.create_table(
        "memory_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("memory_ids", sa.JSON(), nullable=True),
        sa.Column("question", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("created_at", linguini.db.UTCDateTime(), nullable=False),
        sa.Column("resolved_at", linguini.db.UTCDateTime(), nullable=True),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"], name=op.f("fk_memory_reviews_household_id_households")
        ),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"], name=op.f("fk_memory_reviews_resolved_by_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_reviews")),
    )
    with op.batch_alter_table("memory_reviews", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_memory_reviews_household_id"), ["household_id"], unique=False)

    with op.batch_alter_table("households", schema=None) as batch_op:
        batch_op.add_column(sa.Column("memory_version", sa.Integer(), server_default="0", nullable=False))
        batch_op.add_column(sa.Column("memories_checked_at", linguini.db.UTCDateTime(), nullable=True))
        batch_op.add_column(sa.Column("memories_attempted_at", linguini.db.UTCDateTime(), nullable=True))

    _backfill_recipe_allergens()


def _backfill_recipe_allergens() -> None:
    connection = op.get_bind()
    recipes = sa.table("recipes", sa.column("id", sa.Uuid()), sa.column("allergens", sa.JSON()))
    for recipe_id, allergens in connection.execute(sa.select(recipes.c.id, recipes.c.allergens)).all():
        canonical = canonical_allergens(allergens or [])
        if canonical != allergens:
            connection.execute(recipes.update().where(recipes.c.id == recipe_id).values(allergens=canonical))


def downgrade() -> None:
    with op.batch_alter_table("households", schema=None) as batch_op:
        batch_op.drop_column("memories_attempted_at")
        batch_op.drop_column("memories_checked_at")
        batch_op.drop_column("memory_version")

    with op.batch_alter_table("memory_reviews", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_memory_reviews_household_id"))

    op.drop_table("memory_reviews")
    with op.batch_alter_table("memory_operations", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_memory_operations_household_id"))

    op.drop_table("memory_operations")
    with op.batch_alter_table("memory_changes", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_memory_changes_tool_call_id"))
        batch_op.drop_index(batch_op.f("ix_memory_changes_memory_id"))
        batch_op.drop_index(batch_op.f("ix_memory_changes_household_id"))

    op.drop_table("memory_changes")
    with op.batch_alter_table("household_memories", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_household_memories_household_id"))

    op.drop_table("household_memories")
