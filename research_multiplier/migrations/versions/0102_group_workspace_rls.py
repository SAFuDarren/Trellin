"""Forced RLS workspace isolation, per-action permissions, and single-project DB import (#451)."""

from pathlib import Path

from alembic import op


revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "group_workspace_rls.sql"
    cursor = op.get_bind().connection.cursor()
    try:
        cursor.execute(source.read_text(encoding="utf-8"))
    finally:
        cursor.close()


def downgrade():
    raise NotImplementedError("Restore a backup to return to the previous schema.")
