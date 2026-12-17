"""Phase 9: lease fencing epoch + YouTube lifecycle columns."""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"

def upgrade():
    op.add_column("streaming_workers", sa.Column("lease_epoch", sa.Integer(), nullable=True, server_default="0"))
    op.add_column("streams", sa.Column("yt_status", sa.String(), nullable=True, server_default=""))
    op.add_column("streams", sa.Column("yt_broadcast_id", sa.String(), nullable=True, server_default=""))

def downgrade():
    op.drop_column("streams", "yt_broadcast_id")
    op.drop_column("streams", "yt_status")
    op.drop_column("streaming_workers", "lease_epoch")
