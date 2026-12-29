"""Aggiornamento settimanale delle leggi regionali: si riscaricano solo le leggi che possono essere cambiate.

    export DATABASE_URL='postgresql://...'
    python3 -m versioning.regioni.aggiorna umbria              # prova: scarica e confronta, non scrive
    python3 -m versioning.regioni.aggiorna umbria --scrivi     # aggiorna il database

I siti delle Regioni non dicono che cosa hanno modificato. A ogni giro si riscaricano le leggi nuove, quelle citate dalle
leggi degli ultimi mesi, quelle rimandate al giro prima e, a turno, un tredicesimo dell'archivio: cosi ogni legge viene
ricontrollata almeno ogni tre mesi. Una legge si pubblica solo se supera i controlli, altrimenti resta com'e e si riprova
al giro dopo. La scrittura e una sola transazione. Se il sito rifiuta la connessione il giro finisce li, senza insistere.
Dove il sito tiene solo il testo in vigore (Basilicata, Lazio), quando il testo cambia quello di prima resta come versione.
Esce con 0 se tutto e a posto, 2 se qualche legge e rimandata, 1 se l'archivio non e stato toccato per un errore.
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
import zlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from versioning.load_postgres import PSQL, LoadError, copy_line, pg_env, query
from versioning.regioni.archivio import norma
from versioning.regioni.carica_postgres import SCHEMA, TABLES
from versioning.regioni.rete import Rifiutato, Sito
from versioning.regioni.rinvii import Generica, leggi_in
from versioning.regioni.siti import FONTI, Atto, ElencoIllegibile, Fonte, chiave
from versioning.regioni.unisci import SCHEMA as SCHEMA_LOCALE
from versioning.regioni.unisci import aggiungi, ordine, verifica

MIGRAZIONE = Path(__file__).parent.parent / "migrations" / "0004_regional_sync.sql"
TURNI = 13  # settimane per ricontrollare tutto l'archivio
RECENTI = 120  # giorni in cui una legge nuova puo ancora cambiare il testo di quelle che cita
MAX_ATTI = 1200
_LOCK = 726_002
# I collegamenti letti nella legge modificata appartengono a lei, quelli letti nella legge che modifica alla seconda
DI_CHI_CAMBIA = ("version", "note")
DI_CHI_MODIFICA = ("modifying_act_note", "modifying_act_text")
COLONNE = {
    "versions": TABLES["versions"][1:],
    "texts": TABLES["texts"][1:],
    "links": TABLES["links"][2:-1],
    "notes": TABLES["notes"][2:],
}
BOOLEANE = {"repealed", "has_text", "date_certain"}


@dataclass(slots=True)
class Legge:
    """Tutto quello che l'archivio dice di una legge, senza gli id."""

    atto: list[Any]
    versions: list[list[Any]] = field(default_factory=list)
    texts: list[list[Any]] = field(default_factory=list)
    links: list[list[Any]] = field(default_factory=list)
    notes: list[list[Any]] = field(default_factory=list)

    def ordinata(self) -> Legge:
        for nome in COLONNE:
            setattr(self, nome, sorted(getattr(self, nome), key=lambda r: [(x is not None, str(x)) for x in r]))
        return self

    @property
    def abrogata(self) -> bool:
        return bool(self.atto[TABLES["acts"].index("repealed")])

    def testo(self) -> dict[str, str]:
        """Gli articoli all'ultima versione."""
        out: dict[str, str] = {}
        for n, articolo, _, _, corpo in sorted(self.texts, key=lambda r: r[0]):
            out.pop(articolo, None)
            if corpo is not None:
                out[articolo] = corpo
        return out


@dataclass(slots=True)
class Esito:
    urn: str
    motivo: str
    esito: str  # added | changed | unchanged | held
    dettaglio: str = ""


def _q(x: str) -> str:
    return "'" + x.replace("'", "''") + "'"


