"""installations.last_seen: quando un check ha confermato l'ultima volta il dato

Il check gira a intervalli (per esempio ogni 6 ore): anche se la versione non cambia, la data si aggiorna, così nella
panoramica si vede che il dato è fresco. Vuoto per le righe inserite a mano e per quelle mai viste da un check.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('installations', sa.Column('last_seen', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('installations', 'last_seen')
