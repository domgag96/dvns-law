"""Test dell'aggiornamento quotidiano, senza rete. Quelli sul database girano solo con psql e TEST_DATABASE_URL."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from versioning import aggiorna as ag
from versioning import load_postgres as lp
from versioning.normattiva_api import ActRef, ApiError, Blocked, Client, unpack
from versioning.pipeline import init_sqlite, write_act_payload
from versioning.tests.test_versioning import SAMPLE_XML_V1, SAMPLE_XML_V2

LAW = ActRef("24G00229", "2024-12-31", "LEGGE", "2024-12-30", "2025-02-28")
DECREE = ActRef("25G00030", "2025-02-28", "DECRETO-LEGGE", "2025-02-28", "2025-02-28")
DECREE_XML = SAMPLE_XML_V1.replace(b"/legge/stato/2024-12-30/207", b"/DECRETO-LEGGE/stato/2025-02-28/19")
NOW = datetime(2025, 3, 2, 6, tzinfo=timezone.utc)


def make_zip(*files: tuple[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files:
            z.writestr(name, data)
    return out.getvalue()


LAW_V0 = ("LEGGE_20241230_207/2024-12-31_24G00229_ORIGINALE_V0.xml", SAMPLE_XML_V1)
LAW_V1 = ("LEGGE_20241230_207/2024-12-31_24G00229_VIGENZA_2025-03-01_V1.xml", SAMPLE_XML_V2)
DECREE_V0 = ("DECRETO-LEGGE_20250228_19/2025-02-28_25G00030_ORIGINALE_V0.xml", DECREE_XML)


class ClientTest(unittest.TestCase):
    def client(self, *answers: object) -> tuple[Client, list[tuple]]:
        calls: list[tuple] = []
        queue = list(answers)

        def http(method: str, url: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, bytes]:
            calls.append((method, url, json.loads(body) if body else None, headers))
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            code, data = answer
            return code, data if isinstance(data, bytes) else json.dumps(data).encode()

        return Client(http=http, sleep=lambda s: None), calls

    @staticmethod
    def row(codice: str, gu: str = "2025-02-28") -> dict[str, object]:
        return {"codiceRedazionale": codice, "dataGU": gu, "denominazioneAtto": "LEGGE", "annoProvvedimento": 2025,
                "meseProvvedimento": 2, "giornoProvvedimento": 27, "dataUltimaModifica": "2025-03-01"}

    def test_export_sends_content_type_only_with_a_body(self) -> None:
        token = "0a1b2c3d-0000-1111-2222-333344445555"
        client, calls = self.client((202, token.encode()), (200, b""), (200, {"stato": 1}), (200, {"stato": 3}),
                                    (200, make_zip(LAW_V0)))
        self.assertTrue(client.export(LAW).startswith(b"PK"))
        self.assertEqual([c[0] for c in calls], ["POST", "PUT", "GET", "GET", "GET"])
        self.assertEqual(["Content-Type" in c[3] for c in calls], [True, True, False, False, False])

    def test_a_block_stops_at_once_and_network_errors_are_retried(self) -> None:
        for code, body in ((403, b""), (429, b""), (409, b"Richiesta bloccata dai sistemi di protezione")):
            client, calls = self.client((code, body))
            with self.assertRaises(Blocked):
                client.updated(date(2025, 3, 1), date(2025, 3, 2))
            self.assertEqual(len(calls), 1)
        client, calls = self.client(TimeoutError(), (503, b""), (200, {"listaAtti": [], "numeroAttiTrovati": 0}))
        self.assertEqual(client.updated(date(2025, 3, 1), date(2025, 3, 2)), [])
        self.assertEqual(len(calls), 3)

    def test_incomplete_lists_are_errors_not_empty_lists(self) -> None:
        for answer in ((200, {}), (200, b"<html>"), (404, {"listaAtti": []}),
                       (200, {"listaAtti": [self.row("A")], "numeroAttiTrovati": 2}),
                       (200, {"listaAtti": [{"codiceRedazionale": "A"}], "numeroAttiTrovati": 1})):
            client, _ = self.client(answer)
            with self.assertRaises(ApiError, msg=answer):
                client.updated(date(2025, 3, 1), date(2025, 3, 2))
        client, _ = self.client((200, {"listaAtti": [self.row("A")], "numeroAttiTrovati": 2}), (200, {"listaAtti": [], "numeroAttiTrovati": 2}))
        with self.assertRaises(ApiError):
            client.catalog(2025, 2025)

    def test_long_windows_are_split_and_catalog_is_paged(self) -> None:
        empty = (200, {"listaAtti": [], "numeroAttiTrovati": 0})
        client, calls = self.client(empty, empty, empty)
        client.updated(date(2025, 1, 1), date(2025, 3, 2))
        self.assertEqual([(c[2]["dataInizioAggiornamento"][:10], c[2]["dataFineAggiornamento"][:10]) for c in calls],
                         [("2025-01-01", "2025-01-30"), ("2025-01-31", "2025-03-01"), ("2025-03-02", "2025-03-02")])
        client, calls = self.client((200, {"listaAtti": [self.row("A")], "numeroAttiTrovati": 2}),
                                    (200, {"listaAtti": [self.row("B")], "numeroAttiTrovati": 2}))
        self.assertEqual([r.codice for r in client.catalog(2025, 2025)], ["A", "B"])

    def test_unpack_takes_only_the_requested_act(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rows = unpack(make_zip(LAW_V0, LAW_V1, DECREE_V0, ("leggimi.txt", b"")), LAW, Path(tmp))
            self.assertEqual([r["tag"] for r in rows], ["ORIGINALE_V0", "VIGENZA_2025-03-01_V1"])
            self.assertEqual(rows[0]["frbr"], "/akn/it/act/legge/stato/2024-12-30/207")
            self.assertEqual(len(list((Path(tmp) / "store").iterdir())), 2)
            for data in (make_zip(DECREE_V0), b"PK rotto"):
                with self.assertRaises(ApiError):
                    unpack(data, LAW, Path(tmp))


class ChooseTest(unittest.TestCase):
    def test_new_changed_and_already_done(self) -> None:
        start = date(2025, 2, 1)
        index = {LAW.key: LAW.codice}
        self.assertEqual(ag.choose([LAW, DECREE], index, {}, start), [LAW, DECREE])
        self.assertEqual(ag.choose([LAW], index, {LAW.key: (LAW.modified, "2025-03-01")}, start), [])
        # modificato nel giorno stesso del giro: si ricontrolla
        self.assertEqual(ag.choose([LAW], index, {LAW.key: (LAW.modified, "2025-02-28")}, start), [LAW])
        self.assertEqual(ag.choose([LAW], index, {LAW.key: ("2025-02-27", "2025-03-01")}, start), [LAW])
        self.assertEqual(ag.choose([LAW], index, {}, date(2025, 3, 1)), [])
        # un atto che manca si scarica anche se la fonte non indica quando l'ha modificato
        self.assertEqual(ag.choose([ActRef("X", "1990-01-01")], index, {}, start), [ActRef("X", "1990-01-01")])


class FakeClient:
    def __init__(self, refs: list[ActRef], files: dict[str, object]) -> None:
        self.refs, self.files, self.exported = refs, files, []

    def updated(self, start: date, end: date) -> list[ActRef]:
        return [r for r in self.refs if r != DECREE]

    def catalog(self, first: int, last: int) -> list[ActRef]:
        return self.refs

    def total(self) -> int:
        return len(self.refs)

    def export(self, ref: ActRef) -> bytes:
        self.exported.append(ref.codice)
        answer = self.files[ref.codice]
        if isinstance(answer, Exception):
            raise answer
        return answer


@unittest.skipUnless(shutil.which("psql") and os.environ.get("TEST_DATABASE_URL"), "serve un Postgres di prova")
class DatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        base = os.environ["TEST_DATABASE_URL"]
        self.admin = lp.pg_env(base)
        lp.query(self.admin, "drop database if exists prova_aggiorna")
        lp.query(self.admin, "create database prova_aggiorna")
        self.addCleanup(lp.query, self.admin, "drop database if exists prova_aggiorna")
        self.url = base.rsplit("/", 1)[0] + "/prova_aggiorna"
        self.env = lp.pg_env(self.url)
        payload = ag.build(LAW, LAW.codice, unpack(make_zip(LAW_V0), LAW, self.tmp), self.tmp)
        conn = init_sqlite(self.tmp / "base.sqlite")
        self.assertEqual(write_act_payload(conn, payload), "ok")
        conn.close()
        self.assertTrue(lp.load(self.tmp / "base.sqlite", self.url, apply_migration=True)["passed"])

    def run_update(self, files: dict[str, object], refs: list[ActRef] | None = None, **kw: object) -> tuple[dict, FakeClient]:
        client = FakeClient(refs or [LAW, DECREE], files)
        kw.setdefault("scrivi", True)
        return ag.update(self.url, self.tmp, client=client, now=NOW, **kw), client

    def rows(self, sql: str) -> list[list[str]]:
        return lp.query(self.env, sql.replace("$", "law_versioning."))

    def test_full_cycle(self) -> None:
        files = {LAW.codice: make_zip(LAW_V0, LAW_V1), DECREE.codice: make_zip(DECREE_V0)}
        report, _ = self.run_update(files, since=date(2025, 2, 1), scrivi=False)
        self.assertEqual(report["conteggi"], {"changed": 1, "added": 1})
        self.assertEqual(self.rows("select count(*) from $law_versions"), [["1"]])

        self.rows("update $law_acts set created_at = '2020-01-01', repealed_by = 'elenco'")
        report, _ = self.run_update(files, since=date(2025, 2, 1))
        self.assertEqual((report["status"], report["conteggi"]), ("ok", {"changed": 1, "added": 1}))
        self.assertEqual(self.rows("select act_codice, count(*) from $law_versions group by 1 order by 1"),
                         [["24G00229", "2"], ["25G00030", "1"]])
        self.assertEqual(self.rows("select created_at::date, repealed_by from $law_acts where codice = '24G00229'"),
                         [["2020-01-01", "elenco"]])
        # la modifica e collegata al decreto arrivato nello stesso giro
        self.assertEqual(self.rows("select distinct source_codice from $law_commit_sources where source_codice is not null"),
                         [["25G00030"]])
        # i prossimi id non si sovrappongono a quelli scritti
        self.assertEqual(self.rows("select nextval(pg_get_serial_sequence('$law_versions', 'id')) > max(id) from $law_versions"),
                         [["t"]])

        report, client = self.run_update(files)  # gia elaborati: non si riscarica nulla
        self.assertEqual((report["window_from"], client.exported), ("2025-01-31", []))
        newer = ActRef(LAW.codice, LAW.gu_date, LAW.tipo, LAW.data, "2025-03-02")
        report, _ = self.run_update(files, refs=[newer])
        self.assertEqual(report["conteggi"], {"unchanged": 1})

    def test_bad_acts_are_held_and_retried(self) -> None:
        good = {LAW.codice: make_zip(LAW_V0, LAW_V1), DECREE.codice: make_zip(DECREE_V0)}
        report, client = self.run_update(good | {LAW.codice: Blocked("bloccata")}, since=date(2025, 2, 1))
        self.assertEqual((report["status"], client.exported), ("partial", [LAW.codice]))  # dopo il blocco non insiste
        report, _ = self.run_update(good, refs=[LAW, DECREE])
        self.assertEqual((report["status"], report["conteggi"]), ("ok", {"changed": 1, "added": 1}))

        newer = ActRef(LAW.codice, LAW.gu_date, LAW.tipo, LAW.data, "2025-03-02")
        wrong = (LAW_V1[0], SAMPLE_XML_V2[: len(SAMPLE_XML_V2) // 2])
        for data, reason in ((make_zip(LAW_V0), "mancano versioni"), (make_zip(LAW_V0, wrong), "")):
            report, _ = self.run_update({LAW.codice: data}, refs=[newer])
            self.assertEqual(report["conteggi"], {"held": 1}, reason)
            self.assertIn(reason, report["atti"][0]["dettaglio"])
            self.assertEqual(self.rows("select count(*) from $law_versions where act_codice = '24G00229'"), [["2"]])
        other = ActRef(LAW.codice, "1924-12-31", "LEGGE", "1924-12-30", "2025-03-02")
        report, _ = self.run_update({LAW.codice: ApiError("giu")}, refs=[other])
        self.assertIn("altra data di Gazzetta", next(a for a in report["atti"] if a["gu_date"] == "1924-12-31")["dettaglio"])

    def test_errors_leave_the_archive_alone(self) -> None:
        files = {LAW.codice: make_zip(LAW_V0, LAW_V1), DECREE.codice: make_zip(DECREE_V0)}
        report, _ = self.run_update(files, since=date(2025, 2, 1), max_acts=1)
        self.assertEqual(report["status"], "error")
        self.assertEqual(self.rows("select status, acts_checked from $law_sync_runs"), [["error", "0"]])
        with self.assertRaises(lp.LoadError):  # un giro fallito non conta come primo giro
            self.run_update(files)
        # un errore a meta scrittura annulla tutto
        self.rows("create function $no() returns trigger language plpgsql as 'begin raise exception ''stop''; end'")
        self.rows("create trigger t before insert on $law_commit_sources for each row execute function $no()")
        with self.assertRaises(lp.LoadError):
            self.run_update(files, since=date(2025, 2, 1))
        self.assertEqual(self.rows("select (select count(*) from $law_acts), (select count(*) from $law_versions), "
                                   "(select count(*) from $law_sync_runs)"), [["1", "1", "1"]])


if __name__ == "__main__":
    unittest.main()