def _righe(env: dict[str, str], sql: str) -> list[list[Any]]:
    return [json.loads("\t".join(r)) for r in query(env, sql)]


def _campi(colonne: list[str], prefisso: str = "") -> str:
    return ", ".join(f"{prefisso}{c}" + ("::int" if c in BOOLEANE else "") for c in colonne)


def leggi_noti(env: dict[str, str], regione: str) -> dict[str, Atto]:
    righe = _righe(env, f"select json_build_array(urn, act_type, act_date, coalesce(number, ''), coalesce(title, ''), "
                        f"published_on, repealed, has_text) from {SCHEMA}.acts where region = {_q(regione)}")
    return {r[0]: Atto(*r) for r in righe}


def scrivi_noti(fonte: Fonte, percorso: Path) -> None:
    """L'indice che i costruttori usano per riconoscere le leggi citate."""
    righe = [[a.urn, a.tipo == "legge", a.anno, fonte.numero(a), a.data, a.pubblicata]
             for a in fonte.noti.values() if a.numero]
    percorso.write_text(json.dumps(sorted(righe, key=lambda r: r[0])), encoding="utf8")


def leggi_archivio(env: dict[str, str], urns: list[str]) -> dict[str, Legge]:
    """Le leggi come sono nel database."""
    if not urns:
        return {}
    lista = ", ".join(map(_q, urns))
    out = {r[0]: Legge(r) for r in _righe(
        env, f"select json_build_array({_campi(TABLES['acts'])}) from {SCHEMA}.acts where urn in ({lista})")}
    for t in ("versions", "texts", "notes"):
        for urn, *r in _righe(env, f"select json_build_array(urn, {_campi(COLONNE[t])}) from {SCHEMA}.{t} "
                                   f"where urn in ({lista})"):
            getattr(out[urn], t).append(r)
    for di, lato in ((DI_CHI_CAMBIA, 1), (DI_CHI_MODIFICA, 0)):
        for r in _righe(env, f"select json_build_array({_campi(COLONNE['links'])}) from {SCHEMA}.links "
                             f"where {('source_urn', 'target_urn')[lato]} in ({lista}) and origin in {di}"):
            out[r[lato]].links.append(r)
    return {u: x.ordinata() for u, x in out.items()}


def leggi_locale(c: sqlite3.Connection) -> dict[str, Legge]:
    """Le stesse cose dal file appena ricostruito."""
    out = {r[0]: Legge(list(r)) for r in c.execute(f"select {', '.join(TABLES['acts'])} from acts")}
    for t in ("versions", "texts", "notes"):
        for urn, *r in c.execute(f"select urn, {', '.join(COLONNE[t])} from {t}"):
            getattr(out[urn], t).append(r)
    for r in c.execute(f"select {', '.join(COLONNE['links'])} from links"):
        proprietaria = out.get(r[1] if r[COLONNE["links"].index("origin")] in DI_CHI_CAMBIA else r[0])
        if proprietaria:
            proprietaria.links.append(list(r))
    return {u: x.ordinata() for u, x in out.items()}


