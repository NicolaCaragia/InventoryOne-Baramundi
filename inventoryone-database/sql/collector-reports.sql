-- Tabella dei rapporti del collector e utente del collector, nel database di InventoryOne (VM ToolsCloud).
-- Da eseguire una volta, sulla VM ToolsCloud, come amministratore di PostgreSQL:
--
--   sudo -u postgres psql -d inventoryone -v ON_ERROR_STOP=1 -v pw="LA-PASSWORD-DEL-COLLECTOR" -f collector-reports.sql
--
-- Si può rilanciare: non cancella niente (con una password nuova la cambia).
--
-- L'utente inventoryone_collector può solo INSERIRE in collector_reports e LEGGERE la vista collector_clients (codice,
-- nome e token dei clienti attivi): non legge e non modifica nient'altro.
-- InventoryOne (utente inventoryone) legge la tabella e segna i rapporti elaborati (processed_at).

CREATE TABLE IF NOT EXISTS collector_reports (
    id            bigserial PRIMARY KEY,
    source        varchar(120) NOT NULL UNIQUE,      -- file e posizione nell'archivio della VM collector: niente doppioni
    client_code   varchar(12)  NOT NULL,             -- dal webhook della VM collector (affidabile)
    client_name   varchar(80)  NOT NULL DEFAULT '',  -- dal webhook della VM collector (affidabile)
    agent_client  varchar(12)  NOT NULL DEFAULT '',  -- il codice scritto nel config.json dell'agent (solo per controllo)
    agent_id      varchar(64)  NOT NULL DEFAULT '',
    agent_host    varchar(64)  NOT NULL DEFAULT '',
    received_at   timestamptz  NOT NULL,             -- quando la VM collector ha ricevuto il rapporto
    stored_at     timestamptz  NOT NULL DEFAULT now(),
    report        jsonb        NOT NULL,             -- il rapporto dell'agent così com'è (macchine e check)
    processed_at  timestamptz,                       -- quando InventoryOne lo ha elaborato (vuoto = da elaborare)
    process_error text                               -- problema durante l'elaborazione (vuoto = tutto bene)
);
ALTER TABLE collector_reports ADD COLUMN IF NOT EXISTS process_error text;   -- per le tabelle create prima
CREATE INDEX IF NOT EXISTS ix_collector_reports_client ON collector_reports (client_code, received_at);
CREATE INDEX IF NOT EXISTS ix_collector_reports_todo ON collector_reports (id) WHERE processed_at IS NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'inventoryone_collector') THEN
        CREATE ROLE inventoryone_collector LOGIN;
    END IF;
END $$;
ALTER ROLE inventoryone_collector WITH LOGIN PASSWORD :'pw' CONNECTION LIMIT 5;

-- solo inserire, solo qui
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM inventoryone_collector;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM inventoryone_collector;
GRANT CONNECT ON DATABASE :"DBNAME" TO inventoryone_collector;
GRANT USAGE ON SCHEMA public TO inventoryone_collector;
GRANT INSERT ON collector_reports TO inventoryone_collector;
GRANT USAGE ON SEQUENCE collector_reports_id_seq TO inventoryone_collector;

-- e leggere i clienti attivi con il loro token (vista creata da InventoryOne, migrazione 0005): la VM collector ne
-- fa i webhook dei clienti (collector-sync). Se la vista non c'è ancora, il permesso lo dà la migrazione stessa.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_views WHERE viewname = 'collector_clients') THEN
        GRANT SELECT ON collector_clients TO inventoryone_collector;
    END IF;
END $$;

-- InventoryOne legge i rapporti, li segna come elaborati e ne aggiorna la struttura con le sue migrazioni:
-- la tabella appartiene all'utente di InventoryOne (i permessi dell'utente del collector restano quelli sopra)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'inventoryone') THEN
        ALTER TABLE collector_reports OWNER TO inventoryone;
        GRANT SELECT, UPDATE ON collector_reports TO inventoryone;
    END IF;
END $$;
