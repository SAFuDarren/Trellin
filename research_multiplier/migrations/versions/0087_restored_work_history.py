"""Preserve verified archive ancestry for read-only Work history."""

from pathlib import Path

from alembic import op


revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "restored_work_history.sql"
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(source.read_text(encoding="utf-8"))


def downgrade():
    raise NotImplementedError("Restore a backup to preserve archived workspace history.")
