"""Persist authorized execute-and-review runs and their exact Agent Work attempts."""

from pathlib import Path

from alembic import op


revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "squad_runs.sql"
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(source.read_text(encoding="utf-8"))


def downgrade():
    raise NotImplementedError("Restore a backup to preserve authorized Squad runs.")
