"""initial schema (all entities created via Base.metadata in env.py)"""
from alembic import op
import sqlalchemy as sa
from app.core.database import Base
from app.models import __all_models__  # noqa

revision = "0001"
down_revision = None

def upgrade():
    Base.metadata.create_all(op.get_bind())

def downgrade():
    Base.metadata.drop_all(op.get_bind())
