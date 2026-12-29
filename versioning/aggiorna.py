"""Aggiornamento quotidiano degli atti dello Stato: scarica solo cio che e cambiato su Normattiva.

    export DATABASE_URL='postgresql://...'
    python3 -m versioning.aggiorna                       # prova: scarica e confronta, non scrive
    python3 -m versioning.aggiorna --scrivi              # aggiorna il database
    python3 -m versioning.aggiorna --scrivi --completo   # confronta l'intero catalogo (una volta a settimana)

Ogni giro ricontrolla anche i 30 giorni prima dell'ultimo riuscito. Un atto si pubblica solo se supera i controlli,
altrimenti resta com'e e si riprova al giro dopo. La scrittura e una sola transazione: o tutto o niente.
Esce con 0 se tutto e a posto, 2 se qualche atto e rimandato, 1 se l'archivio non e stato toccato per un errore.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from versioning.extract_akn import (
    VersionIndexEntry,
    _row_to_version_entry,
    deduplicate_and_sort_versions,
    parse_act_reference,
)
from versioning.load_postgres import (
    PSQL,
    SCHEMA,
    TABLES,
    LoadError,
    check_source,
    copy_line,
    pg_env,
    query,
)
from versioning.normattiva_api import ActRef, ApiError, Blocked, Client, unpack
from versioning.pipeline import (
    ActWorkerPayload,
    _process_act_worker,
    init_sqlite,
    verify_sqlite,
    write_act_payload,
)

SOURCE = "normattiva"
OVERLAP_DAYS = 30
MAX_ACTS = 300
FIRST_YEAR = 1861
MIGRATION = Path(__file__).parent / "migrations" / "0003_law_sync.sql"
_LOCK = 726_001
_REAL_TAG = re.compile(r"_V\d+$")


@dataclass(slots=True)
class Known:
    """Quello che il database sa gia di un atto."""

    codice: str
    repealed_by: str = ""
    parse_status: str = "ok"
    titolo_vuoto: bool = False
    versions: list[tuple[str, str, str]] = field(default_factory=list)  # (tag, vigenza, impronta)
    sources: set[tuple[int, str, str]] = field(default_factory=set)  # (versione, atto, attendibilita)


@dataclass(slots=True)
class Outcome:
    ref: ActRef
    outcome: str  # added | changed | unchanged | held
    detail: str = ""


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _json_rows(env: dict[str, str], sql: str) -> list[list[Any]]:
    """Righe come array JSON: note e riferimenti possono contenere tabulazioni e a capo."""
    return [json.loads("\t".join(r)) for r in query(env, sql)]


def load_index(env: dict[str, str]) -> dict[tuple[str, str], str]:
    """(codice redazionale, data di Gazzetta) -> codice nel database, che puo avere un suffisso ~anno."""
    rows = query(env, f"select codice, coalesce(gu_date::text, '') from {SCHEMA}.law_acts")
    return {(codice.split("~")[0], gu): codice for codice, gu in rows}


def load_known(env: dict[str, str], codici: list[str]) -> dict[str, Known]:
    if not codici:
        return {}
    listed = ", ".join(map(_quote, codici))
    out = {}
    for codice, repealed_by, status, empty in _json_rows(
            env, f"select json_build_array(codice, repealed_by, parse_status, titolo = '') from {SCHEMA}.law_acts "
                 f"where codice in ({listed})"):
        out[codice] = Known(codice, repealed_by, status, empty)
    for codice, tag, vigenza, digest in _json_rows(
            env, "select json_build_array(act_codice, tag, coalesce(vigenza_date::text, ''), tree_digest) "
                 f"from {SCHEMA}.law_versions where act_codice in ({listed}) order by act_codice, version_seq"):
        out[codice].versions.append((tag, vigenza, digest))
    for codice, seq, urn, confidence in _json_rows(
            env, "select json_build_array(c.act_codice, v.version_seq, s.source_urn, s.confidence) "
                 f"from {SCHEMA}.law_commit_sources s join {SCHEMA}.law_commits c on c.id = s.commit_id "
                 f"join {SCHEMA}.law_versions v on v.id = c.version_id where c.act_codice in ({listed})"):
        out[codice].sources.add((seq, urn, confidence))
    return out


def load_state(env: dict[str, str]) -> tuple[date | None, dict[tuple[str, str], tuple[str, str]], list[ActRef]]:
    """Ultimo giro riuscito, (modifica elaborata, giorno del giro) per atto, atti rimandati."""
    last = query(env, f"select coalesce(max(started_at)::date::text, '') from {SCHEMA}.law_sync_runs "
                      f"where source = '{SOURCE}' and status in ('ok', 'partial')")
    rows = _json_rows(env, "select distinct on (a.codice, a.gu_date) json_build_array(a.codice, a.gu_date, "
                           f"a.outcome, a.source_modified, a.source_ref, r.started_at::date) from {SCHEMA}.law_sync_acts a "
                           f"join {SCHEMA}.law_sync_runs r on r.id = a.run_id where r.source = '{SOURCE}' "
                           "order by a.codice, a.gu_date, a.run_id desc")
    done = {(c, gu): (modified, day) for c, gu, outcome, modified, _, day in rows if outcome != "held"}
    held = [ActRef(**ref) for _, _, outcome, _, ref, _ in rows if outcome == "held"]
    return date.fromisoformat(last[0][0]) if last else None, done, held


def choose(refs: list[ActRef], index: dict[tuple[str, str], str], done: dict[tuple[str, str], tuple[str, str]],
           start: date) -> list[ActRef]:
    """Atti da scaricare: quelli che mancano e quelli modificati dalla data indicata e non ancora elaborati."""
    out: dict[tuple[str, str], ActRef] = {}
    for ref in refs:
        seen = done.get(ref.key)
        new = ref.key not in index
        # La fonte indica solo il giorno: se e lo stesso del nostro giro, dopo puo essere cambiato altro
        changed = ref.modified[:10] >= start.isoformat() and (
            seen is None or ref.modified > seen[0] or ref.modified[:10] >= seen[1])
        if (new or changed) and (ref.key not in out or ref.modified > out[ref.key].modified):
            out[ref.key] = ref
    return sorted(out.values(), key=lambda r: (r.gu_date, r.codice))


def build(ref: ActRef, codice: str, rows: list[dict[str, str]], corpus: Path) -> ActWorkerPayload:
    entries: list[VersionIndexEntry] = [_row_to_version_entry(row, codice, row["storage_path"]) for row in rows]
    return _process_act_worker((codice, deduplicate_and_sort_versions(entries), str(corpus)))


def signature(payload: ActWorkerPayload) -> tuple[list[tuple[str, str]], set[tuple[int, str, str]]]:
    seq = {v[0]: v[3] for v in payload.versions}
    return ([(v[2] or "", v[7]) for v in payload.versions],
            {(seq[c.version_tag], s.source_urn, s.confidence) for c in payload.commits for s in c.sources})


def problem(payload: ActWorkerPayload, known: Known | None, today: date) -> str:
    """Perche l'atto non va pubblicato, o stringa vuota."""
    if payload.status != "ok" or payload.parse_status != "ok":
        errors = "; ".join(e[2] for e in payload.errors if e[4] == "error")
        return f"testo illeggibile: {errors[:300] or payload.parse_status}"
    if any(e[0] == "identity_mismatch" for e in payload.errors):
        return "il file scaricato contiene un altro atto"
    if not payload.current_node_refs:
        return "l'ultima versione e senza testo"
    if known:
        # Le versioni senza _V nel nome sono fotografie del giorno di scaricamento, non della fonte
        before = {vig for tag, vig, _ in known.versions if vig and vig <= today.isoformat() and _REAL_TAG.search(tag)}
        lost = sorted(before - {v[2] for v in payload.versions if v[2]})
        if lost:
            return f"mancano versioni che avevamo gia: {', '.join(lost[:5])}"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "atto.sqlite"
        conn = init_sqlite(path)
        status = write_act_payload(conn, payload)
        conn.close()
        if status != "ok":
            return "scrittura locale non riuscita"
        report = verify_sqlite(path, expected_acts=1)
        if not report["passed"]:
            return f"verifica non superata: {'; '.join(map(str, report.get('failures', [])))[:300]}"
    return ""


