"""Record a researcher's decision about an exact reviewed Work placement."""

from pathlib import Path

from alembic import op


revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "work_result_placement.sql"
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(source.read_text(encoding="utf-8"))


def downgrade():
    raise NotImplementedError("Restore a backup to return to the previous schema.")
