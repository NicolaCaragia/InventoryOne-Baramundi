"""Test di collector-sync: webhook dei clienti allineati con InventoryOne (database finto).

    cd collector && python -m pytest tests
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
TEMPLATE = Path(__file__).resolve().parents[1] / "config" / "webhook_collector" / "webhook.json.template"
T1 = "A" * 48
T2 = "b-c_" * 10


@pytest.fixture
def sync(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBHOOKS", str(tmp_path / "webhooks"))
    monkeypatch.setenv("TEMPLATE", str(TEMPLATE))
    monkeypatch.setenv("COLLECTOR_TEST", "1")
    (tmp_path / "webhooks").mkdir()
    spec = importlib.util.spec_from_file_location("collector_sync", BIN / "collector-sync.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.restarts = []
    monkeypatch.setattr(mod, "apply_service", lambda any_left: mod.restarts.append(any_left))
    mod.conf = {"DB_HOST": "db.test"}
    return mod


def rows(mod, monkeypatch, data):
    monkeypatch.setattr(mod, "fetch_clients", lambda conf: data)


def hook(mod, code):
    p = mod.WEBHOOKS / f"inv-{code}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def test_new_changed_and_removed_clients(sync, monkeypatch):
    rows(sync, monkeypatch, [("ACME01", 'ACME "S.P.A." & C', T1), ("BETA02", "BETA", T2)])
    assert sync.sync(sync.conf) == 0
    h = hook(sync, "ACME01")
    assert h["id"] == "inv-ACME01" and h["token"] == T1
    assert h["collector_config"]["payload"]["client"] == "ACME01"
    assert h["collector_config"]["payload"]["client_name"] == 'ACME "S.P.A." & C'   # virgolette e & non rompono il JSON
    assert sync.restarts == [True]

    # niente cambiato → niente riavvio
    assert sync.sync(sync.conf) == 0 and sync.restarts == [True]

    # token nuovo per ACME01, BETA02 dismesso (sparisce dalla vista)
    rows(sync, monkeypatch, [("ACME01", 'ACME "S.P.A." & C', T2)])
    assert sync.sync(sync.conf) == 0
    assert hook(sync, "ACME01")["token"] == T2 and hook(sync, "BETA02") is None
    assert sync.restarts == [True, True]


def test_database_down_changes_nothing(sync, monkeypatch):
    rows(sync, monkeypatch, [("ACME01", "ACME", T1)])
    sync.sync(sync.conf)

    def boom(conf):
        raise OSError("connessione rifiutata")
    monkeypatch.setattr(sync, "fetch_clients", boom)
    assert sync.sync(sync.conf) == 1
    assert hook(sync, "ACME01")["token"] == T1 and sync.restarts == [True]


def test_empty_view_keeps_webhooks_unless_allowed(sync, monkeypatch):
    rows(sync, monkeypatch, [("ACME01", "ACME", T1)])
    sync.sync(sync.conf)
    rows(sync, monkeypatch, [])
    assert sync.sync(sync.conf) == 1 and hook(sync, "ACME01") is not None
    assert sync.sync(sync.conf, allow_empty=True) == 0 and hook(sync, "ACME01") is None
    assert sync.restarts == [True, False]   # nessun cliente: il servizio si ferma


def test_invalid_rows_are_skipped_and_dry_run_touches_nothing(sync, monkeypatch):
    rows(sync, monkeypatch, [("../x", "X", T1), ("OK0001", "OK", "corto"), ("OK0002", "OK", T1)])
    assert sync.sync(sync.conf, dry_run=True) == 0
    assert list(sync.WEBHOOKS.iterdir()) == [] and sync.restarts == []
    assert sync.sync(sync.conf) == 0
    assert [p.name for p in sync.WEBHOOKS.iterdir()] == ["inv-OK0002.json"]


def test_without_db_host_does_nothing(sync, monkeypatch):
    (sync.WEBHOOKS / "inv-LAB001.json").write_text("{}", encoding="utf-8")   # creato a mano con collector-client
    rows(sync, monkeypatch, [])
    assert sync.sync({"DB_HOST": ""}) == 0
    assert (sync.WEBHOOKS / "inv-LAB001.json").exists() and sync.restarts == []
