"""Carica l'archivio unito delle Regioni nello schema law_regional, con COPY tramite psql.

    python3 -m versioning.regioni.carica_postgres --sqlite regioni.sqlite --check
    DATABASE_URL='postgresql://...' python3 -m versioning.regioni.carica_postgres --sqlite regioni.sqlite --apply-migration

Tutto avviene in una sola transazione: se si interrompe non resta niente. Se lo schema contiene gia dati si ferma,
a meno di --replace, che svuota e ricarica nella stessa transazione. Non tocca mai lo schema law_versioning.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from versioning.load_postgres import PSQL, LoadError, copy_line, pg_env, query

SCHEMA = "law_regional"
MIGRATION = Path(__file__).parent.parent / "migrations" / "0002_law_regional.sql"
TABLES = {
    "sources": ["region", "name", "url", "license", "terms", "downloaded_on"],
    "acts": ["urn", "region", "act_type", "act_date", "number", "title", "published_on", "repealed", "has_text"],
    "versions": ["urn", "n", "valid_from", "date_certain", "article_count", "version_type", "site_note"],
    "texts": ["urn", "n", "article", "position", "change_type", "body"],
    "links": ["id", "region", "source_urn", "target_urn", "event_date", "action", "version_n", "origin", "doubtful"],
    "notes": ["id", "urn", "article", "action", "source_urn", "effective_date", "previous_text", "note"],
}
DATE = {"downloaded_on", "act_date", "published_on", "valid_from", "event_date", "effective_date"}


def controlla(conn: sqlite3.Connection) -> dict[str, int]:
    righe, problemi = {}, []
    for t, cols in TABLES.items():
        prove = [f"sum({c} is not null and date({c}) is not {c})" if c in DATE
                 else f"sum(typeof({c}) = 'text' and instr({c}, char(0)) > 0)" for c in cols]
        totale, *male = conn.execute(f"select count(*), {', '.join(prove)} from {t}").fetchone()
        righe[t] = totale
        problemi += [f"{t}.{c}: {n} valori non validi" for c, n in zip(cols, male) if n]
    if not righe["acts"]:
        problemi.append("nessun atto")
    if problemi:
        raise LoadError("; ".join(problemi))
    return righe


def impronta_testi(conn: sqlite3.Connection) -> dict[str, str]:
    """md5 di tutti i testi, Regione per Regione: la stessa somma si calcola su Postgres."""
    somme: dict[str, int] = {}
    for r, *campi in conn.execute(
            "select a.region, t.urn, t.n, t.article, t.position, t.change_type, coalesce(t.body, '') "
            "from texts t join acts a using(urn)"):
        h = hashlib.md5("\x1f".join(map(str, campi)).encode()).hexdigest()
        somme[r] = somme.get(r, 0) + int(h[:12], 16)
    return {r: str(s) for r, s in somme.items()}


SQL_IMPRONTA = f"""select a.region, sum(('x' || substr(md5(concat_ws(E'\\x1f', t.urn, t.n, t.article, t.position,
  t.change_type, coalesce(t.body, ''))), 1, 12))::bit(48)::bigint)
from {SCHEMA}.texts t join {SCHEMA}.acts a using (urn) group by 1"""


def carica(percorso: Path, url: str, *, migrazione: bool = False, sostituisci: bool = False) -> dict:
    env = pg_env(url)
    conn = sqlite3.connect(f"file:{percorso}?mode=ro", uri=True)
    attese = controlla(conn)
    if migrazione:
        r = subprocess.run([*PSQL, "-1", "-f", str(MIGRATION)], env=env, capture_output=True, text=True)
        if r.returncode:
            raise LoadError(f"migrazione: {r.stderr.strip()[:1000]}")
    conta = " union all ".join(f"select '{t}', count(*) from {SCHEMA}.{t}" for t in TABLES)
    if any(int(n) for _, n in query(env, conta)) and not sostituisci:
        raise LoadError("law_regional contiene gia dati: per sostituirli serve --replace")
    p = subprocess.Popen([*PSQL, "-f", "-"], env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE)
    assert p.stdin is not None and p.stderr is not None
    try:
        p.stdin.write(b"begin;\n")
        if sostituisci:
            p.stdin.write(f"truncate {', '.join(f'{SCHEMA}.{t}' for t in TABLES)};\n".encode())
        for t, cols in TABLES.items():
            elenco = ", ".join(cols)
            p.stdin.write(f"copy {SCHEMA}.{t} ({elenco}) from stdin;\n".encode())
            cur = conn.execute(f"select {elenco} from {t}")
            while blocco := cur.fetchmany(2000):
                p.stdin.write("".join(map(copy_line, blocco)).encode())
            p.stdin.write(b"\\.\n")
        p.stdin.write(b"commit;\n")
        p.stdin.close()
    except BrokenPipeError:
        pass  # il motivo e in stderr
    except BaseException:
        p.kill()
        raise
    err = p.stderr.read().decode(errors="replace")
    p.stderr.close()
    if p.wait():
        raise LoadError(err.strip()[:1000])
    query(env, "\n".join(f"analyze {SCHEMA}.{t};" for t in TABLES))
    caricate = {t: int(n) for t, n in query(env, conta)}
    uguali = dict(map(tuple, query(env, SQL_IMPRONTA))) == impronta_testi(conn)
    conn.close()
    spazio = query(env, "select relname, pg_total_relation_size(c.oid) from pg_class c join pg_namespace n "
                        f"on n.oid = relnamespace where nspname = '{SCHEMA}' and relkind = 'r' order by 1")
    mb = {t: round(int(b) / 2**20, 1) for t, b in spazio}
    return {"passed": caricate == attese and uguali, "righe_attese": attese, "righe_caricate": caricate,
            "testi_uguali": uguali, "spazio_mb": mb, "totale_mb": round(sum(mb.values()), 1)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sqlite", type=Path, required=True)
    ap.add_argument("--check", action="store_true", help="controlla solo il file, senza connettersi")
    ap.add_argument("--apply-migration", action="store_true")
    ap.add_argument("--replace", action="store_true", help="svuota law_regional e ricarica")
    args = ap.parse_args()
    if not args.sqlite.is_file():
        ap.error(f"file non trovato: {args.sqlite}")
    try:
        if args.check:
            esito = {"passed": True, "righe": controlla(sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True))}
        else:
            url = os.environ.get("DATABASE_URL")
            if not url:
                ap.error("manca la variabile DATABASE_URL")
            esito = carica(args.sqlite, url, migrazione=args.apply_migration, sostituisci=args.replace)
    except LoadError as exc:
        print(f"ERRORE: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(esito, ensure_ascii=False, indent=2))
    return 0 if esito["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