def link_sources(env: dict[str, str], payloads: list[ActWorkerPayload]) -> None:
    """Codice redazionale degli atti che hanno deciso le modifiche, cercato nel database e fra gli atti nuovi."""
    keys = {s.act_key for p in payloads for c in p.commits for s in c.sources if s.act_key}
    if not keys:
        return
    dates = ", ".join(_quote(d) for d in sorted({k[1] for k in keys}) if re.fullmatch(r"\d{4}-\d\d-\d\d", d))
    rows = _json_rows(env, f"select json_build_array(codice, frbr_uri, urn) from {SCHEMA}.law_acts "
                           f"where data_atto::text in ({dates or 'null'}) order by codice")
    rows += [[p.codice, p.act_meta[2], p.act_meta[0]] for p in payloads if p.act_meta]
    lookup: dict[tuple[str, str, str], str] = {}
    for codice, *references in rows:
        for reference in references:
            key = parse_act_reference(reference or "")[2]
            if key:
                lookup.setdefault(key, codice)
    for p in payloads:
        for c in p.commits:
            for s in c.sources:
                if s.act_key in lookup:
                    s.source_codice = lookup[s.act_key]


def _copy(out: list[str], table: str, columns: list[str], rows: Any) -> None:
    out.append(f"copy {table} ({', '.join(columns)}) from stdin;\n")
    out.extend(map(copy_line, rows))
    out.append("\\.\n")


