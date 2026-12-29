"""Test degli archivi regionali. Il caricamento completo gira solo con psql e TEST_DATABASE_URL (un DB vuoto)."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from versioning.load_postgres import LoadError, query, pg_env
from versioning.regioni import carica_postgres, unisci
from versioning.regioni.archivio import Archivio
from versioning.regioni.archivio_calabria import coordinate, fine_legge, letta, riportati
from versioning.regioni.archivio_calabria import testata as testata_calabria
from versioning.regioni.archivio_campania import documento, modifiche, testata
from versioning.regioni.archivio_piemonte import pagina
from versioning.regioni.archivio_sardegna import articoli, articoli_pdf
from versioning.regioni.archivio_testo_unico import accenti, basilicata, distesa, lazio
from versioning.regioni.archivio_testo_unico import articoli as dividi
from versioning.regioni.archivio_toscana import giorno as giorno_toscana
from versioning.regioni.multivigenza import versioni
from versioning.regioni.pdfart import senza_capo
from versioning.regioni.rinvii import subiti
from versioning.regioni.scarica_calabria import in_orario, regole


def archivio(percorso: Path, regione: str = "liguria") -> None:
    """Due leggi: la seconda cambia l'art. 1, toglie il 2 e aggiunge il 2 bis; poi la prima viene abrogata."""
    a = Archivio(str(percorso), regione)
    u, v = (f"urn:nir:regione.{regione}:legge:{d}" for d in ("2001-02-03;4", "2002-05-06;7"))
    a.indice([(u, True, 2001, 4, "2001-02-03", None), (v, True, 2002, 7, "2002-05-06", "2002-05-08")])
    base = {"certa": 1, "leggi": set(), "nota": None, "fonte": "f", "tipo": None}
    a.atto(u, "legge", "2001-02-03", "4", "Titolo\tcon \\ e a\ncapo", None, True, [
        {**base, "data": "2001-02-03", "arts": {"1": "testo uno", "2": "due", "10": "dieci \N{EURO SIGN}"}},
        {**base, "data": "2002-05-08", "arts": {"1": "testo nuovo", "2 bis": "bis", "10": "dieci \N{EURO SIGN}"}, "leggi": {v}},
        {**base, "data": None, "certa": 0, "arts": {}, "tipo": "abrogazione"},
    ], {(v, u, "sostituit", "nota")})
    a.atto(v, "legge", "2002-05-06", "7", "Modifiche alla l.r. 4/2001", "2002-05-08", False, [
        {**base, "data": "2002-05-06", "arts": {"1": "All'articolo 1 della legge regionale 3 febbraio 2001, n. 4 ..."}}], set())
    with contextlib.redirect_stdout(io.StringIO()):
        a.fine()
    a.c.close()


