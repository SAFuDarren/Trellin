"""Record reviewable bottleneck evaluation cases and approvals for paired shadow evals (#80)."""

from pathlib import Path

from alembic import op


revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "bottleneck_shadow_evals.sql"
    cursor = op.get_bind().connection.cursor()
    try:
        cursor.execute(source.read_text(encoding="utf-8"))
    finally:
        cursor.close()


def downgrade():
    raise NotImplementedError("Restore a backup to return to the previous schema.")