def _publish_sql(conn: sqlite3.Connection, payloads: list[ActWorkerPayload]) -> list[str]:
    s, out = SCHEMA, []
    for table, columns in TABLES.items():
        out.append(f"create temp table n_{table} on commit drop as select {', '.join(columns)} from {s}.{table} "
                   "with no data;\n")
        _copy(out, f"n_{table}", columns, conn.execute(f"select {', '.join(columns)} from {table}"))
    # Gli atti nuovi possono essere citati da modifiche gia caricate, finora senza codice
    urns = {(parse_act_reference(p.act_meta[2] or p.act_meta[0])[0], p.codice) for p in payloads if p.act_meta}
    out.append("create temp table n_urns (urn text, codice text) on commit drop;\n")
    _copy(out, "n_urns", ["urn", "codice"], sorted(u for u in urns if u[0]))
    acts = ", ".join(TABLES["law_acts"])
    out.append(f"""
create temp table n_created on commit drop as
  select codice, created_at from {s}.law_acts where codice in (select codice from n_law_acts);
delete from {s}.law_acts where codice in (select codice from n_law_acts);
insert into {s}.law_acts ({acts}, created_at)
  select {', '.join('n.' + c for c in TABLES['law_acts'])}, coalesce(o.created_at, now())
  from n_law_acts n left join n_created o using (codice);
insert into {s}.law_nodes select * from n_law_nodes on conflict (node_hash) do nothing;
""")
    # Gli id locali partono da 1: si spostano dopo l'ultimo usato, senza mai riusarne uno
    with_id = [t for t, c in TABLES.items() if c[0] == "id"]
    out.append("create temp table n_base on commit drop as select " + ", ".join(
        f"nextval(pg_get_serial_sequence('{s}.{t}', 'id')) as {t}" for t in with_id) + ";\n")
    refs = {"version_id": "law_versions", "commit_id": "law_commits", "parent_commit_id": "law_commits"}
    for table in ("law_versions", "law_current_nodes", "law_commits", "law_node_diffs", "law_commit_sources"):
        columns = TABLES[table]
        values = [f"n.{c} + b.{table if c == 'id' else refs[c]}" if c == "id" or c in refs else f"n.{c}" for c in columns]
        overriding = "overriding system value " if table in with_id else ""
        order = " order by n.id" if table in with_id else ""
        out.append(f"insert into {s}.{table} ({', '.join(columns)}) {overriding}"
                   f"select {', '.join(values)} from n_{table} n, n_base b{order};\n")
    for t in with_id:
        out.append(f"select setval(pg_get_serial_sequence('{s}.{t}', 'id'), (select {t} from n_base) + "
                   f"(select coalesce(max(id), 0) from n_{t}));\n")
    out.append(f"update {s}.law_commit_sources c set source_codice = u.codice from n_urns u "
               "where c.source_urn = u.urn and c.source_codice is null;\n")
    by_act = {"law_acts": "codice", "law_versions": "act_codice", "law_current_nodes": "act_codice",
              "law_commits": "act_codice", "law_node_diffs": "act_codice"}
    checks = " or ".join(
        f"(select count(*) from {s}.{t} where {c} in (select codice from n_law_acts)) <> (select count(*) from n_{t})"
        for t, c in by_act.items())
    checks += (f" or (select count(*) from {s}.law_commit_sources where commit_id in (select id from {s}.law_commits "
               "where act_codice in (select codice from n_law_acts))) <> (select count(*) from n_law_commit_sources)")
    out.append(f"do $$ begin if {checks} then raise exception 'righe scritte diverse da quelle preparate'; end if; "
               "end $$;\n")
    return out