class LetturaTest(unittest.TestCase):
    def test_note(self) -> None:
        casi = {
            "Comma sostituito dall'art. 4, comma 1, legge regionale 14 luglio 2025, n. 20, a decorrere dal 17 luglio 2025.":
                [("sostituit", (True, 2025), 20, "2025-07-14")],
            "Articolo abrogato dall'art. 3 della L.R. 12/98.": [("abrogat", (True, 1998), 12, None)],
            "Lettera cos\u00ec sostituita dall'art. 2 della l.r. 5 maggio 2004, n. 9": [("sostituit", (True, 2004), 9, "2004-05-05")],
            # Qui la legge e quella modificata, non quella che modifica
            "Vedi la legge regionale 5 maggio 2004, n. 9.": [],
            "La presente legge ha abrogato la l.r. 3/1990.": [],
            # Il testo citato dopo "era cosi" non conta
            "Comma soppresso. Il testo era cos\u00ec formulato: \"modificato dalla l.r. 3/1990\"": [],
        }
        for nota, atteso in casi.items():
            self.assertEqual(subiti(nota), atteso, nota)

    def test_multivigenza_reads_every_row(self) -> None:
        riga = '<tr><td><a href="class/download_doc.php?id={0}&amp;x=1">0{0}-01-2020</a></td><td>testo {0}</td></tr>'
        pagina = "<p>MULTIVIGENZA - ricostruzione</p><table>" + "".join(riga.format(i) for i in (1, 2, 3)) + '</table><div id="footer">'
        self.assertEqual([x[1:] for x in versioni(pagina)], [(f"0{i}-01-2020", f"testo {i}") for i in (1, 2, 3)])

    def test_sardinian_notes_are_not_law_text(self) -> None:
        arts, note = articoli(
            '<aknBody><article id="a"><num>Art. 3 bis</num><heading>Oggetto</heading><paragraph><num>1.</num><content><aknP>Testo'
            ' di legge<authorialNote marker="(1)"><aknP>Comma sostituito.</aknP></authorialNote>.</aknP></content></paragraph></article>'
            '<article id="b"><num>Art. 4</num><paragraph><content><aknP>Altro</aknP></content></paragraph></article></aknBody>')
        self.assertEqual(dict(arts), {"3 bis": "Oggetto\n1. Testo di legge.", "4": "Altro"})
        self.assertEqual(note, [("3 bis", "Comma sostituito.")])


    def test_state_laws_are_not_regional(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            a = Archivio(f"{d}/x.db", "sardegna")
            self.addCleanup(a.c.close)
            a.indice([("urn:nir:regione.sardegna:legge:1990-08-07;30", True, 1990, 30, "1990-08-07", None)])
            for nota, atteso in {
                "Comma modificato dalla legge 7 agosto 1990, n. 241": "urn:nir:stato:legge:1990-08-07;241",
                "Comma modificato dalla legge costituzionale 31 gennaio 2001, n. 2": "urn:nir:stato:legge.costituzionale:2001-01-31;2",
                "Comma modificato dalla legge n. 30 del 1990": "urn:nir:regione.sardegna:legge:1990-08-07;30",
                "Comma modificato dalla legge regionale statutaria 20 marzo 2018, n. 1": "urn:nir:regione.sardegna:legge:2018-03-20;1",
            }.items():
                [(_, (legge, anno), numero, data)] = subiti(nota)
                self.assertEqual(a.urn(legge, anno, numero, data), atteso, nota)
        self.assertEqual(subiti("Comma abrogato dal decreto-legge 138/2011"), [])

    @unittest.skipUnless(shutil.which("pdftohtml"), "serve poppler")
    def test_sardinian_pdf(self) -> None:
        righe = [("F2", "L.R. 9 giugno 1989, n. 37 (1).", 60), ("F1", "(1) Pubblicata nel B.U. 17 giugno 1989.", 50),
                 ("F2", "Art. 1", 50), ("F1", "1. Testo in vigore (2) come da lettera (9).", 40),
                 ("F1", "(2) Comma sostituito dalla L.R. 9 febbraio 1994, n. 4.", 40),
                 ("F2", "Art. 2", 60), ("F1", "Altro testo.", 40)]
        y, comandi = 800, []
        for font, testo, salto in righe:
            t = testo.replace("(", "\\(").replace(")", "\\)")
            comandi.append(f"BT /{font} 12 Tf 60 {y} Td ({t}) Tj ET")
            y -= salto
        flusso = "\n".join(comandi)
        font = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica{}>>"
        oggetti = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
                   "<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 850]/Contents 4 0 R/Resources<</Font<</F1 5 0 R/F2 6 0 R>>>>>>",
                   f"<</Length {len(flusso)}>>stream\n{flusso}\nendstream", font.format(""), font.format("-Bold")]
        pdf = "%PDF-1.4\n" + "".join(f"{i} 0 obj{o}endobj\n" for i, o in enumerate(oggetti, 1)) + "trailer<</Root 1 0 R/Size 7>>\n%%EOF"
        with tempfile.NamedTemporaryFile("w", suffix=".pdf", encoding="latin1") as f:
            f.write(pdf)
            f.flush()
            arts, note = articoli_pdf(f.name)
        self.assertEqual(dict(arts), {"1": "1. Testo in vigore come da lettera (9).", "2": "Altro testo."})
        self.assertEqual(note, [("1", "Comma sostituito dalla L.R. 9 febbraio 1994, n. 4.")])

    def test_law_reference_forms(self) -> None:
        for forma in ("L.R. n. 32 del 5 novembre 2014", "L.R. n. 32 del 05.11.2014", "L.R. 5/11/14, n. 32", "L.R. 32 del 5 novembre 2014"):
            self.assertEqual(subiti(distesa(f"Articolo sostituito dall'art. 3 della {forma}")),
                             [("sostituit", (True, 2014), 32, "2014-11-05")], forma)

    def test_lazio_page(self) -> None:
        p = lazio(
            "<div id='dati_legge'><strong>Data BUR</strong> : 20/11/2003</div><h4 id='titolo_contenuto'>Consulta (1)</h4>"
            "<div id='contenuto_legge'><p>L.R. 03 Novembre 2003, n. 36</p><p>Consulta (1)</p><p>Art. 1</p><p>1. Primo comma.</p>"
            "<p>Art. 2</p><p>1. Testo in vigore (2) secondo l'articolo 1 (9).</p><p>Note:</p><p>(1) Pubblicata sul BUR</p>"
            "<p>(2) Comma modificato dall'articolo 77 della legge regionale 17 febbraio 2005, n. 9</p></page>")
        assert p is not None
        # Il rimando (2) si toglie perche esiste la nota, (9) resta perche fa parte del testo
        self.assertEqual(p["arts"], {"1": "1. Primo comma.", "2": "1. Testo in vigore secondo l'articolo 1 (9)."})
        self.assertEqual((p["pubbl"], p["abr"]), ("2003-11-20", None))
        self.assertEqual([a for a, x in p["note"] if "modificato" in x], ["2"])

    def test_index_and_annex(self) -> None:
        indice = ["Art. 1 (Oggetto)", "Art. 2 (Fondi)", "Art. 3 (Entrata in vigore)"]
        corpo = ["Art. 1", "(Oggetto)", "1. Primo.", "Art. 2", "1. Secondo.", "Art. 3", "1. Terzo."]
        statuto = ["Art. 1", "Sede.", "Art. 2", "Organi.", "Art. 3", "Durata."]
        testa, arts = dividi(["Titolo", *indice, *corpo, *statuto])
        self.assertEqual(testa, ["Titolo", *indice])
        self.assertEqual(list(arts), ["1", "2", "3", "allegato 1 art. 1", "allegato 1 art. 2", "allegato 1 art. 3"])
        self.assertEqual(arts["1"], ["(Oggetto)", "1. Primo."])
        self.assertEqual(sorted(reversed(arts), key=unisci.ordine), list(arts))
        # Un articolo citato tra virgolette resta nel testo di quello che lo cita
        self.assertEqual(list(dividi(["Art. 1", "1. E' sostituito:", "\u201cArt. 2", "Nuovo.\u201d", "Art. 2", "1. Fine."])[1]), ["1", "2"])

    def test_dos_accents(self) -> None:
        self.assertEqual(accenti("attivit\u2026 di ricerca, nonch\u0160 altro; omissis\u2026"), "attivit\u00e0 di ricerca, nonch\u00e9 altro; omissis\u2026")
        self.assertEqual(accenti("citt\u00e0 e attivit\u2026 varie, comma\u2026"), "citt\u00e0 e attivit\u00e0 varie, comma\u2026")

    def test_basilicata_page(self) -> None:
        p = basilicata(
            '<span id="MainContent_LblLegge"><p>Legge Regionale 7 agosto 1986, n. 13</p><p>CONSORZI INDUSTRIALI</p>'
            "<p>Bollettino Ufficiale n. 33 del 13 agosto 1986</p><p>TESTO AGGIORNATO E COORDINATO CON: L.R. 21 novembre 1991, n. 26"
            "; L.R. DI ABROGAZIONE TOTALE 29 luglio 1994, n. 32</p><p>__________</p><p>Art. 1</p><p>1. Testo.</p></span><footer>")
        assert p is not None
        self.assertEqual((p["titolo"], p["pubbl"], p["arts"]), ("CONSORZI INDUSTRIALI", "1986-08-13", {"1": "1. Testo."}))
        self.assertEqual(p["abr"], "Legge abrogata dalla L.R. 29 luglio 1994, n. 32")
        self.assertEqual(len(p["note"]), 2)


