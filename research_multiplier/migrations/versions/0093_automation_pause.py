"""Pause and resume approved progress policies without replacing their authorization."""

from pathlib import Path

from alembic import op


revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "automation_pause.sql"
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(source.read_text(encoding="utf-8"))


def downgrade():
    raise NotImplementedError("Restore a backup to return to the previous schema.")
