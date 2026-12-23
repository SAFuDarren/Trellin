"""Record reproducible computation archives, exact checker links, and staleness tracking (#78)."""

from pathlib import Path

from alembic import op


revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "computation_records.sql"
    cursor = op.get_bind().connection.cursor()
    try:
        cursor.execute(source.read_text(encoding="utf-8"))
    finally:
        cursor.close()


def downgrade():
    raise NotImplementedError("Restore a backup to return to the previous schema.")