class CampaniaTest(unittest.TestCase):
    def test_what_a_law_repeals(self) -> None:
        """Quante leggi risultano abrogate per intero."""
        casi = {
            "Le leggi regionali n. 7 del 5 agosto 1972 e n. 10 dell'11 marzo 1974 sono abrogate": 2,
            "Sono abrogate le leggi regionali 11 novembre 1977, n. 61, 27 ottobre 1978, n. 48 e 3 dicembre 1980, n. 74": 3,
            "Sono abrogati l'articolo 20 della legge regionale 11 agosto 2005, n. 15 e la legge regionale 2 maggio 1991, n. 6": 1,
            "Sono abrogate: a) legge regionale 20 marzo 1982, n. 14: articoli 1, 2; b) legge regionale 2 maggio 1991, n. 6": 1,
            "Sono abrogate le norme contenute nelle leggi regionali 26 gennaio 1972, n. 1; 7 marzo 1973, n. 9": 0,
            "La variazione disposta dalla legge regionale 11 dicembre 1980, n. 77, \u00e8 abrogata": 0,
            "\u00c8 abrogata la legge regionale 8 febbraio 1993, n. 9 salvo quanto previsto dall'articolo 3": 0,
            "La legge regionale 27 luglio 2012, n. 24, \u00e8 cos\u00ec modificata: a) i commi 3 e 4 dell'articolo 1 sono abrogati": 0,
            "Sono abrogate: a) legge regionale 30 luglio 1977, n. 40, modificata dalle leggi regionali 4 maggio 1979, n. 20, "
            "28 agosto 1981, n. 62 e 28 marzo 1985, n. 21; b) legge regionale 19 novembre 1977, n. 62": 2,
            "La legge regionale 5/2012 \u00e8 abrogata, con esclusione degli articoli 9 e 10": 0,
            "La legge regionale 19 agosto 1974, n. 41, modificata con legge regionale 21 aprile 1980, n. 22, \u00e8 abrogata": 1,
            "La legge regionale 7 gennaio 1983, n. 10 e tutte le altre disposizioni incompatibili con l'articolo 3, sono abrogate": 1,
        }
        for testo, attese in casi.items():
            self.assertEqual(sum(m[4] for m in modifiche("", {"1": testo})), attese, testo)

    def test_right_law_is_modified(self) -> None:
        casi = {
            "L'articolo 5 della legge regionale 31 agosto 1973, n. 16, come modificato dall'articolo 4 della legge "
            "regionale 4 maggio 1979, n. 24, \u00e8 sostituito dal seguente:": [16],
            "Alla legge regionale 23 ottobre 2007, n. 11 (Dignit\u00e0 sociale. Attuazione della legge 8 novembre 2000, "
            "n. 328) sono aggiunte le parole \u201cdella legge regionale 1 aprile 1990, n. 5\u201d": [11],
        }
        for testo, attese in casi.items():
            self.assertEqual([m[2] for m in modifiche("", {"1": testo})], attese, testo)

    def test_header_beats_site_list(self) -> None:
        h = "n. 64 del 28 Ottobre 2019 Legge regionale 26 ottobre 2019, n. 17. \u201cModifiche alla legge regionale 1 aprile 1990, n. 5\u201d"
        self.assertEqual(testata(h), ("2019-10-26", 17))
        for h, atteso in {
            "n. 11 del 14 Febbraio 2011 LEGGE REGIONALE N. 3 DEL 11 FEBBRAIO 2011 \u201dINTEGRAZIONE ALLA LEGGE REGIONALE 24 NOVEMBRE 2001, N. 14": ("2011-02-11", 3),
            "LEGGE REGIONE N. 23 DEL 14 DICEMBRE 2011 MODIFICHE ALLA LEGGE REGIONALE 15 MARZO 2011, N. 4": ("2011-12-14", 23),
            "REGOLAMENTO 3 luglio 2012, n. 6 Attuazione della legge regionale 19 gennaio 2007, n. 1": ("2012-07-03", 6),
        }.items():
            self.assertEqual(testata(h), atteso, h)
        self.assertEqual(testata("IL CONSIGLIO REGIONALE ha approvato"), (None, None))

    def test_annex_is_not_an_article(self) -> None:
        testo = "\n".join(["LEGGE REGIONALE N. 9 DEL 24/02/1986", "la seguente legge:", "Articolo : 1", "Primo.", "Articolo : 2",
                           "Secondo.", "E' fatto obbligo a chiunque spetti, di osservarla e di farla osservare come legge della",
                           "Regione Campania.", "Tabella delle spese " + "voce importo " * 40])
        _, articoli_letti, _ = documento(testo)
        self.assertEqual(list(articoli_letti), ["1", "2", "allegato 1"])
        self.assertNotIn("importo", articoli_letti["2"])


