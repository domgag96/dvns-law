"""Unisce gli archivi delle singole Regioni in un solo file SQLite, con le stesse tabelle dello schema law_regional.

    python3 -m versioning.regioni.unisci --out regioni.sqlite umbria=umbria.db liguria=liguria.db

Prima di finire ricostruisce ogni versione e confronta il risultato con l'archivio di partenza.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

FONTI = json.loads((Path(__file__).parent / "fonti.json").read_text(encoding="utf-8"))
SCHEMA = """
create table sources(region text primary key, name text, url text, license text, terms text, downloaded_on text);
create table acts(urn text primary key, region text, act_type text, act_date text, number text, title text,
  published_on text, repealed int, has_text int);
create table versions(urn text, n int, valid_from text, date_certain int, article_count int, version_type text,
  site_note text, primary key(urn, n));
create table texts(urn text, n int, article text, position int, change_type text, body text, primary key(urn, article, n));
create table links(id integer primary key, region text, source_urn text, target_urn text, event_date text, action text,
  version_n int, origin text, doubtful int);
create table notes(id integer primary key, urn text, article text, action text, source_urn text, effective_date text,
  previous_text text, note text);
"""
ORIGINE = {"versione": "version", "nota": "note", "nota della legge che modifica": "modifying_act_note",
           "testo della legge che modifica": "modifying_act_text"}
SUFFISSI = {s: i for i, s in enumerate(
    "bis ter quater quinquies sexies septies octies novies decies undecies duodecies terdecies quaterdecies".split(), 1)}


def giorno(valore: str | None) -> str | None:
    """Data ISO valida, oppure None. L'Umbria scrive AAAAMMGG."""
    v = re.sub(r"^(\d{4})(\d\d)(\d\d)$", r"\1-\2-\3", valore or "")
    try:
        return date.fromisoformat(v).isoformat() if len(v) == 10 else None
    except ValueError:
        return None


def ordine(articolo: str) -> tuple:
    """1, 2, 2 bis, 10, poi gli allegati."""
    a = re.sub(r"^(?:art|articolo)[\W_]*", "", articolo.lower())
    m = re.match(r"(\d+)\W*([a-z]+)?", a)
    if x := re.match(r"allegato (\d+) art\. (\d+)\W*([a-z]+)?", a):
        return (2, int(x[1]), int(x[2]) * 100 + SUFFISSI.get(x[3] or "", 0), a)
    if not m:
        return (0 if a in ("testo", "unico") else 2, 0, 0, a)
    return (1, int(m[1]), SUFFISSI.get(m[2] or "", 0 if not m[2] else 50), a)


def colonne(c: sqlite3.Connection, tabella: str) -> set[str]:
    return {r[1] for r in c.execute(f"pragma table_info({tabella})")}


def pulito(t: str | None) -> str | None:
    return t.replace("\x00", "") if isinstance(t, str) else t


