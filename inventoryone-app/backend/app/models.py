from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


ROLES = ("admin", "tecnico")   # un utente è un tecnico oppure un amministratore


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    role: Mapped[str] = mapped_column(String(20), default="tecnico")
    password_hash: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)  # vuoto per gli account SSO
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # per il futuro accesso con Office 365 / Active Directory: provider ("local", "entra", "ldap") e identificativo esterno
    auth_provider: Mapped[str] = mapped_column(String(20), default="local")
    external_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, default=1)  # cambia al reset password: invalida le sessioni
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_login: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Client(Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(12), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    # il tecnico a cui è assegnato il cliente: è un utente (tecnico o amministratore)
    technician_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    link_mon: Mapped[str] = mapped_column(String(300), default="")
    link_sp: Mapped[str] = mapped_column(String(300), default="")
    link_pw: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(12), default="attivo")  # attivo | dismesso
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # token con cui il satellite del cliente invia alla VM collector: lo crea InventoryOne alla creazione del cliente,
    # la VM collector lo legge (vista collector_clients) e ne fa il webhook del cliente. Vuoto = il cliente non può inviare
    collector_token: Mapped[str] = mapped_column(String(64), default="")
    token_created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    technician: Mapped[Optional[User]] = relationship()

    @property
    def full(self) -> str:
        return f"{self.code}-{self.name}"


class Host(Base):
    __tablename__ = "hosts"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(30))
    ilo_gen: Mapped[int] = mapped_column(Integer)
    ilo_release: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(12), default="attivo")
    client: Mapped[Client] = relationship()

    @property
    def ilo(self) -> str:
        return f"iLO {self.ilo_gen} {self.ilo_release}"


class Installation(Base):
    __tablename__ = "installations"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    vendor: Mapped[str] = mapped_column(String(40), index=True)
    product: Mapped[str] = mapped_column(String(80))
    version: Mapped[str] = mapped_column(String(60))
    server: Mapped[str] = mapped_column(String(60))
    tipo: Mapped[str] = mapped_column(String(2), default="HW")  # HW | VM
    host: Mapped[str] = mapped_column(String(60), default="")
    runs_on: Mapped[str] = mapped_column(String(60), default="")
    cluster: Mapped[str] = mapped_column(String(60), default="")
    status: Mapped[str] = mapped_column(String(12), default="attivo")
    # ultima volta che un check ha confermato il dato (anche se non è cambiato); vuoto per le righe inserite a mano
    last_seen: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    client: Mapped[Client] = relationship()


class Activity(Base):
    __tablename__ = "activities"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    first: Mapped[str] = mapped_column(String(60))
    last: Mapped[str] = mapped_column(String(60))
    desc: Mapped[str] = mapped_column(Text)
    day: Mapped[str] = mapped_column(String(10))  # AAAA-MM-GG
    link: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    client: Mapped[Client] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    user_email: Mapped[str] = mapped_column(String(200), default="")
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(60), default="")
    detail: Mapped[str] = mapped_column(Text, default="")


# --------------------------------------------------------------------------- dati dagli agent (VM collector)
# JSON in SQLite (test), JSONB in PostgreSQL
JSONType = JSON().with_variant(JSONB(), "postgresql")


class CollectorReport(Base):
    """Rapporto di un agent, inserito dalla VM collector (utente inventoryone_collector, solo INSERT).
    InventoryOne lo elabora e lo segna con processed_at. Stessa tabella di inventoryone-database/sql/collector-reports.sql."""
    __tablename__ = "collector_reports"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer(), "sqlite"), primary_key=True)
    source: Mapped[str] = mapped_column(String(120), unique=True)
    client_code: Mapped[str] = mapped_column(String(12))
    client_name: Mapped[str] = mapped_column(String(80), default="")
    agent_client: Mapped[str] = mapped_column(String(12), default="")
    agent_id: Mapped[str] = mapped_column(String(64), default="")
    agent_host: Mapped[str] = mapped_column(String(64), default="")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    report: Mapped[dict] = mapped_column(JSONType)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    process_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # vuoto = elaborato senza problemi


MACHINE_KINDS = ("firewall", "hypervisor", "server", "workstation", "host", "switch", "storage", "appliance")


class Machine(Base):
    """Una macchina vista da un agent. Si riconosce dal numero di serie (nello stesso cliente) o, se manca, dal nome."""
    __tablename__ = "machines"
    __table_args__ = (Index("ix_machines_client_serial", "client_id", "serial"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    vendor: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(120), default="")
    serial: Mapped[str] = mapped_column(String(80), default="")
    version: Mapped[str] = mapped_column(String(80), default="")
    cluster: Mapped[str] = mapped_column(String(60), default="")
    runs_on: Mapped[str] = mapped_column(String(60), default="")
    extra: Mapped[dict] = mapped_column(JSONType, default=dict)
    check_name: Mapped[str] = mapped_column(String(64), default="")    # il check dell'agent che l'ha trovata
    agent_host: Mapped[str] = mapped_column(String(64), default="")    # il server di management che l'ha letta
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    status: Mapped[str] = mapped_column(String(12), default="attivo")  # attivo | dismesso
    client: Mapped[Client] = relationship()


class MachineVersion(Base):
    """Storico delle versioni di una macchina: una riga quando compare e a ogni cambio di versione."""
    __tablename__ = "machine_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    old_version: Mapped[str] = mapped_column(String(80), default="")
    new_version: Mapped[str] = mapped_column(String(80), default="")
    report_id: Mapped[Optional[int]] = mapped_column(BigInteger().with_variant(Integer(), "sqlite"), nullable=True)