class CalabriaTest(unittest.TestCase):
    def test_site_hours(self) -> None:
        ora = lambda h, m: datetime(2026, 12, 29, h, m, tzinfo=timezone.utc)  # noqa: E731
        self.assertEqual([in_orario(ora(*x)) for x in ((5, 59), (6, 0), (8, 43), (8, 45), (20, 0))],
                         [False, True, True, False, False])
        self.assertEqual(regole("Request-rate: 1/30  # ogni 5 secondi\r\nVisit-time: 0600-0845  # note\r\n"), (30.0, "0600", "0845"))

    def test_header(self) -> None:
        h = ("Legge regionale 7 luglio 2021, n. 18 Titolo della legge. (BURC n. 55 del 7 luglio 2021) (Testo coordinato con le modifiche "
             "di cui alle seguenti leggi regionali: 28 dicembre 2021, n. 44; 1\u00b0 aprile 2026, n. 11) Art. 1")
        p = testata_calabria(h)
        self.assertEqual((p["data"], p["num"], p["titolo"], p["pubbl"]), ("2021-07-07", 18, "Titolo della legge", "2021-07-07"))
        self.assertEqual([x[2:] for x in coordinate(p["avv"])], [(44, "2021-12-28"), (11, "2026-04-01")])

    def test_notes(self) -> None:
        for nota, azione in {
            "L\u2019art. 2, comma 1, della l.r. 6 maggio 2022, n. 14, sopprime le parole \u201curgenti\u201d.": "soppress",
            "L\u2019art. 1, comma 1, l.r. 6 maggio 2022, n. 14, dopo la parola \u201cculturale\u201d inserisce le seguenti: \u201cx\u201d.": "inserit",
            "Articolo abrogato dall\u2019art. 1, comma 1, della l.r. 6 maggio 2022, n. 14.": "abrogat",
        }.items():
            self.assertEqual(letta(nota), [(azione, (True, 2022), 14, "2022-05-06")], nota)

    def test_quoted_articles_and_annexes(self) -> None:
        self.assertEqual(riportati(["\u201cArt. 6", "testo", "Art. 7", "fine\u201d.", "Art. 4"])[2][0], "\x03")
        self.assertEqual(riportati(["\u201cArt. 6", "fine\u201d.", "Art. 4"])[2], "Art. 4")
        righe = ["Art. 2", "(Entrata in vigore)", "1. La legge entra in vigore il giorno dopo la pubblicazione.", "Tabella A", "voce", "importo"]
        self.assertEqual(fine_legge(righe), 3)


