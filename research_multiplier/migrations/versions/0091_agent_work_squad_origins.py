"""Resolve private Agent Work ownership through authorized Squad steps."""

from pathlib import Path

from alembic import op


revision = "0091"
down_revision = "0090"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "agent_work_squad_origins.sql"
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(source.read_text(encoding="utf-8"))


def downgrade():
    raise NotImplementedError("Restore a backup to return to the previous schema.")
