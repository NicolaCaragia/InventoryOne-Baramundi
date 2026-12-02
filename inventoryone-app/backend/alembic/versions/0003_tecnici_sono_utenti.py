"""i tecnici sono utenti

Prima i tecnici erano un elenco a parte. Ora ogni tecnico è un utente: i clienti si assegnano agli utenti
e il ruolo «sola lettura» non esiste più (diventa «tecnico»).

Revision ID: 0003
Revises: 0002
"""
import re

import sqlalchemy as sa
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # 1) il ruolo «sola lettura» diventa «tecnico»
    conn.execute(sa.text("update users set role = 'tecnico' where role = 'lettura'"))

    # 2) ogni tecnico diventa un utente: se esiste già un utente collegato o con lo stesso nome si usa quello,
    #    altrimenti se ne crea uno senza password (non può accedere finché un amministratore non la imposta)
    techs = conn.execute(sa.text("select id, name, user_id from technicians order by id")).all()
    users = conn.execute(sa.text("select id, lower(name) as name, email from users")).all()
    by_name = {u.name: u.id for u in users if u.name}
    emails = {u.email for u in users}
    mapping = {}
    for t in techs:
        uid = t.user_id or by_name.get((t.name or "").strip().lower())
        if not uid:
            base = re.sub(r"[^a-z0-9]+", ".", (t.name or "tecnico").lower()).strip(".") or "tecnico"
            email, n = f"{base}@senza-accesso.invalid", 2
            while email in emails:
                email, n = f"{base}.{n}@senza-accesso.invalid", n + 1
            emails.add(email)
            uid = conn.execute(sa.text(
                "insert into users (email, name, role, password_hash, active, auth_provider, token_version, created_at) "
                "values (:e, :n, 'tecnico', null, true, 'local', 1, now()) returning id"), {"e": email, "n": t.name}).scalar()
            by_name[(t.name or "").strip().lower()] = uid
        mapping[t.id] = uid

    # 3) i clienti puntano all'utente invece che al vecchio elenco dei tecnici
    op.add_column('clients', sa.Column('owner_id', sa.Integer(), nullable=True))
    for tid, uid in mapping.items():
        conn.execute(sa.text("update clients set owner_id = :u where technician_id = :t"), {"u": uid, "t": tid})
    op.drop_constraint('clients_technician_id_fkey', 'clients', type_='foreignkey')
    op.drop_column('clients', 'technician_id')
    op.alter_column('clients', 'owner_id', new_column_name='technician_id')
    op.create_foreign_key('clients_technician_id_fkey', 'clients', 'users', ['technician_id'], ['id'], ondelete='SET NULL')
    op.create_index('ix_clients_technician_id', 'clients', ['technician_id'])
    op.drop_table('technicians')

    # 4) eliminando un utente restano le attività che aveva scritto (senza il riferimento a lui)
    op.drop_constraint('activities_created_by_fkey', 'activities', type_='foreignkey')
    op.create_foreign_key('activities_created_by_fkey', 'activities', 'users', ['created_by'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    raise RuntimeError("Questa migrazione non si può annullare: ripristina una copia di sicurezza precedente.")