class ToscanaPiemonteTest(unittest.TestCase):
    def test_impossible_dates(self) -> None:
        self.assertEqual([giorno_toscana(x, "1974-05-27") for x in ("--", ".197-46-05", "1974-02-30", "1974-05-01", "1974-06-05")],
                         [None, None, None, None, "1974-06-05"])

    def test_chapter_heading_is_not_article_text(self) -> None:
        self.assertEqual(senza_capo(["", "1. Testo finito.", "CAPO II", "Norme finali"]), ["", "1. Testo finito."])
        for righe in (["", "Programma 01 \u201cIndustria\u201d,", "Titolo 2 \u201cSpese in conto capitale\u201d del bilancio di previsione 2020."],
                      ["", "si applicano le disposizioni di cui al", "capo II del presente titolo."]):
            self.assertEqual(senza_capo(righe), righe)

    def test_piedmont_page(self) -> None:
        """Vale il numero scritto, non quello nascosto nella pagina; gli allegati stanno dopo la firma."""
        html = ('Torna indietro Legge regionale n. 1 <div id="articolato"><a id="art1" name="art1"></a><div class="articolo">Art. 1. Uno</div>'
                '<a id="art1" name="art1"></a><div class="articolo">Art. 2 bis. Due</div><div class="formulafinale">Data</div>'
                '<div class="annessi"><a id="allegatoa" name="allegatoa"></a><div class="annesso"><p>Tabella</p></div></div><p>Note:</p>')
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "legge.html"
            f.write_text(html, encoding="utf-8")
            articoli_letti = pagina(str(f))[0]
        self.assertEqual(articoli_letti, {"1": "Art. 1. Uno", "2bis": "Art. 2 bis. Due", "allegato a": "Tabella"})


class ArchivioUnitoTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        archivio(self.dir / "liguria.db")
        self.db = self.dir / "regioni.sqlite"
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.executescript(unisci.SCHEMA)
        unisci.aggiungi(self.conn, "liguria", self.dir / "liguria.db")
        self.conn.commit()

    def test_changes_and_order(self) -> None:
        righe = self.conn.execute("select n, article, change_type from texts where urn like '%;4' order by n, position").fetchall()
        self.assertEqual(righe, [(0, "1", "initial"), (0, "2", "initial"), (0, "10", "initial"),
                                 (1, "1", "modified"), (1, "2", "removed"), (1, "2 bis", "added"),
                                 (2, "1", "removed"), (2, "2 bis", "removed"), (2, "10", "removed")])
        self.assertEqual(unisci.verifica(self.conn), [])

    def test_verification_sees_missing_text(self) -> None:
        self.conn.execute("delete from texts where n = 0 and article = '10'")
        self.assertTrue(unisci.verifica(self.conn))

    def test_dates(self) -> None:
        self.assertEqual([unisci.giorno(x) for x in ("20240229", "2024-02-30", "1999", None)], ["2024-02-29", None, None, None])

    def test_article_order(self) -> None:
        nomi = ["allegato", "10", "2 bis", "2", "1", "2 ter", "testo"]
        self.assertEqual(sorted(nomi, key=unisci.ordine), ["testo", "1", "2", "2 bis", "2 ter", "10", "allegato"])

    def test_check_rejects_bad_dates(self) -> None:
        self.assertEqual(carica_postgres.controlla(self.conn)["acts"], 2)
        self.conn.execute("update acts set act_date = '2001-02-30'")
        with self.assertRaises(LoadError):
            carica_postgres.controlla(self.conn)

    @unittest.skipUnless(shutil.which("psql") and os.environ.get("TEST_DATABASE_URL"), "serve un Postgres di prova")
    def test_full_load(self) -> None:
        url = os.environ["TEST_DATABASE_URL"]
        esito = carica_postgres.carica(self.db, url, migrazione=True)
        self.assertTrue(esito["passed"], esito)
        with self.assertRaises(LoadError):  # non sovrascrive da solo
            carica_postgres.carica(self.db, url)
        self.assertTrue(carica_postgres.carica(self.db, url, migrazione=True, sostituisci=True)["passed"])
        urn = "urn:nir:regione.liguria:legge:2001-02-03;4"
        for n, atteso in ((0, "1,2,10"), (1, "1,2 bis,10"), (2, "")):
            righe = query(pg_env(url), f"set role anon; select article from law_regional.text_at('{urn}', {n})")
            self.assertEqual(",".join(r[0] for r in righe), atteso)
        with self.assertRaises(LoadError):  # il pubblico legge e basta
            query(pg_env(url), "set role anon; delete from law_regional.acts")


if __name__ == "__main__":
    unittest.main()
