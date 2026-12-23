"""day04_08_agent_memory

Revision ID: 2ec985e4a4ac
Revises: d04060000001
Create Date: 2026-12-23 21:06:40.944956

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '2ec985e4a4ac'
down_revision: Union[str, Sequence[str], None] = 'd04060000001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