def con_storia(vecchia: Legge, nuova: Legge, noti: dict[str, Atto]) -> Legge:
    """Il sito ha solo il testo in vigore: se e cambiato si aggiunge una versione, senza perdere quelle di prima."""
    prima, dopo = vecchia.testo(), nuova.testo()
    if not vecchia.texts:
        return nuova
    cambiati = sorted(x for x in prima.keys() | dopo.keys() if norma(prima.get(x)) != norma(dopo.get(x))
                      or (x in prima) != (x in dopo))
    versioni = [list(v) for v in vecchia.versions]
    testi = [list(t) for t in vecchia.texts]
    storici = [r for r in vecchia.links if r[COLONNE["links"].index("origin")] == "version"]
    if cambiati:
        fonti = lambda x: {r[0] for r in x.links if r[1] == x.atto[0] and r[5] == "note"}  # noqa: E731
        nuove = sorted(fonti(nuova) - fonti(vecchia))
        giorni = [noti[u].pubblicata or noti[u].data for u in nuove if u in noti]
        giorno = max((g for g in giorni if g), default=None)
        n = max(v[0] for v in versioni) + 1
        tipo = "abrogazione" if not dopo else "modifica" if nuove else "testo rivisto dal sito"
        versioni.append([n, giorno, 0, len(dopo), tipo, None])
        testi += [[n, x, 0, "removed" if x not in dopo else "modified" if x in prima else "added", dopo.get(x)]
                  for x in cambiati]
        storici += [[u, nuova.atto[0], giorno, tipo, n, "version"] for u in nuove]
        posto = {x: i for i, x in enumerate(sorted({t[1] for t in testi}, key=ordine))}
        for t in testi:
            t[2] = posto[t[1]]
    altri = [r for r in nuova.links if r[COLONNE["links"].index("origin")] != "version"]
    return Legge(nuova.atto, versioni, testi, altri + storici, nuova.notes).ordinata()


def problema(vecchia: Legge | None, nuova: Legge) -> str:
    """Perche la legge non va pubblicata, o stringa vuota."""
    if not vecchia:
        return ""
    if vecchia.testo() and not nuova.testo() and not nuova.abrogata:
        return "il testo e sparito dal sito ma la legge non risulta abrogata"
    perse = {v[1] for v in vecchia.versions if v[1] and v[2]} - {v[1] for v in nuova.versions}
    if perse:
        return f"mancano versioni che avevamo gia: {', '.join(sorted(perse)[:5])}"
    return ""


def citate(testi: list[str], noti: dict[str, Atto]) -> set[str]:
    """Le leggi della Regione nominate in questi testi."""
    indice: dict[tuple[bool, int, str], list[Atto]] = {}
    for a in noti.values():
        indice.setdefault((a.tipo.startswith("legge"), a.anno, a.numero), []).append(a)
    out = set()
    for t in testi:
        for _, legge, anno, n, data in leggi_in(t):
            for a in indice.get((bool(legge), anno, str(n)), []):
                if not isinstance(legge, Generica) or a.data == data:
                    out.add(a.urn)
    return out


def di_turno(urn: str, oggi: date) -> bool:
    return zlib.crc32(urn.encode()) % TURNI == oggi.toordinal() // 7 % TURNI


def scegli(fonte: Fonte, env: dict[str, str], pronto: bool) -> tuple[dict[str, str], dict[str, str]]:
    """({urn: motivo} da riscaricare subito, {urn: motivo} a turno)"""
    noti, oggi = fonte.noti, fonte.oggi
    note = {chiave(u) for u in noti}
    subito: dict[str, str] = {}
    for u in sorted(fonte.recenti()):
        if u in noti:
            if fonte.segnala:
                subito[u] = "segnalata dal sito"
        elif chiave(u) in note:
            if not fonte.urn_certi or re.search(r":\d{4};", u):
                continue  # l'elenco non da la data esatta: e una legge che abbiamo
            fonte.avvisi.append(f"{u}: anno e numero di una legge che abbiamo con un'altra data")
        else:
            subito[u] = "nuova"
    if pronto:
        for (u,) in _righe(env, "select json_build_array(x.urn) from (select distinct on (a.urn) a.urn, a.outcome "
                                f"from {SCHEMA}.sync_acts a join {SCHEMA}.sync_runs r on r.id = a.run_id "
                                f"where r.region = {_q(fonte.regione)} order by a.urn, a.run_id desc) x "
                                "where x.outcome = 'held'"):
            if u in noti or u in subito:
                subito.setdefault(u, "rimandata")
    if not fonte.a_turno:
        return subito, {}
    dal = (oggi - timedelta(days=RECENTI)).isoformat()
    anno_fa = (oggi - timedelta(days=365)).isoformat()
    for u, a in noti.items():
        if a.data and (a.data >= dal or a.data >= anno_fa and not a.ha_testo and not a.abrogato):
            subito.setdefault(u, "recente")
    testi = [r[0] for r in _righe(env, f"select json_build_array(t.body) from {SCHEMA}.texts t join {SCHEMA}.acts a "
                                       f"using (urn) where a.region = {_q(fonte.regione)} and a.act_date >= '{dal}' "
                                       "and t.body is not null")]
    for u in sorted(citate(testi, noti)):
        subito.setdefault(u, "citata da una legge recente")
    return subito, {u: "a turno" for u in sorted(noti) if di_turno(u, oggi) and u not in subito}


