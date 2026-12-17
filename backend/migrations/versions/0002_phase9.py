"""Phase 9: lease fencing epoch + YouTube lifecycle columns. Idempotent on fresh DBs
(where 0001 create_all from current models already includes these)."""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"

def _cols(table):
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(table): return set()
    return {c["name"] for c in insp.get_columns(table)}

def upgrade():
    if "lease_epoch" not in _cols("streaming_workers"):
        op.add_column("streaming_workers", sa.Column("lease_epoch", sa.Integer(), nullable=True, server_default="0"))
    cols = _cols("streams")
    if "yt_status" not in cols:
        op.add_column("streams", sa.Column("yt_status", sa.String(), nullable=True, server_default=""))
    if "yt_broadcast_id" not in cols:
        op.add_column("streams", sa.Column("yt_broadcast_id", sa.String(), nullable=True, server_default=""))

def downgrade():
    if "lease_epoch" in _cols("streaming_workers"):
        op.drop_column("streaming_workers", "lease_epoch")
    cols = _cols("streams")
    if "yt_broadcast_id" in cols: op.drop_column("streams", "yt_broadcast_id")
    if "yt_status" in cols: op.drop_column("streams", "yt_status")
