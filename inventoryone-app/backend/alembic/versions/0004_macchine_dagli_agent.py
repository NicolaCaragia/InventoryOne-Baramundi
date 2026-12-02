"""macchine dagli agent

- collector_reports: i rapporti degli agent inseriti dalla VM collector. Di solito la tabella esiste già (creata da
  inventoryone-database/sql/collector-reports.sql, con i permessi dell'utente del collector): qui la si crea solo se manca e si
  aggiunge process_error.
- machines: le macchine viste dagli agent, per cliente.
- machine_versions: lo storico delle versioni di ogni macchina.

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    exists = "collector_reports" in insp.get_table_names()
    if bind.dialect.name == "postgresql" and exists:
        # creata da inventoryone-database/sql/collector-reports.sql: si tocca solo se manca qualcosa (serve esserne proprietari)
        if "process_error" not in {c["name"] for c in insp.get_columns("collector_reports")}:
            owner = bind.execute(sa.text("select tableowner from pg_tables where tablename = 'collector_reports'")).scalar()
            me = bind.execute(sa.text("select current_user")).scalar()
            if owner != me:
                raise RuntimeError(
                    f"La tabella collector_reports appartiene a «{owner}», non a «{me}». Rilancia prima, come amministratore "
                    "di PostgreSQL, inventoryone-database/sql/collector-reports.sql (la assegna all'utente di InventoryOne), poi l'aggiornamento.")
            op.execute("ALTER TABLE collector_reports ADD COLUMN process_error text")
    elif bind.dialect.name == "postgresql":
        op.execute("""
            CREATE TABLE collector_reports (
                id            bigserial PRIMARY KEY,
                source        varchar(120) NOT NULL UNIQUE,
                client_code   varchar(12)  NOT NULL,
                client_name   varchar(80)  NOT NULL DEFAULT '',
                agent_client  varchar(12)  NOT NULL DEFAULT '',
                agent_id      varchar(64)  NOT NULL DEFAULT '',
                agent_host    varchar(64)  NOT NULL DEFAULT '',
                received_at   timestamptz  NOT NULL,
                stored_at     timestamptz  NOT NULL DEFAULT now(),
                report        jsonb        NOT NULL,
                processed_at  timestamptz,
                process_error text
            )""")
        op.execute("CREATE INDEX ix_collector_reports_client ON collector_reports (client_code, received_at)")
        op.execute("CREATE INDEX ix_collector_reports_todo ON collector_reports (id) WHERE processed_at IS NULL")
        # l'utente del collector e i suoi permessi (solo INSERT) li crea inventoryone-database/sql/collector-reports.sql
    elif not exists:
        op.create_table(
            'collector_reports',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('source', sa.String(120), nullable=False, unique=True),
            sa.Column('client_code', sa.String(12), nullable=False),
            sa.Column('client_name', sa.String(80), nullable=False, server_default=''),
            sa.Column('agent_client', sa.String(12), nullable=False, server_default=''),
            sa.Column('agent_id', sa.String(64), nullable=False, server_default=''),
            sa.Column('agent_host', sa.String(64), nullable=False, server_default=''),
            sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('stored_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('report', JSON, nullable=False),
            sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('process_error', sa.Text(), nullable=True),
        )

    op.create_table(
        'machines',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('vendor', sa.String(40), nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('model', sa.String(120), nullable=False, server_default=''),
        sa.Column('serial', sa.String(80), nullable=False, server_default=''),
        sa.Column('version', sa.String(80), nullable=False, server_default=''),
        sa.Column('cluster', sa.String(60), nullable=False, server_default=''),
        sa.Column('runs_on', sa.String(60), nullable=False, server_default=''),
        sa.Column('extra', JSON, nullable=True),
        sa.Column('check_name', sa.String(64), nullable=False, server_default=''),
        sa.Column('agent_host', sa.String(64), nullable=False, server_default=''),
        sa.Column('first_seen', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen', sa.DateTime(timezone=True), nullable=False),
        sa.Column('status', sa.String(12), nullable=False, server_default='attivo'),
    )
    op.create_index('ix_machines_client_id', 'machines', ['client_id'])
    op.create_index('ix_machines_client_serial', 'machines', ['client_id', 'serial'])
    op.create_index('ix_machines_last_seen', 'machines', ['last_seen'])

    op.create_table(
        'machine_versions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('old_version', sa.String(80), nullable=False, server_default=''),
        sa.Column('new_version', sa.String(80), nullable=False, server_default=''),
        sa.Column('report_id', sa.BigInteger(), nullable=True),
    )
    op.create_index('ix_machine_versions_machine_id', 'machine_versions', ['machine_id'])


def downgrade() -> None:
    op.drop_table('machine_versions')
    op.drop_table('machines')
    # collector_reports resta: la usa anche la VM collector