def scarica(fonte: Fonte, scelte: dict[str, str]) -> tuple[list[str], list[Esito], str]:
    """(arrivate, rimandate, motivo per cui il sito ci ha fermati)"""
    arrivate, rimandate = [], []
    fermo = ""
    for i, (u, motivo) in enumerate(scelte.items(), 1):
        if i % 50 == 1:
            print(f"[{i}/{len(scelte)}] {u}", file=sys.stderr, flush=True)
        manca = fermo
        if not fermo:
            try:
                manca = fonte.scarica(u)
            except Rifiutato as e:
                manca = fermo = f"il sito rifiuta la connessione: {e}"[:300]
            except (ValueError, KeyError) as e:
                manca = f"risposta illeggibile: {e!r}"[:300]
        if manca:
            rimandate.append(Esito(u, motivo, "held", manca))
        else:
            arrivate.append(u)
    return arrivate, rimandate, fermo


def ricostruisci(fonte: Fonte, urns: list[str], cart: Path) -> tuple[dict[str, Legge], list[str]]:
    """Rilegge i file scaricati con gli stessi programmi del caricamento completo."""
    if not urns:
        return {}, []
    noti, db, unito = cart / "noti.json", cart / "parziale.db", cart / "unito.sqlite"
    scrivi_noti(fonte, noti)
    fonte.rileggi(urns, noti, db)
    unito.unlink(missing_ok=True)
    c = sqlite3.connect(unito)
    c.executescript(SCHEMA_LOCALE)
    aggiungi(c, fonte.regione, db)
    errori = verifica(c)
    if errori:
        raise LoadError(f"verifica non superata: {'; '.join(errori[:3])}")
    leggi = leggi_locale(c)
    c.close()
    altrove = []
    c = sqlite3.connect(db)
    if c.execute("select 1 from sqlite_master where name = 'abrogati_altrove'").fetchone():
        altrove = [r[0] for r in c.execute("select urn from abrogati_altrove")]
    c.close()
    return leggi, altrove


def confronta(fonte: Fonte, env: dict[str, str], scelte: dict[str, str], arrivate: list[str],
              nuove: dict[str, Legge], rimandate: list[Esito]) -> tuple[list[Esito], dict[str, Legge]]:
    # Di una legge rimandata possono essere arrivate solo alcune pagine: non si confronta e non si scrive
    ferme = {chiave(e.urn) for e in rimandate}
    nuove = {u: x for u, x in nuove.items() if chiave(u) not in ferme}
    vecchie = leggi_archivio(env, sorted(nuove.keys() & fonte.noti.keys()))
    noti = fonte.noti | {u: Atto(x.atto[0], x.atto[2], x.atto[3], x.atto[4] or "", x.atto[5] or "", x.atto[6],
                                 x.abrogata, bool(x.atto[8])) for u, x in nuove.items()}
    motivi = {chiave(u): m for u, m in scelte.items()}
    esiti, da_scrivere = [], {}
    for u, nuova in sorted(nuove.items()):
        motivo, vecchia = scelte.get(u) or motivi.get(chiave(u), ""), vecchie.get(u)
        if u in fonte.parziali and (not vecchia or len(nuova.versions) < len(vecchia.versions)):
            esiti.append(Esito(u, motivo, "held", fonte.parziali[u]))
            continue
        perche = problema(None if fonte.solo_attuale and nuova.testo() else vecchia, nuova)
        if perche:
            esiti.append(Esito(u, motivo, "held", perche))
            continue
        if vecchia and fonte.solo_attuale:
            nuova = con_storia(vecchia, nuova, noti)
        if vecchia == nuova:
            esiti.append(Esito(u, motivo, "unchanged"))
            continue
        da_scrivere[u] = nuova
        if not vecchia:
            esiti.append(Esito(u, motivo, "added", f"{len(nuova.versions)} versioni"))
            continue
        parti = [nome for nome, x, y in (
            ("dati della legge", vecchia.atto, nuova.atto), ("versioni", vecchia.versions, nuova.versions),
            ("testo", vecchia.texts, nuova.texts), ("collegamenti", vecchia.links, nuova.links),
            ("note", vecchia.notes, nuova.notes)) if x != y]
        esiti.append(Esito(u, motivo, "changed", ", ".join(parti)))
    lette = nuove.keys() | {chiave(u) for u in nuove}
    strane = [u for u in arrivate if u not in lette and chiave(u) not in lette]
    if fonte.urn_certi:
        esiti += [Esito(u, scelte[u], "held", "scaricata ma non riconosciuta") for u in strane]
    return esiti, da_scrivere


