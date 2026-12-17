"""Phase 9 multi-stream autoscaling: cloud servers, placement, scale requests, benchmarks."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"

def _has_table(t):
    return sa.inspect(op.get_bind()).has_table(t)

def _cols(t):
    if not _has_table(t): return set()
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(t)}

def _add(table, col):
    if col.name not in _cols(table):
        op.add_column(table, col)

def _has_index(name):
    insp = sa.inspect(op.get_bind())
    for t in insp.get_table_names():
        if any(ix["name"] == name for ix in insp.get_indexes(t)): return True
    return False

def upgrade():
    # Object-level idempotent (Phase 2 hardening): a mid-era DB may already have
    # cloud_servers (created by a later create_all) while still missing the
    # streams/workers columns — an early return here would skip those columns.
    if not _has_table("cloud_servers"):
        op.create_table("cloud_servers",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String()),
        sa.Column("host_id", sa.String(), nullable=False, unique=True),
        sa.Column("provider", sa.String(), server_default="local"),
        sa.Column("provider_server_id", sa.String(), server_default=""),
        sa.Column("instance_type", sa.String(), server_default=""),
        sa.Column("status", sa.String(), server_default="REGISTERING"),
        sa.Column("draining", sa.Boolean(), server_default="0"),
        sa.Column("vcpu", sa.Float(), server_default="0"),
        sa.Column("ram_gb", sa.Float(), server_default="0"),
        sa.Column("disk_gb", sa.Float(), server_default="0"),
        sa.Column("disk_mbps", sa.Float(), server_default="0"),
        sa.Column("network_egress_mbps", sa.Float(), server_default="0"),
        sa.Column("monthly_egress_budget_gb", sa.Float(), server_default="0"),
        sa.Column("max_worker_slots", sa.Integer(), server_default="0"),
        sa.Column("cpu_util_pct", sa.Float(), server_default="0"),
        sa.Column("ram_util_pct", sa.Float(), server_default="0"),
        sa.Column("ffmpeg_process_count", sa.Integer(), server_default="0"),
        sa.Column("monthly_cost_usd", sa.Float(), server_default="0"),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    if not _has_index("ix_cloud_servers_status"):
        op.create_index("ix_cloud_servers_status", "cloud_servers", ["status"])
    if not _has_index("ix_cloud_servers_last_heartbeat_at"):
        op.create_index("ix_cloud_servers_last_heartbeat_at", "cloud_servers", ["last_heartbeat_at"])
    _add("streams", sa.Column("assigned_server_id", sa.String(), nullable=True))
    _add("streams", sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True))
    _add("streams", sa.Column("placement_reason", sa.Text(), nullable=True, server_default=""))
    _add("streams", sa.Column("reserved_cpu_cores", sa.Float(), nullable=True, server_default="0"))
    _add("streams", sa.Column("reserved_ram_gb", sa.Float(), nullable=True, server_default="0"))
    _add("streams", sa.Column("reserved_egress_kbps", sa.Float(), nullable=True, server_default="0"))
    _add("streaming_workers", sa.Column("server_id", sa.String(), nullable=True))
    if not _has_table("scale_requests"):
        op.create_table("scale_requests",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("status", sa.String(), server_default="PENDING_APPROVAL"),
        sa.Column("reason", sa.Text(), server_default=""),
        sa.Column("instance_type", sa.String(), server_default="cpx41"),
        sa.Column("estimated_monthly_usd", sa.Float(), server_default="0"),
        sa.Column("requested_by", sa.String(), server_default="system"),
        sa.Column("decided_by", sa.String(), server_default=""),
        sa.Column("provider_server_id", sa.String(), server_default=""),
        sa.Column("cloud_server_id", sa.String(), server_default=""),
        sa.Column("error", sa.Text(), server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    if not _has_index("ix_scale_requests_status"):
        op.create_index("ix_scale_requests_status", "scale_requests", ["status"])
    if not _has_table("benchmark_results"):
        op.create_table("benchmark_results",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("profile", sa.String(), server_default=""),
        sa.Column("streams_count", sa.Integer(), server_default="0"),
        sa.Column("cpu_pct", sa.Float(), server_default="0"),
        sa.Column("ram_mb", sa.Float(), server_default="0"),
        sa.Column("avg_bitrate_kbps", sa.Float(), server_default="0"),
        sa.Column("network_out_mbps", sa.Float(), server_default="0"),
        sa.Column("dropped_frames", sa.Integer(), server_default="0"),
        sa.Column("frames", sa.Integer(), server_default="0"),
        sa.Column("duration_seconds", sa.Float(), server_default="0"),
        sa.Column("host", sa.String(), server_default=""),
        sa.Column("notes", sa.Text(), server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )

def downgrade():
    if not _has_table("cloud_servers"):
        return
    op.drop_table("benchmark_results")
    op.drop_table("scale_requests")
    # batch mode: sqlite cannot DROP COLUMN that participates in an FK definition
    op.execute("DROP INDEX IF EXISTS ix_streaming_workers_server_id")
    with op.batch_alter_table("streaming_workers") as b:
        if "server_id" in _cols("streaming_workers"): b.drop_column("server_id")
    op.execute("DROP INDEX IF EXISTS ix_streams_queued_at")
    op.execute("DROP INDEX IF EXISTS ix_streams_assigned_server_id")
    with op.batch_alter_table("streams") as b:
        for c in ["reserved_egress_kbps", "reserved_ram_gb", "reserved_cpu_cores", "placement_reason", "queued_at", "assigned_server_id"]:
            if c in _cols("streams"): b.drop_column(c)
    op.drop_table("cloud_servers")