def aggiungi(out: sqlite3.Connection, regione: str, percorso: Path) -> dict:
    src = sqlite3.connect(f"file:{percorso}?mode=ro", uri=True)
    f = FONTI[regione]
    out.execute("insert into sources values(?,?,?,?,?,?)",
                (regione, f["nome"], f["sito"], f.get("licenza"), f["condizioni"], f["scaricato_il"]))
    ca, cv, cl = colonne(src, "atti"), colonne(src, "versioni"), colonne(src, "collegamenti")
    col = lambda c, insieme, altro="null": c if c in insieme else altro  # noqa: E731
    for urn, tipo, data, numero, titolo, pubblicata, abrogato in src.execute(
            f"select urn, tipo, data, numero, titolo, {col('pubblicata', ca)}, abrogato from atti order by urn"):
        ha = src.execute("select max(articoli) from versioni where urn = ?", (urn,)).fetchone()[0]
        out.execute("insert into acts values(?,?,?,?,?,?,?,?,?)",
                    (urn, regione, tipo, giorno(data), numero, pulito(titolo), giorno(pubblicata), int(bool(int(abrogato or 0))),
                     int(bool(ha))))
    for urn, n, data, certa, articoli, tipo, nota in src.execute(
            f"select urn, n, data, {col('data_certa', cv, '1')}, articoli, tipo, {col('nota_del_sito', cv)} "
            "from versioni order by urn, n"):
        g = giorno(data)
        out.execute("insert into versions values(?,?,?,?,?,?,?)",
                    (urn, n, g, int(bool(certa) and g is not None), articoli, tipo, pulito(nota)))
    pos: dict[tuple[str, str], int] = {}
    vivi: set[str] = set()
    corrente = None
    blocco: list[tuple] = []

    def scrivi(righe: list[tuple]) -> None:
        nonlocal vivi, corrente
        for urn, n, articolo, testo in sorted(righe, key=lambda r: (ordine(r[2]), r[4]) if len(r) > 4 else ordine(r[2])):
            if urn != corrente:
                corrente, vivi = urn, set()
            if testo is None:
                tipo = "removed"
            else:
                tipo = "initial" if n == 0 else "modified" if articolo in vivi else "added"
            out.execute("insert into texts values(?,?,?,?,?,?)", (urn, n, articolo, pos[urn, articolo], tipo, pulito(testo)))
            vivi.discard(articolo) if testo is None else vivi.add(articolo)

    # La posizione vale per tutto l'atto: gli articoli aggiunti dopo finiscono al loro posto
    for urn, in src.execute("select distinct urn from testi"):
        nomi = [r[0] for r in src.execute("select articolo from testi where urn = ? group by articolo", (urn,))]
        for i, a in enumerate(sorted(nomi, key=ordine)):
            pos[urn, a] = i
    chiave = None
    for riga in src.execute("select urn, n, articolo, testo from testi order by urn, n"):
        if riga[:2] != chiave:
            scrivi(blocco)
            blocco, chiave = [], riga[:2]
        blocco.append(riga)
    scrivi(blocco)
    for da, a, data, tipo, n, origine, dubbio in src.execute(
            f"select da, a, data, tipo, n, {col('origine', cl)}, {col('dubbio', cl, '0')} from collegamenti "
            "group by 1, 2, 3, 4, 5, 6 order by 2, 5, 1, 4"):
        out.execute("insert into links(region, source_urn, target_urn, event_date, action, version_n, origin, doubtful) "
                    "values(?,?,?,?,?,?,?,?)", (regione, da, a, giorno(data), tipo, n,
                                               ORIGINE.get(origine) or ("version" if n is not None else "note"), dubbio))
    if colonne(src, "note"):
        for r in src.execute("select urn, articolo, azione, da, decorrenza, testo_precedente, nota from note"):
            out.execute("insert into notes(urn, article, action, source_urn, effective_date, previous_text, note) "
                        "values(?,?,?,?,?,?,?)", (*r[:4], giorno(r[4]), pulito(r[5]), pulito(r[6])))
    src.close()
    return {t: out.execute(q, (regione,)).fetchone()[0] for t, q in {
        "atti": "select count(*) from acts where region = ?",
        "versioni": "select count(*) from versions join acts using(urn) where region = ?",
        "collegamenti": "select count(*) from links where region = ?",
        "note": "select count(*) from notes join acts using(urn) where region = ?"}.items()}


def verifica(out: sqlite3.Connection) -> list[str]:
    """Ogni versione ricostruita deve avere il numero di articoli dichiarato e cambiamenti coerenti."""
    errori = []
    testi: dict[tuple[str, int], list[tuple[str, str]]] = {}
    for urn, n, articolo, tipo in out.execute("select urn, n, article, change_type from texts"):
        testi.setdefault((urn, n), []).append((articolo, tipo))
    vivi: set[str] = set()
    for urn, n, attesi in out.execute("select urn, n, article_count from versions order by urn, n").fetchall():
        if n == 0:
            vivi = set()
        for articolo, tipo in testi.pop((urn, n), []):
            if (tipo in ("modified", "removed")) != (articolo in vivi):
                errori.append(f"{urn} versione {n}: {tipo} non coerente per l'articolo {articolo}")
            vivi.discard(articolo) if tipo == "removed" else vivi.add(articolo)
        if len(vivi) != attesi:
            errori.append(f"{urn} versione {n}: {len(vivi)} articoli, attesi {attesi}")
    errori += [f"testo senza versione: {k}" for k in testi]
    return errori


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("archivi", nargs="+", metavar="regione=file.db")
    args = ap.parse_args()
    if args.out.exists():
        ap.error(f"esiste gia: {args.out}")
    out = sqlite3.connect(args.out)
    out.executescript(SCHEMA)
    righe = {}
    for x in args.archivi:
        regione, _, percorso = x.partition("=")
        righe[regione] = aggiungi(out, regione, Path(percorso))
    # Una legge non puo modificarne una piu recente, ne se stessa: errore della fonte, il collegamento resta ma segnato
    out.execute("update links set doubtful = source_urn = target_urn or exists(select 1 from acts s, acts t where "
                "s.urn = source_urn and t.urn = target_urn and s.act_date < t.act_date)")
    out.commit()
    errori = verifica(out)
    print(json.dumps({"passed": not errori, "regioni": righe, "errori": errori[:20]}, ensure_ascii=False, indent=2))
    return 1 if errori else 0


if __name__ == "__main__":
    raise SystemExit(main())