def write(env: dict[str, str], run: dict[str, Any], outcomes: list[Outcome], payloads: list[ActWorkerPayload],
          folder: Path) -> None:
    """Pubblica gli atti e il diario del giro in una sola transazione."""
    script = ["begin;\n", f"select pg_advisory_xact_lock({_LOCK});\n"]
    if payloads:
        path = folder / "pubblica.sqlite"
        conn = init_sqlite(path, reset=True)
        try:
            for payload in payloads:
                if write_act_payload(conn, payload) != "ok":
                    raise LoadError(f"{payload.codice}: scrittura locale non riuscita")
            check_source(conn)
            script += _publish_sql(conn, payloads)
        finally:
            conn.close()
    count = Counter(o.outcome for o in outcomes)
    run = run | {"acts_checked": len(outcomes)} | {f"acts_{k}": count[k] for k in ("added", "changed", "unchanged", "held")}
    values = ", ".join("null" if v is None else _quote(str(v)) for v in run.values())
    script.append("create temp table n_run on commit drop as select nextval(pg_get_serial_sequence("
                  f"'{SCHEMA}.law_sync_runs', 'id')) as id;\n"
                  f"insert into {SCHEMA}.law_sync_runs (id, {', '.join(run)}) overriding system value "
                  f"select id, {values} from n_run;\n"
                  f"create temp table n_acts (like {SCHEMA}.law_sync_acts including defaults) on commit drop;\n"
                  "alter table n_acts alter column run_id drop not null;\n")
    columns = ["codice", "gu_date", "outcome", "source_modified", "source_ref", "detail"]
    _copy(script, "n_acts", columns, (
        (o.ref.codice, o.ref.gu_date, o.outcome, o.ref.modified, json.dumps(o.ref.as_dict(), ensure_ascii=False), o.detail)
        for o in outcomes))
    script.append(f"insert into {SCHEMA}.law_sync_acts (run_id, {', '.join(columns)}) "
                  f"select r.id, {', '.join('a.' + c for c in columns)} from n_acts a, n_run r;\ncommit;\n")
    r = subprocess.run([*PSQL, "-f", "-"], input="".join(script).encode(), env=env, capture_output=True)
    if r.returncode:
        raise LoadError(r.stderr.decode(errors="replace").strip()[:1000])


def process(client: Client, env: dict[str, str], refs: list[ActRef], index: dict[tuple[str, str], str], folder: Path,
            today: date) -> tuple[list[Outcome], list[ActWorkerPayload]]:
    codici_noti = {c.split("~")[0] for c in index.values()}
    known = load_known(env, [index[r.key] for r in refs if r.key in index])
    outcomes, payloads, stopped = [], [], ""
    for i, ref in enumerate(refs, 1):
        print(f"[{i}/{len(refs)}] {ref.codice} del {ref.gu_date}", file=sys.stderr, flush=True)
        if stopped:
            outcomes.append(Outcome(ref, "held", stopped))
            continue
        old = known.get(index.get(ref.key, ""))
        if old is None and ref.codice in codici_noti:
            outcomes.append(Outcome(ref, "held", "codice gia usato da un atto con un'altra data di Gazzetta: da guardare"))
            continue
        codice = old.codice if old else ref.codice
        try:
            payload = build(ref, codice, unpack(client.export(ref), ref, folder), folder)
        except Blocked as exc:
            stopped = str(exc)
            outcomes.append(Outcome(ref, "held", stopped))
            continue
        except ApiError as exc:
            outcomes.append(Outcome(ref, "held", str(exc)))
            continue
        why = problem(payload, old, today)
        if why:
            outcomes.append(Outcome(ref, "held", why))
            continue
        if old and old.repealed_by == "elenco" and not payload.repealed_by:
            payload.repealed_by = "elenco"
        versions, sources = signature(payload)
        if old and old.parse_status == "ok" and not (old.titolo_vuoto and payload.act_meta[6]) and (
                (versions, sources, payload.repealed_by)
                == ([(v[1], v[2]) for v in old.versions], old.sources, old.repealed_by)):
            outcomes.append(Outcome(ref, "unchanged"))
            continue
        payloads.append(payload)
        n = len(versions) - (len(old.versions) if old else 0)
        detail = f"{len(versions)} versioni" if not old else f"{n} versioni in piu" if n > 0 else "testo o collegamenti rivisti"
        outcomes.append(Outcome(ref, "changed" if old else "added", detail))
    link_sources(env, payloads)
    return outcomes, payloads