def _copia(out: list[str], tabella: str, colonne: list[str], righe: Any) -> None:
    out.append(f"copy {tabella} ({', '.join(colonne)}) from stdin;\n")
    out.extend(map(copy_line, righe))
    out.append("\\.\n")


def _pubblica(regione: str, leggi: dict[str, Legge], aggiunte: list[str], altrove: list[str]) -> list[str]:
    s, out = SCHEMA, []
    righe = {
        "acts": [x.atto for x in leggi.values()],
        **{t: [[u, *r] for u, x in leggi.items() for r in getattr(x, t)] for t in ("versions", "texts", "notes")},
        "links": [[regione, *r] for x in leggi.values() for r in x.links],
    }
    colonne = {t: [c for c in TABLES[t] if c not in ("id", "doubtful")] for t in righe}
    for t, cols in colonne.items():
        out.append(f"create temp table n_{t} on commit drop as select {', '.join(cols)} from {s}.{t} with no data;\n")
        _copia(out, f"n_{t}", cols, righe[t])
    sue = (f"(l.target_urn in (select urn from n_acts) and l.origin in {DI_CHI_CAMBIA} or "
           f"l.source_urn in (select urn from n_acts) and l.origin in {DI_CHI_MODIFICA})")
    out.append(f"delete from {s}.links l where {sue};\ndelete from {s}.acts where urn in (select urn from n_acts);\n")
    for t in ("acts", "versions", "texts"):
        c = ", ".join(colonne[t])
        out.append(f"insert into {s}.{t} ({c}) select {c} from n_{t};\n")
    for t in ("links", "notes"):
        c = ", ".join(colonne[t])
        out.append(f"insert into {s}.{t} (id, {c}) select (select coalesce(max(id), 0) from {s}.{t}) + row_number() over (), "
                   f"{c} from n_{t};\n")
    out.append("do $$ begin if " + " or ".join(
        f"(select count(*) from {s}.{t} where urn in (select urn from n_acts)) <> (select count(*) from n_{t})"
        for t in ("acts", "versions", "texts", "notes"))
        + f" or (select count(*) from {s}.links l where {sue}) <> (select count(*) from n_links) "
          "then raise exception 'righe scritte diverse da quelle preparate'; end if; end $$;\n")
    # Le leggi nuove possono essere citate da note gia caricate, che finora ne avevano solo anno e numero
    out.append("create temp table n_nuove (urn text, inizio text, fine text) on commit drop;\n")
    _copia(out, "n_nuove", ["urn", "inizio", "fine"], (
        (u, re.match(r"(.*:\d{4})[^:]*$", u)[1], ";" + u.rsplit(";", 1)[1]) for u in aggiunte))
    for t, c in (("links", "source_urn"), ("links", "target_urn"), ("notes", "source_urn")):
        out.append(f"update {s}.{t} x set {c} = n.urn from n_nuove n where x.{c} <> n.urn "
                   f"and starts_with(x.{c}, n.inizio) and right(x.{c}, length(n.fine)) = n.fine "
                   f"and not exists (select 1 from {s}.acts a where a.urn = x.{c});\n")
    # Una legge non puo modificarne una piu recente, ne se stessa
    out.append(f"update {s}.links l set doubtful = d.v from (select k.id, k.source_urn = k.target_urn or coalesce("
               f"a.act_date < b.act_date, false) as v from {s}.links k left join {s}.acts a on a.urn = k.source_urn "
               f"left join {s}.acts b on b.urn = k.target_urn where k.region = {_q(regione)}) d "
               "where d.id = l.id and d.v is distinct from l.doubtful;\n")
    if altrove:
        out.append(f"update {s}.acts set repealed = true where not repealed and urn in ({', '.join(map(_q, altrove))});\n")
    return out


