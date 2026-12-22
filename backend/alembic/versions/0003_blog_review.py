"""blog review: awaiting_review status + draft column

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-22

- `draft` (JSON, nullable): the editable BlogDraft (title, intro, sections, conclusion).
  content_md is always assembled from it, so edits never parse Markdown back.
- `status` gains "awaiting_review": the blog is written and waits for the author's review.

`status` is a VARCHAR + named CHECK constraint (not a native enum), so adding a value means
swapping the constraint. batch_alter_table makes this work on SQLite too (it rebuilds the
table there; on Postgres it runs plain ALTER statements).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Name from the models' naming convention: ck_<table>_<enum name>.
STATUS_CHECK = "ck_blogs_blog_status"
OLD_STATUSES = ("researching", "awaiting_approval", "writing", "evaluating", "done", "failed")
NEW_STATUSES = (*OLD_STATUSES[:3], "awaiting_review", *OLD_STATUSES[3:])


def _status_check(values: Sequence[str]) -> str:
    return "status IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    with op.batch_alter_table("blogs") as batch:
        batch.add_column(sa.Column("draft", sa.JSON(none_as_null=True), nullable=True))
        batch.drop_constraint(op.f(STATUS_CHECK), type_="check")
        batch.create_check_constraint(op.f(STATUS_CHECK), _status_check(NEW_STATUSES))


def downgrade() -> None:
    # Rows in the new status would break the old constraint: mark them failed first.
    op.execute(
        sa.text(
            "UPDATE blogs SET status = 'failed', "
            "error = 'Downgraded: the review step no longer exists.' "
            "WHERE status = 'awaiting_review'"
        )
    )
    with op.batch_alter_table("blogs") as batch:
        batch.drop_constraint(op.f(STATUS_CHECK), type_="check")
        batch.create_check_constraint(op.f(STATUS_CHECK), _status_check(OLD_STATUSES))
        batch.drop_column("draft")
