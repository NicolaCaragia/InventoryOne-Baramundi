"""Test del forwarder della VM collector: archivio, consegna e pulizia, senza database (destinazione finta).

    cd collector && python -m pytest tests
"""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import forwarder  # noqa: E402


class FakeDest:
    """Destinazione finta: tiene in memoria i rapporti «consegnati»."""
    name = "destinazione finta"

    def __init__(self):
        self.delivered = []

    def deliver(self, item):
        self.delivered.append(item)
        return forwarder.OK, "ok"


def make_fw(tmp_path: Path, retention=30) -> forwarder.Forwarder:
    conf = forwarder.load_conf(str(tmp_path / "nessun-file.conf"))   # predefiniti, senza DB_HOST
    conf.update(ARCHIVE_DIR=str(tmp_path / "archive"), STATE_FILE=str(tmp_path / "state.json"),
                REJECTED_DIR=str(tmp_path / "rejected"), RETENTION_DAYS=str(retention))
    fw = forwarder.Forwarder(conf)
    fw.dest = FakeDest()
    return fw


def event_line(client="ACME01", host="SRV-01") -> bytes:
    report = {"schema": 1, "agent": {"id": "a1", "host": host}, "machines": [], "checks": []}
    ev = {"created_ms": 1764500000000, "payload": {"client": client, "client_name": "Acme", "report": json.dumps(report)}}
    return json.dumps(ev).encode() + b"\n"


def archive_file(fw, client: str, day: str, lines: int = 1, newline=True) -> Path:
    p = fw.archive / client / f"{day}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    data = b"".join(event_line(client) for _ in range(lines))
    p.write_bytes(data if newline else data[:-1])
    return p


def old_day(days: int) -> str:
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


# ------------------------------------------------------------------ A3: giorni non validi o nel futuro
def test_invalid_day_does_not_stop_cleanup(tmp_path):
    fw = make_fw(tmp_path)
    bad = archive_file(fw, "ACME01", "2026-19-39")
    old = archive_file(fw, "ACME01", old_day(40))
    fw.cycle()                                   # consegna tutto, poi pulisce
    assert len(fw.dest.delivered) == 2           # anche il file con il giorno impossibile viene consegnato
    assert not old.exists()                      # il file vecchio è stato tolto, nonostante l'altro
    assert not bad.exists()
    assert (fw.rejected / "ACME01" / "2026-19-39.jsonl").exists()   # spostato, non cancellato
    assert "ACME01/2026-19-39.jsonl" not in fw.state.offsets


def test_invalid_day_not_delivered_is_kept(tmp_path):
    fw = make_fw(tmp_path)
    bad = archive_file(fw, "ACME01", "2026-19-39")
    fw.cleanup()                                 # nessuna consegna ancora: il file resta dov'è
    assert bad.exists()


def test_old_delivered_file_is_removed(tmp_path):
    fw = make_fw(tmp_path)
    p = archive_file(fw, "ACME01", old_day(31))
    recent = archive_file(fw, "ACME01", old_day(2))
    fw.cycle()
    assert not p.exists() and recent.exists()


def test_old_file_not_delivered_is_kept(tmp_path):
    fw = make_fw(tmp_path)
    p = archive_file(fw, "ACME01", old_day(40))
    fw.cleanup()                                 # nessun giro di consegna
    assert p.exists()


def test_future_day_is_delivered_and_kept(tmp_path, caplog):
    fw = make_fw(tmp_path)
    p = archive_file(fw, "ACME01", "2099-01-01")
    with caplog.at_level("WARNING"):
        fw.cycle()
    assert len(fw.dest.delivered) == 1 and p.exists()
    assert "giorno nel futuro" in caplog.text


def test_state_saved_even_if_a_file_fails(tmp_path, monkeypatch):
    fw = make_fw(tmp_path)
    archive_file(fw, "ACME01", "2026-19-39")
    fw.cycle()
    real_replace = os.replace
    monkeypatch.setattr(forwarder.os, "replace",
                        lambda a, b: (_ for _ in ()).throw(OSError("disco pieno")) if "rejected" in str(b) else real_replace(a, b))
    archive_file(fw, "BETA01", "2026-13-01")
    fw.cycle()                                   # lo spostamento fallisce: niente eccezione, stato salvato
    assert json.loads((tmp_path / "state.json").read_text())["files"].get("BETA01/2026-13-01.jsonl")


# ------------------------------------------------------------------ consegna
def test_last_line_without_newline_is_not_delivered(tmp_path):
    fw = make_fw(tmp_path)
    archive_file(fw, "ACME01", old_day(1), lines=2, newline=False)
    fw.cycle()
    assert len(fw.dest.delivered) == 1           # la seconda riga potrebbe essere ancora in scrittura


# ------------------------------------------------------------------ B12: rapporti rifiutati
def test_rejected_files_follow_retention_and_are_counted(tmp_path):
    fw = make_fw(tmp_path, retention=30)
    fw.reject("ACME01", b'{"riga":1}', "prova")
    fw.reject("ACME01", b'{"riga":2}', "prova")
    old = fw.rejected / "OLD01.jsonl"
    old.write_bytes(b'{"motivo":"x"}\n')
    t = time.time() - 40 * 86400
    os.utime(old, (t, t))
    assert fw.rejected_count() == 3
    fw.cleanup()
    assert not old.exists() and fw.rejected_count() == 2
