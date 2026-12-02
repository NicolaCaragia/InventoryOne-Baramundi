"""token dei clienti per il collector

- clients.collector_token e clients.token_created_at: il token con cui il satellite del cliente invia alla VM
  collector. Lo crea InventoryOne quando un amministratore crea il cliente (o chiede un token nuovo).
- vista collector_clients (solo PostgreSQL): codice, nome e token dei clienti attivi che hanno un token. È l'unica
  cosa che l'utente del collector (inventoryone_collector) può leggere: la VM collector ne fa i webhook dei clienti.

I clienti già esistenti restano senza token: per tenere quello che hanno già sulla VM collector si importa con
    python -m app.cli client-token CODICE --import
(vedi il README di InventoryOne, «Token dei clienti»).

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

VIEW = """
CREATE OR REPLACE VIEW collector_clients AS
    SELECT code, name, collector_token AS token
    FROM clients
    WHERE status = 'attivo' AND collector_token <> ''
"""


def upgrade() -> None:
    op.add_column('clients', sa.Column('collector_token', sa.String(64), nullable=False, server_default=''))
    op.add_column('clients', sa.Column('token_created_at', sa.DateTime(timezone=True), nullable=True))
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(VIEW)
        # l'utente del collector legge solo questa vista (se esiste già; altrimenti lo fa collector-reports.sql)
        op.execute("""
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'inventoryone_collector') THEN
                    GRANT SELECT ON collector_clients TO inventoryone_collector;
                END IF;
            END $$""")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP VIEW IF EXISTS collector_clients")
    op.drop_column('clients', 'token_created_at')
    op.drop_column('clients', 'collector_token')
