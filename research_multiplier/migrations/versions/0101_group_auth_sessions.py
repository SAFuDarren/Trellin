"""Self-hosted group accounts, email-code & OIDC sign-in, invitations, and revocable sessions (#450)."""

from pathlib import Path

from alembic import op


revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / "sql" / "group_auth_sessions.sql"
    cursor = op.get_bind().connection.cursor()
    try:
        cursor.execute(source.read_text(encoding="utf-8"))
    finally:
        cursor.close()


def downgrade():
    raise NotImplementedError("Restore a backup to return to the previous schema.")
