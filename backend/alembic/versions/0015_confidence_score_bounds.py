"""Add CHECK constraints for confidence score bounds on document_confidence_results.

Revision ID: 0015_confidence_score_bounds
Revises: 0014_doc_confidence_results
Create Date: 2026-12-31
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0015_confidence_score_bounds"
down_revision: str | None = "0014_doc_confidence_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "document_confidence_results"
_CONSTRAINTS: tuple[tuple[str, str], ...] = (
    (
        "ck_document_confidence_results_mean_field_score_range",
        "mean_field_score IS NULL OR (mean_field_score >= 0.0000 AND mean_field_score <= 1.0000)",
    ),
    (
        "ck_document_confidence_results_min_field_score_range",
        "min_field_score IS NULL OR (min_field_score >= 0.0000 AND min_field_score <= 1.0000)",
    ),
    (
        "ck_document_confidence_results_required_min_score_range",
        "required_min_score IS NULL OR "
        "(required_min_score >= 0.0000 AND required_min_score <= 1.0000)",
    ),
)


def upgrade() -> None:
    for name, condition in _CONSTRAINTS:
        op.create_check_constraint(op.f(name), _TABLE, condition)


def downgrade() -> None:
    for name, _ in reversed(_CONSTRAINTS):
        op.drop_constraint(op.f(name), _TABLE, type_="check")
