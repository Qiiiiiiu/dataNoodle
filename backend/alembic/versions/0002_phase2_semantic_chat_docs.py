"""phase 2 semantic index, documents, and query audit tables

Revision ID: 0002_phase2_semantic
Revises: 0001_phase1_init
Create Date: 2026-12-20 00:35:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_phase2_semantic"
down_revision: str | Sequence[str] | None = "0001_phase1_init"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "semantic_models",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("source_schema", sa.String(length=128), nullable=False),
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("spec_json", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("broken_reason", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index("ix_semantic_models_name", "semantic_models", ["name"], unique=True)
    op.create_index("ix_semantic_models_source_table", "semantic_models", ["source_table"])

    op.create_table(
        "semantic_fields",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("model_id", sa.Integer(), nullable=False),
        sa.Column("field_type", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("data_type", sa.String(length=32), nullable=False),
        sa.Column("expr", sa.Text(), nullable=False),
        sa.Column("filters_json", sa.JSON(), nullable=False),
        sa.Column("synonyms_json", sa.JSON(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("is_certified", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["model_id"], ["semantic_models.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("model_id", "field_type", "name", name="uq_semantic_model_field"),
    )
    op.create_index("ix_semantic_fields_model_id", "semantic_fields", ["model_id"])
    op.create_index("ix_semantic_fields_name", "semantic_fields", ["name"])

    op.create_table(
        "term_dictionary",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("term", sa.String(length=256), nullable=False),
        sa.Column("normalized_term", sa.String(length=256), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("target_model", sa.String(length=128), nullable=False),
        sa.Column("target_field", sa.String(length=128), nullable=False),
        sa.Column("canonical_value", sa.String(length=256), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "normalized_term",
            "source",
            "target_model",
            "target_field",
            "canonical_value",
            name="uq_term_entry",
        ),
    )
    op.create_index("ix_term_dictionary_normalized_term", "term_dictionary", ["normalized_term"])
    op.create_index("ix_term_dictionary_target_model", "term_dictionary", ["target_model"])

    op.create_table(
        "asset_embeddings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("asset_key", sa.String(length=256), nullable=False),
        sa.Column("asset_type", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("field_name", sa.String(length=128), nullable=True),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("embedding_json", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("asset_key"),
    )
    op.create_index("ix_asset_embeddings_asset_key", "asset_embeddings", ["asset_key"], unique=True)
    op.create_index("ix_asset_embeddings_model_name", "asset_embeddings", ["model_name"])

    op.create_table(
        "metric_documents",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("doc_key", sa.String(length=256), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("doc_type", sa.String(length=32), nullable=False),
        sa.Column("source_sql", sa.Text(), nullable=True),
        sa.Column("target_table", sa.String(length=128), nullable=True),
        sa.Column("ast_summary_json", sa.JSON(), nullable=False),
        sa.Column("markdown_content", sa.Text(), nullable=False),
        sa.Column("previous_markdown", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("doc_key"),
    )
    op.create_index("ix_metric_documents_doc_key", "metric_documents", ["doc_key"], unique=True)

    op.create_table(
        "query_audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("user_role", sa.String(length=64), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("trust_status", sa.String(length=16), nullable=False),
        sa.Column("intent_json", sa.JSON(), nullable=False),
        sa.Column("compiled_sql", sa.Text(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("elapsed_ms", sa.Float(), nullable=False),
        sa.Column("cache_hit", sa.Boolean(), nullable=False),
        sa.Column("feedback", sa.String(length=16), nullable=True),
        sa.Column("feedback_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_query_audit_logs_session_id", "query_audit_logs", ["session_id"])


def downgrade() -> None:
    op.drop_table("query_audit_logs")
    op.drop_table("metric_documents")
    op.drop_table("asset_embeddings")
    op.drop_table("term_dictionary")
    op.drop_table("semantic_fields")
    op.drop_table("semantic_models")