def scrivi(env: dict[str, str], giro: dict[str, Any], esiti: list[Esito], leggi: dict[str, Legge],
           altrove: list[str]) -> None:
    """Leggi e diario del giro in una sola transazione."""
    s = SCHEMA
    sql = ["begin;\n", f"select pg_advisory_xact_lock({_LOCK});\n"]
    if leggi or altrove:
        sql += _pubblica(giro["region"], leggi, [e.urn for e in esiti if e.esito == "added"], altrove)
    if giro["status"] != "error":
        sql.append(f"update {s}.sources set downloaded_on = {_q(giro['started_at'][:10])} "
                   f"where region = {_q(giro['region'])};\n")
    conta = Counter(e.esito for e in esiti)
    giro = giro | {"acts_checked": len(esiti)} | {f"acts_{k}": conta[k] for k in ("added", "changed", "unchanged", "held")}
    sql.append("create temp table n_giro on commit drop as select nextval(pg_get_serial_sequence("
               f"'{s}.sync_runs', 'id')) as id;\n"
               f"insert into {s}.sync_runs (id, {', '.join(giro)}) overriding system value "
               f"select id, {', '.join(_q(str(v)) for v in giro.values())} from n_giro;\n"
               "create temp table n_esiti (urn text, outcome text, reason text, detail text) on commit drop;\n")
    _copia(sql, "n_esiti", ["urn", "outcome", "reason", "detail"], ((e.urn, e.esito, e.motivo, e.dettaglio) for e in esiti))
    sql.append(f"insert into {s}.sync_acts (run_id, urn, outcome, reason, detail) "
               "select g.id, e.urn, e.outcome, e.reason, e.detail from n_esiti e, n_giro g;\ncommit;\n")
    r = subprocess.run([*PSQL, "-f", "-"], input="".join(sql).encode(), env=env, capture_output=True)
    if r.returncode:
        raise LoadError(r.stderr.decode(errors="replace").strip()[:1000])


