"""Test dell'aggiornamento delle Regioni, senza rete. Quelli sul database girano solo con psql e TEST_DATABASE_URL."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from versioning.load_postgres import LoadError, pg_env, query
from versioning.regioni import aggiorna as ag
from versioning.regioni import albero, carica_postgres, elenco_testo_unico, siti
from versioning.regioni.archivio_testo_unico import stacca_note
from versioning.regioni.rete import Rifiutato

ORA = datetime(2026, 12, 29, 5, tzinfo=timezone.utc)
U = "urn:nir:regione.lazio:legge:"



class SitoFinto:
    """Risponde con le pagine di un dizionario: indirizzo -> contenuto, None o un errore."""

    pagine: dict[str, object] = {}

    def __init__(self, cart: str, pausa: float = 0):
        self.c = cart

    def get(self, nome: str, url: str, dati: object = None, extra: tuple = ()) -> bytes | None:
        for pezzo, risposta in self.pagine.items():
            if pezzo in nome or pezzo in url:
                if isinstance(risposta, Exception):
                    raise risposta
                if risposta is not None:
                    f = Path(self.c) / nome
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(risposta)
                return risposta
        return None


class LetturaTest(unittest.TestCase):
    def test_lazio_list(self) -> None:
        voce = ("<li>Legge n&deg; {n} del  {g} dicembre 2026<br><a href='?vw=leggiregionalidettaglio&amp;id={i}&amp;sv=vigente' "
                "title=\"x\">x</a></li>")
        SitoFinto.pagine = {
            "2026_1.html": (voce.format(n=27, g=16, i=9558) + "<a href='?annoLegge=2026&amp;pg=2' class='button'>2</a>").encode(),
            "2026_2.html": (voce.format(n=1, g=" 6", i=9001) + voce.format(n=1, g=6, i=9002)).encode()}
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(elenco_testo_unico.lazio_anno(SitoFinto(tmp), 2026),
                             {9558: ("legge", "2026-12-16", "27"), 9001: ("legge", "2026-12-06", "1")})
            with self.assertRaises(ValueError):  # una pagina che non arriva non e un elenco vuoto
                elenco_testo_unico.lazio_anno(SitoFinto(tmp), 2025)

    def test_basilicata_header(self) -> None:
        riga = '<span id="MainContent_LblLegge">{}</span><footer>'
        leggi = lambda x: elenco_testo_unico.testata(riga.format(x + " Titolo della legge" * 5))  # noqa: E731
        self.assertEqual(leggi("<!-- modello --><b>Legge Regionale</b> 1&nbsp;luglio 2026, n., 21"), ("legge", "2026-07-01", "21"))
        self.assertEqual(leggi("Legge Statutaria Regionale 17 novembre 2016 n. 1"), ("legge.statutaria", "2016-11-17", "1"))
        self.assertIs(leggi("Regolamento senza numero"), False)
        self.assertIsNone(elenco_testo_unico.testata(riga.format("")))

    def test_footnotes_do_not_belong_to_the_last_article(self) -> None:
        fine = "E' fatto obbligo a chiunque spetti di osservarla."
        righe = ["1. Entra in vigore.", fine, "NOTE", "[1] comma aggiunto dall'art. 2,", "L.R. 5 agosto 2026, n. 24;",
                 "(2 bis) VEDI art. 3", "Elenco Allegati"]
        self.assertEqual(stacca_note(righe), (righe[:2], [f"{righe[3]} {righe[4]}", righe[5]]))
        self.assertEqual(stacca_note(["1) prima voce", "2) seconda"]), (["1) prima voce", "2) seconda"], []))

    def test_tree_reports_closed_branches(self) -> None:
        nodo = '<block><item id="{}" type="folder"> <a {}>{}</a></item></block>'
        SitoFinto.pagine = {
            "radice": (nodo.format("L", "", "Leggi") + nodo.format("R", "", "Regolamenti")).encode(),
            "albero/L.xml": (nodo.format("L_0", "", "2026") + nodo.format("L_1", "", "2025")).encode(),
            "albero/L_0.xml": nodo.format("z", 'href="articolo?urndoc=urn:x:2026-01-02;1" title="Prima"', "1").encode()}
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(albero.elenco_anno(SitoFinto(tmp), "", 2026), ({"urn:x:2026-01-02;1": "Prima"}, ["Regolamenti"]))

    def test_every_act_gets_its_turn(self) -> None:
        turni = [date.fromordinal(ORA.toordinal() + 7 * k) for k in range(ag.TURNI)]
        for n in range(50):
            self.assertEqual(sum(ag.di_turno(f"{U}2001-01-01;{n}", g) for g in turni), 1)

    def test_cited_laws(self) -> None:
        noti = {u: siti.Atto(u, "legge", *u.removeprefix(U).split(';'), "", None, False, True)
                for u in (f"{U}1994-06-16;18", f"{U}1990-08-07;241", f"{U}2001-01-01;5")}
        testo = "All'articolo 1 della legge regionale 16 giugno 1994, n. 18 e alla legge 7 agosto 1990, n. 241, l.r. 5/2001"
        self.assertEqual(ag.citate([testo], noti), set(noti))
        self.assertEqual(ag.citate(["vista la legge 8 agosto 1990, n. 241"], noti), set())  # e una legge dello Stato

    def legge(self, testi: dict[str, str], links: list | None = None, abrogata: int = 0) -> ag.Legge:
        u = f"{U}2001-01-01;5"
        return ag.Legge([u, "lazio", "legge", "2001-01-01", "5", "T", "2001-01-10", abrogata, 1],
                        [[0, "2001-01-10", 1, len(testi), "testo unico disponibile", None]],
                        [[0, a, i, "initial", t] for i, (a, t) in enumerate(testi.items())], links or [], [])

    def test_the_old_text_is_kept_when_the_site_overwrites_it(self) -> None:
        nuova_legge = f"{U}2026-12-01;30"
        noti = {nuova_legge: siti.Atto(nuova_legge, "legge", "2026-12-01", "30", "", "2026-12-03", False, True)}
        prima = self.legge({"1": "uno", "2": "due"})
        link = [[nuova_legge, prima.atto[0], None, "sostituit", None, "note"]]
        dopo = ag.con_storia(prima, self.legge({"1": "Uno.", "1 bis": "nuovo"}, link), noti)
        self.assertEqual([v[:5] for v in dopo.versions],
                         [[0, "2001-01-10", 1, 2, "testo unico disponibile"], [1, "2026-12-03", 0, 2, "modifica"]])
        # cambia solo la punteggiatura dell'art. 1: non e una modifica
        self.assertEqual({(t[0], t[1], t[3]) for t in dopo.texts},
                         {(0, "1", "initial"), (0, "2", "initial"), (1, "1 bis", "added"), (1, "2", "removed")})
        self.assertIn([nuova_legge, prima.atto[0], "2026-12-03", "modifica", 1, "version"], dopo.links)
        self.assertEqual(ag.con_storia(dopo, self.legge({"1": "Uno.", "1 bis": "nuovo"}, link), noti), dopo)

    def test_suspicious_changes_are_held(self) -> None:
        prima = self.legge({"1": "uno"})
        self.assertIn("sparito", ag.problema(prima, self.legge({})))
        self.assertEqual(ag.problema(prima, self.legge({}, abrogata=1)), "")
        senza = self.legge({"1": "uno"})
        senza.versions[0][1] = "2002-01-01"
        self.assertIn("2001-01-10", ag.problema(prima, senza))


@unittest.skipUnless(shutil.which("psql") and os.environ.get("TEST_DATABASE_URL"), "serve un Postgres di prova")
class DatabaseTest(unittest.TestCase):
    """Un archivio con tre leggi del Lazio; il sito ne pubblica una nuova che modifica la prima."""

    @classmethod
    def setUpClass(cls) -> None:
        base = urlsplit(os.environ["TEST_DATABASE_URL"])
        env = pg_env(os.environ["TEST_DATABASE_URL"])
        query(env, "drop database if exists prova_aggiorna_regioni")
        query(env, "create database prova_aggiorna_regioni")
        cls.url = urlunsplit(base._replace(path="/prova_aggiorna_regioni"))
        cls.env = pg_env(cls.url)

    def setUp(self) -> None:
        query(self.env, "drop schema if exists law_regional cascade")
        migrazioni = Path(carica_postgres.MIGRATION).read_text(encoding="utf8")
        query(self.env, "create schema if not exists extensions; do $$ begin create role anon; exception when others then null; "
                        "end $$; do $$ begin create role authenticated; exception when others then null; end $$;")
        query(self.env, migrazioni)
        query(self.env, "insert into law_regional.sources values ('lazio', 'Lazio', 'u', null, 't', '2026-12-28')")
        for i, (data, n) in enumerate((("2001-01-01", 5), ("2002-01-01", 6), ("2003-01-01", 7))):
            u = f"{U}{data};{n}"
            query(self.env, f"insert into law_regional.acts values ('{u}', 'lazio', 'legge', '{data}', '{n}', 'Titolo {n}', "
                            f"'{data[:8]}10'); insert into law_regional.versions values ('{u}', 0, '{data[:8]}10', true, 2, "
                            f"'testo unico disponibile'); insert into law_regional.texts values ('{u}', 0, '1', 0, 'initial', "
                            f"'testo uno'), ('{u}', 0, '2', 1, 'initial', 'testo due'); insert into law_regional.links values "
                            f"({i + 1}, 'lazio', '{U}2026;30', '{u}', null, 'modificat', null, 'note')")

    a_meta: tuple[str, ...] = ()  # leggi di cui sono arrivate solo alcune pagine

    def rileggi(self, leggi: dict[str, ag.Legge]):
        """Al posto dei file del sito, le leggi gia pronte"""
        def finto(fonte: siti.Fonte, urns: list[str], cart: Path):
            return {u: leggi[u] for u in [*urns, *self.a_meta] if u in leggi}, []
        return finto

    def giro(self, leggi: dict[str, ag.Legge], scarica: dict[str, object], scrittura: bool = True, **k: object) -> dict:
        class Prova(siti.Fonte):
            regione = "lazio"
            solo_attuale = True

            def recenti(self) -> set[str]:
                return {u for u in scarica if u not in self.noti}

            def scarica(self, urn: str) -> str:
                esito = scarica.get(urn, "")
                if isinstance(esito, Exception):
                    raise esito
                return str(esito)

        vecchi = siti.FONTI["lazio"], ag.ricostruisci, ag.di_turno
        siti.FONTI["lazio"], ag.ricostruisci = Prova, self.rileggi(leggi)
        ag.di_turno = lambda u, oggi: True
        try:
            with tempfile.TemporaryDirectory() as tmp:
                return ag.aggiorna(self.url, "lazio", Path(tmp), scrittura=scrittura, sito=SitoFinto, ora=ORA, **k)
        finally:
            siti.FONTI["lazio"], ag.ricostruisci, ag.di_turno = vecchi

    def leggi(self) -> dict[str, ag.Legge]:
        return ag.leggi_archivio(self.env, [r[0] for r in query(self.env, "select urn from law_regional.acts")])

    def stato(self) -> list:
        return query(self.env, "select md5(string_agg(x, '' order by x)) from (select a::text x from law_regional.acts a union all "
                               "select v::text from law_regional.versions v union all select t::text from law_regional.texts t "
                               "union all select l::text from law_regional.links l) q")

    def nuova(self) -> tuple[str, dict[str, ag.Legge]]:
        u, a = f"{U}2026-12-01;30", f"{U}2001-01-01;5"
        leggi = self.leggi()
        leggi[u] = ag.Legge([u, "lazio", "legge", "2026-12-01", "30", "Modifiche\tcon \\ e a\ncapo", "2026-12-03", 0, 1],
                            [[0, "2026-12-03", 1, 1, "testo unico disponibile", None]],
                            [[0, "1", 0, "initial", "All'articolo 2 della legge regionale 1 gennaio 2001, n. 5 ..."]], [], [])
        leggi[a].texts[1][4] = "testo due cambiato"
        leggi[a].links = [[u, a, None, "sostituit", None, "note"]]
        return u, leggi

    def test_new_and_changed_laws(self) -> None:
        u, leggi = self.nuova()
        prima = self.stato()
        prova = self.giro(leggi, {u: ""}, scrittura=False)
        self.assertEqual((prova["conteggi"], prova["scritto"]), ({"added": 1, "changed": 1, "unchanged": 2}, False))
        self.assertEqual(self.stato(), prima)
        self.assertEqual(self.giro(leggi, {u: ""})["status"], "ok")
        a = f"{U}2001-01-01;5"
        self.assertEqual(query(self.env, f"select n, body from law_regional.texts where urn = '{a}' and article = '2' order by n"),
                         [["0", "testo due"], ["1", "testo due cambiato"]])
        self.assertEqual(query(self.env, f"select valid_from, version_type from law_regional.versions where urn = '{a}' and n = 1"),
                         [["2026-12-03", "modifica"]])
        # le altre leggi la citavano con il solo anno: ora il riferimento e completo
        self.assertEqual(query(self.env, "select count(*) from law_regional.links where source_urn like '%:2026;30'"), [["0"]])
        self.assertEqual(query(self.env, "select outcome, count(*) from law_regional.sync_acts group by 1 order by 1"),
                         [["added", "1"], ["changed", "1"], ["unchanged", "2"]])
        self.assertEqual(query(self.env, "select downloaded_on from law_regional.sources"), [["2026-12-29"]])
        # un secondo giro con le stesse pagine non cambia niente
        dopo = self.stato()
        self.assertEqual(self.giro(self.leggi(), {u: ""})["conteggi"], {"unchanged": 4})
        self.assertEqual(self.stato(), dopo)

    def test_missing_pages_are_retried_and_a_refusal_stops(self) -> None:
        u, leggi = self.nuova()
        a = f"{U}2001-01-01;5"
        self.a_meta = (a,)
        esito = self.giro(leggi, {u: "", a: "pagina non arrivata"})
        self.a_meta = ()
        self.assertEqual((esito["status"], esito["conteggi"]), ("partial", {"held": 1, "added": 1, "unchanged": 2}))
        self.assertEqual(query(self.env, f"select count(*) from law_regional.versions where urn = '{a}'"), [["1"]])
        self.assertEqual(query(self.env, "select urn, detail from law_regional.sync_acts where outcome = 'held'"),
                         [[a, "pagina non arrivata"]])
        self.assertEqual({x["motivo"] for x in self.giro(leggi, {u: ""})["leggi"] if x["urn"] == a}, {"rimandata"})
        esito = self.giro(leggi, {f"{U}2002-01-01;6": Rifiutato("403")})
        self.assertIn("rifiuta", esito["message"])
        self.assertEqual(esito["status"], "partial")

    def test_a_broken_run_changes_nothing(self) -> None:
        u, leggi = self.nuova()
        prima = self.stato()
        self.assertEqual(self.giro(leggi, {u: ""}, max_atti=1)["status"], "error")
        self.assertEqual(self.stato(), prima)
        leggi[u].versions[0][0] = 7  # testi senza la loro versione: il database rifiuta tutto
        with self.assertRaises(LoadError):
            self.giro(leggi, {u: ""})
        self.assertEqual(self.stato(), prima)


if __name__ == "__main__":
    unittest.main()