def update(url: str, folder: Path, *, since: date | None = None, full: bool = False, scrivi: bool = False,
           max_acts: int = MAX_ACTS, client: Client | None = None, now: datetime | None = None) -> dict[str, Any]:
    env, client = pg_env(url), client or Client()
    now = now or datetime.now(timezone.utc)
    today = now.date()
    if scrivi:
        r = subprocess.run([*PSQL, "-1", "-f", str(MIGRATION)], env=env, capture_output=True, text=True)
        if r.returncode:
            raise LoadError(f"migrazione: {r.stderr.strip()[:1000]}")
    ready = query(env, f"select to_regclass('{SCHEMA}.law_sync_runs') is not null")[0][0] == "t"
    last, done, held = load_state(env) if ready else (None, {}, [])
    index = load_index(env)
    if not index:
        raise LoadError("il database e vuoto: prima va caricato l'archivio completo")
    if since is None:
        if last is None:
            raise LoadError("primo giro: indicare con --dal la data dell'archivio caricato")
        since = last - timedelta(days=OVERLAP_DAYS)
    run: dict[str, Any] = {"source": SOURCE, "started_at": now.isoformat(), "window_from": since, "window_to": today}
    outcomes: list[Outcome] = []
    payloads: list[ActWorkerPayload] = []
    message, total = "", None
    try:
        refs = client.updated(since, today)
        # Gli atti nuovi non stanno sempre fra gli aggiornati: si cercano nel catalogo dell'anno e del precedente
        catalog = client.catalog(FIRST_YEAR if full else min(since.year, today.year - 1), today.year)
        total = client.total()
        chosen = choose([*refs, *catalog], index, done, since)
        keys = {r.key for r in chosen}
        chosen += [r for r in held if r.key not in keys]
        if len(chosen) > max_acts:
            raise ApiError(f"{len(chosen)} atti da aggiornare, oltre il limite di {max_acts}: "
                           "controllare e rilanciare con --max-atti")
        outcomes, payloads = process(client, env, chosen, index, folder, today)
        if full:
            missing = len(index.keys() - {r.key for r in catalog})
            message = f"{missing} atti del database non sono nel catalogo della fonte" if missing else ""
        status = "partial" if any(o.outcome == "held" for o in outcomes) else "ok"
    except ApiError as exc:
        # Senza elenco affidabile non si sa che cosa manca: l'archivio resta com'e e la finestra non avanza
        status, message, outcomes, payloads = "error", str(exc), [], []
    run |= {"status": status, "source_total": total, "message": message[:1000]}
    if scrivi:
        write(env, run, outcomes, payloads, folder)
    return {
        **{k: str(v) if isinstance(v, date) else v for k, v in run.items()}, "scritto": scrivi,
        "conteggi": dict(Counter(o.outcome for o in outcomes)), "atti_nel_database": len(index),
        "atti": [{"codice": o.ref.codice, "gu_date": o.ref.gu_date, "tipo": o.ref.tipo, "esito": o.outcome,
                  "dettaglio": o.detail} for o in outcomes],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scrivi", action="store_true", help="senza questa opzione il database non cambia")
    ap.add_argument("--completo", action="store_true", help="confronta l'intero catalogo, non solo gli ultimi due anni")
    ap.add_argument("--dal", type=date.fromisoformat, help="data da cui cercare le modifiche (serve al primo giro)")
    ap.add_argument("--max-atti", type=int, default=MAX_ACTS, help=f"oltre questo numero si ferma (default {MAX_ACTS})")
    ap.add_argument("--report-out", type=Path)
    args = ap.parse_args()
    url = os.environ.get("DATABASE_URL")
    if not url:
        ap.error("manca la variabile DATABASE_URL")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            report = update(url, Path(tmp), since=args.dal, full=args.completo, scrivi=args.scrivi, max_acts=args.max_atti)
    except LoadError as exc:
        print(f"ERRORE: {exc}", file=sys.stderr)
        return 1
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report_out:
        args.report_out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return {"ok": 0, "partial": 2}.get(report["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