def aggiorna(url: str, regione: str, cart: Path, *, scrittura: bool = False, max_atti: int = MAX_ATTI,
             solo: list[str] | None = None, sito: type[Sito] = Sito, ora: datetime | None = None) -> dict[str, Any]:
    env = pg_env(url)
    ora = ora or datetime.now(timezone.utc)
    if scrittura:
        r = subprocess.run([*PSQL, "-1", "-f", str(MIGRAZIONE)], env=env, capture_output=True, text=True)
        if r.returncode:
            raise LoadError(f"migrazione: {r.stderr.strip()[:1000]}")
    noti = leggi_noti(env, regione)
    if not noti:
        raise LoadError(f"nessuna legge di {regione} nel database: prima va caricato l'archivio completo")
    pronto = query(env, f"select to_regclass('{SCHEMA}.sync_runs') is not null")[0][0] == "t"
    fonte = FONTI[regione](cart / "file", noti, ora.date(), sito)
    giro: dict[str, Any] = {"region": regione, "started_at": ora.isoformat()}
    esiti: list[Esito] = []
    leggi: dict[str, Legge] = {}
    altrove: list[str] = []
    try:
        subito, turno = scegli(fonte, env, pronto)
        scelte = {u: (subito | turno).get(u, "richiesta") for u in solo} if solo else subito | turno
        if len(scelte) > max_atti:
            raise ElencoIllegibile(f"{len(scelte)} leggi da ricontrollare, oltre il limite di {max_atti}: "
                                   "guardare l'elenco e rilanciare con --max-atti")
        arrivate, esiti, fermo = scarica(fonte, scelte)
        ricostruite, altrove = ricostruisci(fonte, arrivate, cart)
        confrontate, leggi = confronta(fonte, env, scelte, arrivate, ricostruite, esiti)
        # Le leggi nuove dicono quali altre leggi sono cambiate: si guardano nello stesso giro
        extra = {u: "citata da una legge nuova" for u in sorted(citate(
            [t for e in confrontate if e.esito == "added" for t in leggi[e.urn].testo().values()], noti))
            if u not in scelte} if fonte.a_turno and not solo and not fermo else {}
        if extra:
            altre, rimandate, fermo = scarica(fonte, extra)
            esiti += rimandate
            arrivate += altre
            scelte |= extra
            ricostruite, altrove = ricostruisci(fonte, arrivate, cart)
            confrontate, leggi = confronta(fonte, env, scelte, arrivate, ricostruite, esiti)
        esiti += confrontate
        conta = Counter(e.esito for e in esiti)
        if (n := sum(e.esito == "changed" and "testo" in e.dettaglio for e in esiti)) > max(30, conta["unchanged"]) and not solo:
            raise ElencoIllegibile(f"{n} leggi risultano cambiate su {len(esiti)}: probabile cambio del sito, da guardare")
        altrove = [u for u in altrove if u in noti and not noti[u].abrogato and u not in leggi]
        stato = "partial" if conta["held"] else "ok"
        messaggio = "; ".join(filter(None, [fermo, *fonte.avvisi]))
    except (ElencoIllegibile, Rifiutato, RuntimeError, LoadError) as e:
        stato, messaggio, esiti, leggi, altrove = "error", str(e), [], {}, []
    giro |= {"status": stato, "message": messaggio[:1000]}
    if scrittura:
        scrivi(env, giro, esiti, leggi, altrove)
    return giro | {
        "scritto": scrittura, "leggi_nel_database": len(noti), "conteggi": dict(Counter(e.esito for e in esiti)),
        "motivi": dict(Counter(e.motivo for e in esiti)), "abrogate_da_leggi_nuove": altrove,
        "leggi": [{"urn": e.urn, "esito": e.esito, "motivo": e.motivo, "dettaglio": e.dettaglio}
                  for e in esiti if e.esito != "unchanged"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("regione", choices=sorted(FONTI))
    ap.add_argument("--scrivi", action="store_true", help="senza questa opzione il database non cambia")
    ap.add_argument("--solo", action="append", metavar="URN", help="solo questa legge (si puo ripetere)")
    ap.add_argument("--max-atti", type=int, default=MAX_ATTI, help=f"oltre questo numero si ferma (default {MAX_ATTI})")
    ap.add_argument("--report-out", type=Path)
    args = ap.parse_args()
    url = os.environ.get("DATABASE_URL")
    if not url:
        ap.error("manca la variabile DATABASE_URL")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            esito = aggiorna(url, args.regione, Path(tmp), scrittura=args.scrivi, max_atti=args.max_atti, solo=args.solo)
    except LoadError as e:
        print(f"ERRORE: {e}", file=sys.stderr)
        return 1
    testo = json.dumps(esito, ensure_ascii=False, indent=2)
    if args.report_out:
        args.report_out.write_text(testo + "\n", encoding="utf-8")
    print(testo)
    return {"ok": 0, "partial": 2}.get(esito["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
