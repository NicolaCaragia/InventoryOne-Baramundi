"""Configurazione letta dalle variabili d'ambiente (in produzione: /etc/inventoryone/inventoryone.env, scritto da scripts/setup.sh)."""
import os


def _bool(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "si")


class Settings:
    def __init__(self) -> None:
        url = os.getenv("DATABASE_URL", "sqlite:///./inventario.db")
        # accetta anche l'URL "classico" di PostgreSQL
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        self.database_url = url
        self.dev_mode = _bool("DEV_MODE")
        self.secret_key = os.getenv("SECRET_KEY", "")
        self.cookie_secure = _bool("COOKIE_SECURE")
        self.session_hours = int(os.getenv("SESSION_HOURS", "12"))
        self.admin_email = os.getenv("ADMIN_EMAIL", "").strip().lower()
        self.admin_password = os.getenv("ADMIN_PASSWORD", "")
        self.seed_demo = _bool("SEED_DEMO")
        # in produzione le tabelle le crea Alembic (migrazioni); questa opzione serve solo a sviluppo e test
        self.auto_create_tables = _bool("AUTO_CREATE_TABLES")
        self.enable_docs = _bool("ENABLE_DOCS") or _bool("DEV_MODE")  # documentazione interattiva delle API su /api/docs
        self.public_url = os.getenv("PUBLIC_URL", "").rstrip("/")
        # ogni quanti secondi elaborare i rapporti degli agent (tabella collector_reports); 0 = mai (solo a mano)
        self.collector_poll_seconds = int(os.getenv("COLLECTOR_POLL_SECONDS", "60"))
        # indirizzo pubblico della VM collector (es. https://collector.esempio.it): serve solo a mostrare, alla creazione
        # di un cliente, l'URL da scrivere nel config.json del satellite
        self.collector_url = os.getenv("COLLECTOR_URL", "").strip().rstrip("/")
        if len(self.secret_key) < 32:
            if self.dev_mode:
                self.secret_key = "dev-only-secret-key-not-for-production-0123456789"
            else:
                raise RuntimeError("SECRET_KEY mancante o troppo corta (servono almeno 32 caratteri). "
                                   "Genera un valore con: python -c \"import secrets; print(secrets.token_urlsafe(48))\"")


settings = Settings()
