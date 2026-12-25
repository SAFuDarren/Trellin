"""Verification-gated multi-route task dispatch, leases, admission, and blockers (#365)."""

from pathlib import Path

from alembic import op


revision = "0100"
down_revision = "0099"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "verification_gated_dispatch.sql"
    cursor = op.get_bind().connection.cursor()
    try:
        cursor.execute(source.read_text(encoding="utf-8"))
    finally:
        cursor.close()


def downgrade():
    raise NotImplementedError("Restore a backup to return to the previous schema.")
