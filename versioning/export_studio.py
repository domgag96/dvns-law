#!/usr/bin/env python3
"""
Genera normativa-studio.json (< 300 KB) e report_round12.txt dal database SQLite della pipeline
in modalita rigorosamente sola lettura (URI mode=ro).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

DEFAULT_AS_OF = "2026-12-23"
FORMAT_ONLY_VERSIONS = {("23G00044", "2023-07-06"), ("23G00044", "2023-09-20")}

# Mappatura pulita in italiano dei 30 tipi estratti dall'URN NIR
URN_TIPO_LABELS: dict[str, str] = {
    "regio.decreto": "Regio decreto",
    "decreto.del.presidente.della.repubblica": "Decreto del Presidente della Repubblica",
    "legge": "Legge",
    "regio.decreto.legge": "Regio decreto-legge",
    "decreto.luogotenenziale": "Decreto luogotenenziale",
    "decreto.legge": "Decreto-legge",
    "decreto.legislativo": "Decreto legislativo",
    "decreto": "Decreto",
    "decreto.legislativo.del.capo.provvisorio.dello.stato": "Decreto legislativo del Capo provvisorio dello Stato",
    "decreto.legge.luogotenenziale": "Decreto-legge luogotenenziale",
    "decreto.del.capo.provvisorio.dello.stato": "Decreto del Capo provvisorio dello Stato",
    "decreto.legislativo.luogotenenziale": "Decreto legislativo luogotenenziale",
    "decreto.ministeriale": "Decreto ministeriale",
    "decreto.del.presidente.del.consiglio.dei.ministri": "Decreto del Presidente del Consiglio dei ministri",
    "regio.decreto.legislativo": "Regio decreto legislativo",
    "decreto.legislativo.presidenziale": "Decreto legislativo presidenziale",
    "legge.costituzionale": "Legge costituzionale",
    "decreto.del.duce.del.fascismo,.capo.del.governo": "Decreto del Duce del fascismo, Capo del Governo",
    "ordinanza": "Ordinanza",
    "decreto.del.capo.del.governo": "Decreto del Capo del Governo",
    "deliberazione": "Deliberazione",
    "decreto.presidenziale": "Decreto presidenziale",
    "decreto.reale": "Decreto reale",
    "decreto.del.duce": "Decreto del Duce",
    "decreto.del.capo.del.governo,.primo.ministro.segretario.di.stato": "Decreto del Capo del Governo, Primo Ministro Segretario di Stato",
    "determinazione.del.commissario.per.le.finanze": "Determinazione del Commissario per le finanze",
    "determinazione.del.commissario.per.la.produzione.bellica": "Determinazione del Commissario per la produzione bellica",
    "determinazione.intercommissariale": "Determinazione intercommissariale",
    "regolamento": "Regolamento",
    "costituzione": "Costituzione",
}

URN_TIPO_RE = re.compile(r"^urn:nir:[^:]+:([^:]+)(?::|$)", re.IGNORECASE)
FRBR_TIPO_RE = re.compile(r"^/akn/it/act/([^/]+)/", re.IGNORECASE)
NORM_ALNUM_RE = re.compile(r"[^a-z0-9]+")

# Normalizzazione testo per confronto parole davvero cambiate (senza divisioni, numeri strutturali, rubriche)
LEAD_STRUCT_RE = re.compile(
    r"^\s*(?:(?:Art(?:icolo)?\.?\s*\d+(?:-[a-z]+)?\.?\s*)?"
    r"(?:\([^)]{2,200}\)\s*)?"
    r"(?:\d+(?:-[a-z]+)?\.\s+|[a-z](?:-[a-z]+)?\)\s+)?)",
    re.IGNORECASE,
)
MID_PARA_NUM_RE = re.compile(r"(?:(?<=\.\s)|(?<=^))\d+(?:-[a-z]+)?\.\s+", re.IGNORECASE)
TOKEN_RE = re.compile(r"[a-zA-ZàèéìòùÀÈÉÌÒÙ0-9]+")


def extract_urn_tipo_raw(urn: str | None) -> str | None:
    if not urn:
        return None
    m = URN_TIPO_RE.match(urn.strip())
    return m.group(1).lower() if m else None


def map_urn_tipo_label(raw: str | None) -> str | None:
    if not raw:
        return None
    if raw in URN_TIPO_LABELS:
        return URN_TIPO_LABELS[raw]
    return raw.replace(".", " ").capitalize()


def norm_key(s: str | None) -> str:
    return NORM_ALNUM_RE.sub("", (s or "").lower())


def norm_tokens(text: str | None) -> list[str]:
    if not text:
        return []
    s = text.replace("((", " ").replace("))", " ")
    s = LEAD_STRUCT_RE.sub(" ", s)
    s = MID_PARA_NUM_RE.sub(" ", s)
    return [w.lower() for w in TOKEN_RE.findall(s)]


def file_sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def connect_ro(db_path: str) -> sqlite3.Connection:
    p = Path(db_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"Database non trovato: {p}")
    uri = f"file:{p}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def analyze_point_1(con: sqlite3.Connection) -> dict[str, Any]:
    cur = con.cursor()
    acts = cur.execute(
        "SELECT codice, urn, eli, frbr_uri, tipo, data_atto, gu_date, titolo FROM law_acts ORDER BY codice"
    ).fetchall()

    total_acts = len(acts)
    empty_tipo = 0
    nonempty_tipo = 0
    by_tipo_originale: Counter[str] = Counter()
    by_tipo_da_urn_raw: Counter[str] = Counter()
    by_tipo_da_urn: Counter[str] = Counter()
    mismatches_tipo_vs_urn: list[dict[str, Any]] = []
    mismatches_frbr_vs_urn: int = 0
    no_tipo_da_urn: list[dict[str, Any]] = []
    no_tipo_reasons: Counter[str] = Counter()

    for a in acts:
        t = (a["tipo"] or "").strip()
        u = (a["urn"] or "").strip()
        if not t:
            empty_tipo += 1
            by_tipo_originale["(vuoto)"] += 1
        else:
            nonempty_tipo += 1
            by_tipo_originale[t] += 1

        raw_u = extract_urn_tipo_raw(u)
        label_u = map_urn_tipo_label(raw_u)
        if label_u is None:
            reason = "urn_assente" if not u else "formato_urn_non_standard"
            no_tipo_reasons[reason] += 1
            no_tipo_da_urn.append(
                {
                    "codice": a["codice"],
                    "motivo": reason,
                    "urn": u,
                    "tipo": t,
                    "data_atto": a["data_atto"],
                    "gu_date": a["gu_date"],
                    "titolo": a["titolo"],
                }
            )
            by_tipo_da_urn["(non ricavabile)"] += 1
        else:
            by_tipo_da_urn_raw[raw_u] += 1
            by_tipo_da_urn[label_u] += 1

        if t:
            if raw_u is None or norm_key(t) != norm_key(raw_u):
                mismatches_tipo_vs_urn.append(
                    {
                        "codice": a["codice"],
                        "tipo": t,
                        "urn": u,
                        "tipo_da_urn": label_u,
                        "titolo": a["titolo"],
                    }
                )

        if raw_u and (a["frbr_uri"] or "").strip():
            mf = FRBR_TIPO_RE.match(a["frbr_uri"].strip())
            if mf and norm_key(raw_u) != norm_key(mf.group(1)):
                mismatches_frbr_vs_urn += 1

    expected_order = {
        "Regio decreto": 87700,
        "Decreto del Presidente della Repubblica": 47300,
        "Legge": 32600,
        "Regio decreto-legge": 10000,
        "Decreto luogotenenziale": 7500,
        "Decreto-legge": 3800,
        "Decreto legislativo": 2900,
    }
    expected_check = [
        {
            "tipo_da_urn": k,
            "atteso_vecchio_archivio": v,
            "trovato_v8": by_tipo_da_urn.get(k, 0),
            "differenza": by_tipo_da_urn.get(k, 0) - v,
        }
        for k, v in expected_order.items()
    ]

    return {
        "totale_atti": total_acts,
        "tipo_originale_vuoto": empty_tipo,
        "tipo_originale_pieno": nonempty_tipo,
        "by_tipo_originale": [
            {"tipo": k, "acts": v} for k, v in by_tipo_originale.most_common()
        ],
        "by_tipo_da_urn": [
            {"tipo_da_urn": k, "acts": v} for k, v in by_tipo_da_urn.most_common()
        ],
        "distinti_tipo_da_urn_raw": len(by_tipo_da_urn_raw),
        "mismatches_tipo_vs_urn_count": len(mismatches_tipo_vs_urn),
        "mismatches_tipo_vs_urn_sample_20": mismatches_tipo_vs_urn[:20],
        "mismatches_frbr_vs_urn_count": mismatches_frbr_vs_urn,
        "senza_tipo_da_urn_count": len(no_tipo_da_urn),
        "senza_tipo_da_urn_motivi": dict(no_tipo_reasons),
        "senza_tipo_da_urn_atti": no_tipo_da_urn,
        "confronto_ordine_di_grandezza": expected_check,
        "origine_perdita_tipo": (
            "Il campo tipo e gia null nel file versioni.jsonl per 584.705 righe su 702.288 "
            "(tutti i tipi composti da piu parole); i soli 7 valori valorizzati in versioni.jsonl "
            "sono monopartita (LEGGE, DECRETO-LEGGE, DECRETO, ORDINANZA, COSTITUZIONE, "
            "DELIBERAZIONE, REGOLAMENTO). La pipeline (extract_akn.py e pipeline.py) copia "
            "il campo tipo tal quale senza svuotarlo e senza ricavarlo dall'URN."
        ),
    }


def analyze_point_2(con: sqlite3.Connection, as_of: str) -> dict[str, Any]:
    cur = con.cursor()
    fut_commits, fut_acts = cur.execute(
        "SELECT COUNT(*), COUNT(DISTINCT act_codice) FROM law_commits WHERE effective_date > ?",
        (as_of,),
    ).fetchone()

    fut_by_type = [
        {"commit_type": r[0], "commits": r[1], "acts": r[2]}
        for r in cur.execute(
            """
            SELECT commit_type, COUNT(*), COUNT(DISTINCT act_codice)
            FROM law_commits
            WHERE effective_date > ?
            GROUP BY commit_type
            ORDER BY COUNT(*) DESC
            """,
            (as_of,),
        ).fetchall()
    ]

    # Verifica esplicita sugli atti citati (TUB, TUIR, Leggi di bilancio 2024-2026)
    key_codes = [
        ("093G0428", "Testo unico bancario (D.Lgs. 385/1993)"),
        ("086U0917", "TUIR (D.P.R. 917/1986)"),
        ("23G00223", "Legge di bilancio 2024 (L. 213/2023)"),
        ("24G00229", "Legge di bilancio 2025 (L. 207/2024)"),
        ("25G00212", "Legge di bilancio 2026"),
    ]
    key_checks = []
    for cod, label in key_codes:
        max_abs = cur.execute(
            "SELECT MAX(effective_date) FROM law_commits WHERE act_codice = ?", (cod,)
        ).fetchone()[0]
        max_le = cur.execute(
            "SELECT MAX(effective_date) FROM law_commits WHERE act_codice = ? AND effective_date <= ?",
            (cod, as_of),
        ).fetchone()[0]
        fut_cnt = cur.execute(
            "SELECT COUNT(*) FROM law_commits WHERE act_codice = ? AND effective_date > ?",
            (cod, as_of),
        ).fetchone()[0]
        # Ricostruzione conteggio nodi a as_of rispetto a law_current_nodes
        cn_count = cur.execute(
            "SELECT COUNT(*) FROM law_current_nodes WHERE act_codice = ?", (cod,)
        ).fetchone()[0]
        fcomms = cur.execute(
            "SELECT id FROM law_commits WHERE act_codice = ? AND effective_date > ? ORDER BY id DESC",
            (cod, as_of),
        ).fetchall()
        node_keys = {
            r[0]
            for r in cur.execute(
                "SELECT node_key FROM law_current_nodes WHERE act_codice = ?", (cod,)
            ).fetchall()
        }
        for (fcid,) in fcomms:
            for nk, ct in cur.execute(
                "SELECT node_key, change_type FROM law_node_diffs WHERE commit_id = ?",
                (fcid,),
            ).fetchall():
                if ct == "added":
                    node_keys.discard(nk)
                elif ct == "removed":
                    node_keys.add(nk)
        key_checks.append(
            {
                "codice": cod,
                "label": label,
                "ultima_effective_date_assoluta": max_abs,
                "ultima_effective_date_entro_as_of": max_le,
                "commit_futuri": fut_cnt,
                "nodi_versione_assoluta": cn_count,
                "nodi_versione_as_of": len(node_keys),
            }
        )

    return {
        "as_of": as_of,
        "atti_con_versioni_future": fut_acts,
        "commit_futuri_totali": fut_commits,
        "commit_futuri_per_tipo": fut_by_type,
        "verifica_atti_chiave": key_checks,
    }


def analyze_point_3(con: sqlite3.Connection, as_of: str) -> dict[str, Any]:
    cur = con.cursor()
    total_acts = cur.execute("SELECT COUNT(*) FROM law_acts").fetchone()[0]

    # 1. Identifica i decreti-legge decaduti / non convertiti (criterio testuale esplicito su current_nodes)
    dl_decaduti_rows = cur.execute(
        """
        SELECT a.codice, a.repealed_by
        FROM law_acts a
        JOIN law_current_nodes cn ON cn.act_codice = a.codice
        JOIN law_nodes n ON n.node_hash = cn.node_hash
        WHERE a.urn LIKE 'urn:nir:%:decreto.legge:%'
          AND (
            lower(n.text_body) LIKE '%decreto decaduto%'
            OR lower(n.text_body) LIKE '%non convertito%'
            OR lower(n.text_body) LIKE '%mancata conversione%'
          )
        GROUP BY a.codice, a.repealed_by
        """
    ).fetchall()
    dl_decaduti_set = {r["codice"] for r in dl_decaduti_rows}
    dl_decaduti_by_rep = Counter(r["repealed_by"] for r in dl_decaduti_rows)

    # 2. Identifica atti con repealed_by != '' che hanno commit futuri (> as_of) e verifica se erano ancora attivi a as_of
    cand_future = cur.execute(
        """
        SELECT DISTINCT a.codice, a.repealed_by, a.titolo
        FROM law_acts a
        JOIN law_commits c ON c.act_codice = a.codice
        WHERE a.repealed_by != '' AND c.effective_date > ?
        ORDER BY a.codice
        """,
        (as_of,),
    ).fetchall()

    future_repealed_list: list[dict[str, Any]] = []
    future_repealed_set: set[str] = set()
    already_repealed_with_future_note: list[dict[str, Any]] = []

    abr_re = re.compile(r"abrogat[oaie]|soppress[oaie]|decreto decaduto", re.IGNORECASE)
    for r in cand_future:
        cod = r["codice"]
        fcomms = cur.execute(
            "SELECT id, effective_date, commit_type, summary FROM law_commits WHERE act_codice = ? AND effective_date > ? ORDER BY id",
            (cod, as_of),
        ).fetchall()
        cn = cur.execute(
            """
            SELECT cn.node_key, n.text_body
            FROM law_current_nodes cn
            JOIN law_nodes n ON n.node_hash = cn.node_hash
            WHERE cn.act_codice = ?
            """,
            (cod,),
        ).fetchall()
        fut_map = {x["node_key"]: x["text_body"] for x in cn}
        now_map = dict(fut_map)
        for fc in reversed(fcomms):
            diffs = cur.execute(
                """
                SELECT d.node_key, d.change_type, o.text_body as old_txt
                FROM law_node_diffs d
                LEFT JOIN law_nodes o ON o.node_hash = d.old_node_hash
                WHERE d.commit_id = ?
                """,
                (fc["id"],),
            ).fetchall()
            for d in diffs:
                if d["change_type"] == "added":
                    now_map.pop(d["node_key"], None)
                else:
                    now_map[d["node_key"]] = d["old_txt"] or ""

        def active_nodes(m: dict[str, str]) -> int:
            return sum(1 for t in m.values() if t.strip() and not abr_re.search(t))

        now_act = active_nodes(now_map)
        fut_act = active_nodes(fut_map)
        rec = {
            "codice": cod,
            "repealed_by": r["repealed_by"],
            "effective_date_abrogazione": fcomms[0]["effective_date"],
            "nodi_attivi_a_as_of": now_act,
            "nodi_attivi_dopo_futuro": fut_act,
            "titolo": r["titolo"],
        }
        if now_act > 0 and fut_act <= 1:
            future_repealed_set.add(cod)
            future_repealed_list.append(rec)
        else:
            already_repealed_with_future_note.append(rec)

    # 3. Partizione mutualmente esclusiva di tutti gli atti
    all_acts = cur.execute("SELECT codice, repealed_by FROM law_acts").fetchall()
    c_abrogati_entro = 0
    c_abrogati_entro_testo = 0
    c_abrogati_entro_elenco = 0
    c_abrogati_futuro = 0
    c_dl_decaduti = 0
    c_nessuna = 0

    for a in all_acts:
        cod = a["codice"]
        rb = a["repealed_by"]
        if cod in dl_decaduti_set:
            c_dl_decaduti += 1
        elif cod in future_repealed_set:
            c_abrogati_futuro += 1
        elif rb in ("testo", "elenco"):
            c_abrogati_entro += 1
            if rb == "testo":
                c_abrogati_entro_testo += 1
            else:
                c_abrogati_entro_elenco += 1
        else:
            c_nessuna += 1

    assert (
        c_abrogati_entro + c_abrogati_futuro + c_dl_decaduti + c_nessuna == total_acts
    ), "La partizione degli atti non somma al totale!"

    # 4. Approfondimento sugli atti con repealed_by = 'elenco' (36.463 atti):
    # chi li ha abrogati secondo i dati presenti nel DB v8 (law_commit_sources + note testuali)
    elenco_total = cur.execute(
        "SELECT COUNT(*) FROM law_acts WHERE repealed_by = 'elenco'"
    ).fetchone()[0]
    elenco_with_source_acts = cur.execute(
        """
        SELECT COUNT(DISTINCT c.act_codice)
        FROM law_acts a
        JOIN law_commits c ON c.act_codice = a.codice
        JOIN law_commit_sources s ON s.commit_id = c.id
        WHERE a.repealed_by = 'elenco'
        """
    ).fetchone()[0]

    elenco_top_sources = [
        {
            "source_codice": r["source_codice"],
            "source_label": r["source_label"],
            "titolo": r["titolo"] or "",
            "atti_da_elenco_collegati": r["acts"],
        }
        for r in cur.execute(
            """
            SELECT s.source_codice, s.source_label, sa.titolo,
                   COUNT(DISTINCT c.act_codice) AS acts
            FROM law_acts a
            JOIN law_commits c ON c.act_codice = a.codice
            JOIN law_commit_sources s ON s.commit_id = c.id
            LEFT JOIN law_acts sa ON sa.codice = s.source_codice
            WHERE a.repealed_by = 'elenco'
            GROUP BY s.source_codice, s.source_label, sa.titolo
            ORDER BY acts DESC, s.source_label
            LIMIT 30
            """
        ).fetchall()
    ]

    elenco_revoked_text = cur.execute(
        """
        SELECT COUNT(DISTINCT a.codice)
        FROM law_acts a
        JOIN law_current_nodes cn ON cn.act_codice = a.codice
        JOIN law_nodes n ON n.node_hash = cn.node_hash
        WHERE a.repealed_by = 'elenco'
          AND upper(n.text_body) LIKE '%PROVVEDIMENTO REVOCATO%'
        """
    ).fetchone()[0]

    return {
        "totale_atti": total_acts,
        "partizione_mutualmente_esclusiva": {
            "abrogati_entro_as_of": c_abrogati_entro,
            "abrogati_entro_as_of_dettaglio": {
                "da_testo": c_abrogati_entro_testo,
                "da_elenco": c_abrogati_entro_elenco,
            },
            "abrogati_con_effetto_futuro": c_abrogati_futuro,
            "decreti_legge_decaduti_o_non_convertiti": c_dl_decaduti,
            "nessuna_abrogazione_trovata": c_nessuna,
            "somma_verifica": c_abrogati_entro + c_abrogati_futuro + c_dl_decaduti + c_nessuna,
        },
        "abrogati_con_effetto_futuro_elenco": future_repealed_list,
        "gia_abrogati_con_nota_futura": already_repealed_with_future_note,
        "criterio_dl_decaduti": (
            "Atti con URN decreto.legge che contengono nei nodi testuali una delle formule "
            "esplicite di Normattiva ('DECRETO DECADUTO', 'non convertito', 'mancata conversione'). "
            f"Provenienza rispetto a repealed_by: elenco={dl_decaduti_by_rep.get('elenco', 0)}, "
            f"vuoto={dl_decaduti_by_rep.get('', 0)}, testo={dl_decaduti_by_rep.get('testo', 0)}."
        ),
        "abrogati_da_elenco_analisi": {
            "totale_repealed_by_elenco": elenco_total,
            "di_cui_dl_decaduti": dl_decaduti_by_rep.get("elenco", 0),
            "di_cui_con_fonte_in_law_commit_sources": elenco_with_source_acts,
            "di_cui_con_nota_provvedimento_revocato": elenco_revoked_text,
            "nota": (
                "L'elenco atti_abrogati di Normattiva contiene solo codice redazionale e gu_date "
                "(senza l'atto abrogante). Per 34.000+ atti marcati 'elenco' nel DB v8 non esiste "
                "un commit di abrogazione né un puntatore all'atto abrogante; la classifica qui sotto "
                "riporta gli atti abroganti/modificatori collegati tramite law_commit_sources per i "
                f"{elenco_with_source_acts} atti da elenco che hanno almeno una fonte tracciata."
            ),
            "top_30_atti_collegati_da_elenco": elenco_top_sources,
        },
    }


def analyze_point_4_and_5(con: sqlite3.Connection, as_of: str) -> tuple[dict[str, Any], dict[str, Any]]:
    cur = con.cursor()
    # Carica metadati di tutti i commit modification e repeal
    commit_meta: dict[int, tuple[str, str, str | None, str]] = {}
    for cid, act, ctype, eff, summ in cur.execute(
        """
        SELECT id, act_codice, commit_type, effective_date, summary
        FROM law_commits
        WHERE commit_type IN ('modification', 'repeal')
        """
    ):
        commit_meta[cid] = (act, ctype, eff, summ)

    act_titles: dict[str, str] = {
        r[0]: r[1] for r in cur.execute("SELECT codice, titolo FROM law_acts")
    }

    # Streaming di tutti i diff ordinati per commit_id
    # Confronto bag-of-words sul testo intero dell'atto prima/dopo (i nodi invariati si elidono)
    results: list[tuple[int, int, int, int, int, float]] = []
    cur_cid: int | None = None
    c_old: Counter[str] = Counter()
    c_new: Counter[str] = Counter()
    n_diffs = 0

    def flush(cid: int | None) -> None:
        if cid is None:
            return
        old_tot = sum(c_old.values())
        new_tot = sum(c_new.values())
        net_add = sum(max(0, cnt - c_old.get(w, 0)) for w, cnt in c_new.items())
        net_del = sum(max(0, cnt - c_new.get(w, 0)) for w, cnt in c_old.items())
        net_chg = net_add + net_del
        denom = old_tot + new_tot
        ratio = (net_chg / denom) if denom > 0 else 0.0
        results.append((cid, n_diffs, old_tot, new_tot, net_chg, ratio))

    for cid, otxt, ntxt in cur.execute(
        """
        SELECT d.commit_id, o.text_body, n.text_body
        FROM law_node_diffs d
        LEFT JOIN law_nodes o ON o.node_hash = d.old_node_hash
        LEFT JOIN law_nodes n ON n.node_hash = d.new_node_hash
        ORDER BY d.commit_id
        """
    ):
        if cid != cur_cid:
            flush(cur_cid)
            cur_cid = cid
            c_old = Counter()
            c_new = Counter()
            n_diffs = 0
        n_diffs += 1
        if otxt:
            c_old.update(norm_tokens(otxt))
        if ntxt:
            c_new.update(norm_tokens(ntxt))
    flush(cur_cid)

    total_commits_with_diffs = len(results)
    total_diffs = sum(r[1] for r in results)

    # Matrice di distribuzione completa (prima di scegliere la soglia)
    diff_buckets = [
        ("1-4", 1, 4),
        ("5-9", 5, 9),
        ("10-19", 10, 19),
        ("20-49", 20, 49),
        ("50-99", 50, 99),
        ("100-499", 100, 499),
        ("500+", 500, 10**9),
    ]
    ratio_buckets = [
        ("0%", -1.0, 0.0),
        ("(0-1%]", 0.0, 0.01),
        ("(1-2%]", 0.01, 0.02),
        ("(2-5%]", 0.02, 0.05),
        ("(5-10%]", 0.05, 0.10),
        ("(10-25%]", 0.10, 0.25),
        ("(25-100%]", 0.25, 1.01),
    ]
    dist_matrix = []
    for dname, dlo, dhi in diff_buckets:
        cells = {}
        for rname, rlo, rhi in ratio_buckets:
            cs = [
                r
                for r in results
                if dlo <= r[1] <= dhi
                and (r[5] == 0.0 if rname == "0%" else (rlo < r[5] <= rhi))
            ]
            cells[rname] = {"commits": len(cs), "diffs": sum(x[1] for x in cs)}
        dist_matrix.append({"nodi_toccati_fascia": dname, "fasce_ratio": cells})

    # Tabella di sensitivita per soglie candidate
    def eval_rule(fn) -> dict[str, Any]:
        matched = [r for r in results if fn(r)]
        return {
            "commits": len(matched),
            "diffs": sum(r[1] for r in matched),
            "pct_diffs": round(100.0 * sum(r[1] for r in matched) / total_diffs, 2),
        }

    sensitivity = {
        "solo_zero_parole_cambiate (net_chg == 0)": eval_rule(lambda r: r[4] == 0),
        "n_diffs >= 20 e ratio <= 1%": eval_rule(lambda r: r[1] >= 20 and r[5] <= 0.01),
        "n_diffs >= 10 e ratio <= 1%": eval_rule(lambda r: r[1] >= 10 and r[5] <= 0.01),
        "net_chg == 0 OPPURE (n_diffs >= 10 e ratio <= 1%) [regola precedente]": eval_rule(
            lambda r: r[4] == 0 or (r[1] >= 10 and r[5] <= 0.01)
        ),
        "net_chg == 0 OPPURE (n_diffs >= 10 e ratio <= 2%)": eval_rule(
            lambda r: r[4] == 0 or (r[1] >= 10 and r[5] <= 0.02)
        ),
        "net_chg == 0 OPPURE (n_diffs >= 20 e ratio <= 2%)": eval_rule(
            lambda r: r[4] == 0 or (r[1] >= 20 and r[5] <= 0.02)
        ),
    }

    # Regola definitiva "solo formato": parole_cambiate_nette == 0 OPPURE versioni in FORMAT_ONLY_VERSIONS.
    # Il precedente criterio (n_diffs >= 10 e ratio <= 0.01) e stato eliminato.
    # Due versioni del Codice appalti in cui la fonte ha cambiato e poi ripristinato la struttura. Si cercano per
    # atto e data: gli id dei commit cambiano a ogni ricostruzione del database.
    FORMAT_ONLY_EXTRA = {
        cid for cid, (act, _, eff, _) in commit_meta.items() if (act, eff) in FORMAT_ONLY_VERSIONS
    }
    format_only_cids: set[int] = {
        r[0] for r in results if (r[4] == 0 or r[0] in FORMAT_ONLY_EXTRA)
    }
    old_rule_cids = {r[0] for r in results if (r[4] == 0 or (r[1] >= 10 and r[5] <= 0.01))}
    zero_cids = {r[0] for r in results if r[4] == 0}
    format_only_diffs = sum(r[1] for r in results if r[0] in format_only_cids)

    # Top 25 commit piu grandi per numero di nodi toccati (diff)
    top25_raw = sorted(results, key=lambda r: (-r[1], r[0]))[:25]
    top25 = []
    top25_format_only_count = 0
    for rank, r in enumerate(top25_raw, 1):
        cid, nd, ow, nw, nc, rat = r
        act, ctype, eff, summ = commit_meta[cid]
        is_fmt = cid in format_only_cids
        if is_fmt:
            top25_format_only_count += 1
        top25.append(
            {
                "rank": rank,
                "commit_id": cid,
                "act_codice": act,
                "titolo": act_titles.get(act, ""),
                "effective_date": eff,
                "commit_type": ctype,
                "nodi_toccati": nd,
                "parole_prima": ow,
                "parole_dopo": nw,
                "parole_cambiate_nette": nc,
                "ratio_cambio_pct": round(rat * 100.0, 2),
                "solo_formato": is_fmt,
                "summary": summ,
            }
        )

    point4 = {
        "totale_commit_con_diff": total_commits_with_diffs,
        "totale_diff": total_diffs,
        "metodo": (
            "Per ogni commit con diff si confronta il multiset di parole sostanziali "
            "(alfanumeriche, senza divisioni strutturali, numeri di articolo/comma/lettera e rubriche) "
            "prima e dopo il commit. I nodi non toccati si elidono matematicamente. "
            "ratio = parole_cambiate_nette / (parole_prima + parole_dopo)."
        ),
        "distribuzione_nodi_x_ratio": dist_matrix,
        "sensitivita_soglie": sensitivity,
        "regola_solo_formato": "parole_cambiate_nette == 0 OR (act_codice, effective_date) IN " + repr(sorted(FORMAT_ONLY_VERSIONS)),
        "solo_formato_commits": len(format_only_cids),
        "solo_formato_diffs": format_only_diffs,
        "solo_formato_pct_diffs": round(100.0 * format_only_diffs / total_diffs, 2),
        "confronto_con_regola_precedente": {
            "regola_precedente": "parole_cambiate_nette == 0 OR (n_diffs >= 10 AND ratio <= 0.01)",
            "regola_precedente_commits": len(old_rule_cids),
            "regola_precedente_diffs": sum(r[1] for r in results if r[0] in old_rule_cids),
            "commit_rientrati": len(old_rule_cids - format_only_cids),
            "diff_rientrati": sum(r[1] for r in results if r[0] in (old_rule_cids - format_only_cids)),
            "commit_con_zero_parole_cambiate": len(zero_cids),
        },
        "top_25_commit_piu_grandi_solo_formato_count": top25_format_only_count,
        "top_25_commit_piu_grandi": top25,
    }

    # ---------- PUNTO 5: CLASSIFICHE RIFATTE ----------
    # Commit validi: effective_date <= as_of, commit_type in ('modification', 'repeal'), non solo_formato
    valid_cids: set[int] = set()
    valid_mod_cids: set[int] = set()
    valid_rep_cids: set[int] = set()
    by_act_versions: Counter[str] = Counter()
    by_act_diffs: Counter[str] = Counter()
    by_act_net_words: Counter[str] = Counter()
    by_year_total: Counter[int] = Counter()
    by_year_mod: Counter[int] = Counter()
    by_year_rep: Counter[int] = Counter()

    for cid, nd, ow, nw, nc, rat in results:
        act, ctype, eff, summ = commit_meta[cid]
        if not eff or eff > as_of:
            continue
        if cid in format_only_cids:
            continue
        valid_cids.add(cid)
        if ctype == "modification":
            valid_mod_cids.add(cid)
        elif ctype == "repeal":
            valid_rep_cids.add(cid)
        by_act_versions[act] += 1
        by_act_diffs[act] += nd
        by_act_net_words[act] += nc
        yr = int(eff[:4])
        if 1948 <= yr <= int(as_of[:4]):
            by_year_total[yr] += 1
            if ctype == "modification":
                by_year_mod[yr] += 1
            else:
                by_year_rep[yr] += 1

    # Info atti per le classifiche
    act_info = {
        r["codice"]: (r["titolo"], r["data_atto"], map_urn_tipo_label(extract_urn_tipo_raw(r["urn"])))
        for r in cur.execute("SELECT codice, titolo, data_atto, urn FROM law_acts")
    }

    top_most_modified = []
    for act, vcnt in by_act_versions.most_common(30):
        tit, da, tu = act_info.get(act, ("", None, None))
        top_most_modified.append(
            {
                "codice": act,
                "titolo": tit,
                "tipo_da_urn": tu,
                "data_atto": da,
                "versioni_testo_cambiato": vcnt,
                "diffs_count": by_act_diffs[act],
                "parole_cambiate_nette": by_act_net_words[act],
            }
        )

    # Verifica esplicita Statuto Universita di Ferrara
    ferrara_rows = cur.execute(
        """
        SELECT a.codice, a.titolo,
               (SELECT COUNT(*) FROM law_commits c WHERE c.act_codice = a.codice) AS commits_totali,
               (SELECT COUNT(*) FROM law_node_diffs d WHERE d.act_codice = a.codice) AS diffs_totali
        FROM law_acts a
        WHERE lower(a.titolo) LIKE '%ferrara%' AND lower(a.titolo) LIKE '%statuto%'
        ORDER BY commits_totali DESC
        LIMIT 3
        """
    ).fetchall()
    ferrara_check = [
        {
            "codice": r["codice"],
            "titolo": r["titolo"],
            "commits_totali_vecchia_classifica": r["commits_totali"],
            "diffs_totali": r["diffs_totali"],
            "versioni_testo_cambiato_nuova_classifica": by_act_versions.get(r["codice"], 0),
        }
        for r in ferrara_rows
    ]

    # Due classifiche separate per "Atti che ne hanno toccati di piu":
    # 1) Chi abroga in blocco: commit_type='repeal', OPPURE ultimo commit <= as_of di un atto
    #    repealed_by='testo' il cui summary inizia con 'Abrogat' (abrogazione totale in cui
    #    il contenitore articolo risulta 'modified' ma l'effetto e l'abrogazione dell'atto).
    # 2) Chi modifica il testo: tutti gli altri commit_type='modification' sostanziali <= as_of.
    last_cid_le_by_act: dict[str, int] = {
        r[0]: r[1]
        for r in cur.execute(
            "SELECT act_codice, MAX(id) FROM law_commits WHERE effective_date <= ? GROUP BY act_codice",
            (as_of,),
        ).fetchall()
    }
    repealed_testo_acts: set[str] = {
        r[0] for r in cur.execute("SELECT codice FROM law_acts WHERE repealed_by = 'testo'").fetchall()
    }
    effective_rep_cids: set[int] = set(valid_rep_cids)
    effective_mod_cids: set[int] = set()
    for cid in valid_mod_cids:
        act, ctype, eff, summ = commit_meta[cid]
        if (
            act in repealed_testo_acts
            and last_cid_le_by_act.get(act) == cid
            and (summ or "").startswith("Abrogat")
        ):
            effective_rep_cids.add(cid)
        else:
            effective_mod_cids.add(cid)

    rep_acts_by_src: dict[str, set[str]] = defaultdict(set)
    rep_links_by_src: Counter[str] = Counter()
    mod_acts_by_src: dict[str, set[str]] = defaultdict(set)
    mod_links_by_src: Counter[str] = Counter()

    for cid, src_cod, act_cod in cur.execute(
        """
        SELECT s.commit_id, s.source_codice, c.act_codice
        FROM law_commit_sources s
        JOIN law_commits c ON c.id = s.commit_id
        WHERE s.source_codice IS NOT NULL
        """
    ):
        if cid in effective_rep_cids:
            rep_acts_by_src[src_cod].add(act_cod)
            rep_links_by_src[src_cod] += 1
        elif cid in effective_mod_cids:
            mod_acts_by_src[src_cod].add(act_cod)
            mod_links_by_src[src_cod] += 1

    top_abrogatori_blocco = []
    for src_cod, acts_set in sorted(
        rep_acts_by_src.items(), key=lambda kv: (-len(kv[1]), -rep_links_by_src[kv[0]], kv[0])
    )[:30]:
        tit, da, tu = act_info.get(src_cod, ("", None, None))
        top_abrogatori_blocco.append(
            {
                "source_codice": src_cod,
                "titolo": tit,
                "tipo_da_urn": tu,
                "data_atto": da,
                "atti_abrogati": len(acts_set),
                "commit_abrogazione": rep_links_by_src[src_cod],
            }
        )

    top_modificatori_testo = []
    for src_cod, acts_set in sorted(
        mod_acts_by_src.items(), key=lambda kv: (-len(kv[1]), -mod_links_by_src[kv[0]], kv[0])
    )[:30]:
        tit, da, tu = act_info.get(src_cod, ("", None, None))
        top_modificatori_testo.append(
            {
                "source_codice": src_cod,
                "titolo": tit,
                "tipo_da_urn": tu,
                "data_atto": da,
                "atti_modificati": len(acts_set),
                "commit_modifica": mod_links_by_src[src_cod],
            }
        )

    versions_by_year = [
        {
            "anno": yr,
            "versioni_testo_cambiato": by_year_total.get(yr, 0),
            "modifiche": by_year_mod.get(yr, 0),
            "abrogazioni": by_year_rep.get(yr, 0),
        }
        for yr in range(1948, int(as_of[:4]) + 1)
    ]

    point5 = {
        "filtro": (
            f"effective_date <= '{as_of}', commit_type IN ('modification', 'repeal'), "
            "esclusi initial, metadata_only, commit solo_formato (regola definitiva: parole_cambiate_nette == 0 "
            "OPPURE 23G00044 alle date 2023-07-06 e 2023-09-20) e versioni future."
        ),
        "commit_validi_totali": len(valid_cids),
        "commit_validi_modifiche": len(valid_mod_cids),
        "commit_validi_abrogazioni": len(valid_rep_cids),
        "top_30_atti_piu_modificati": top_most_modified,
        "verifica_statuto_universita_ferrara": ferrara_check,
        "top_30_abrogatori_in_blocco": top_abrogatori_blocco,
        "top_30_modificatori_di_testo": top_modificatori_testo,
        "versioni_per_anno_1948_2026": versions_by_year,
    }
    # ---------- AGGIUNTA 1: date delle versioni valide per 11 atti ----------
    ATTI_11 = [
        ("030U1398", 346), ("042U0262", 300), ("088G0492", 263), ("072U0633", 259),
        ("086U0917", 232), ("006G0171", 212), ("092G0306", 173), ("040U1443", 139),
        ("098G0348", 114), ("070U0300", 23), ("047U0001", 22),
    ]
    valid_by_act: dict[str, list[tuple[str, int, str]]] = defaultdict(list)
    for cid in valid_cids:
        act, ctype, eff, summ = commit_meta[cid]
        valid_by_act[act].append((eff, cid, ctype))
    atti_11_out = []
    for cod, atteso in ATTI_11:
        rows_a = sorted(valid_by_act.get(cod, []), key=lambda x: (x[0], x[1]))
        a = cur.execute("SELECT titolo FROM law_acts WHERE codice = ?", (cod,)).fetchone()
        atti_11_out.append(
            {
                "codice": cod,
                "titolo": a["titolo"] if a else "",
                "conteggio": len(rows_a),
                "conteggio_atteso": atteso,
                "coincide_con_atteso": len(rows_a) == atteso,
                "di_cui_modifiche": sum(1 for x in rows_a if x[2] == "modification"),
                "di_cui_abrogazioni": sum(1 for x in rows_a if x[2] == "repeal"),
                "effective_date": [x[0] for x in rows_a],
                "commit_id": [x[1] for x in rows_a],
            }
        )
    point5["aggiunta_1_date_versioni_valide_11_atti"] = {
        "filtro": (
            f"Una voce per commit valido: commit_type IN ('modification', 'repeal'), effective_date <= '{as_of}', "
            "esclusi initial, metadata_only, solo formato (regola definitiva) e versioni future. "
            "effective_date ordinate cronologicamente; commit_id nella stessa posizione."
        ),
        "tutti_coincidenti": all(x["coincide_con_atteso"] for x in atti_11_out),
        "atti": atti_11_out,
    }

    # ---------- AGGIUNTA 2: leggi finanziarie, di stabilita e di bilancio 2001-2026 ----------
    diffs_by_cid = {r[0]: r[1] for r in results}
    fin_rows = cur.execute(
        """
        SELECT codice, titolo, data_atto, gu_date, urn
        FROM law_acts
        WHERE urn LIKE 'urn:nir:stato:legge:%'
          AND (
            lower(titolo) LIKE '%legge finanziaria%'
            OR lower(titolo) LIKE '%legge di stabilit%'
            OR lower(titolo) LIKE 'bilancio di previsione dello stato per l''anno finanziario%'
          )
        ORDER BY coalesce(data_atto, gu_date), codice
        """
    ).fetchall()
    anno_re = re.compile(r"anno finanziario (\d{4})|(?:finanziaria|stabilit\S*)\s+(\d{4})", re.IGNORECASE)
    serie: dict[int, list[dict[str, Any]]] = defaultdict(list)
    bilancio_separate: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in fin_rows:
        tit = r["titolo"] or ""
        m = anno_re.search(tit)
        if not m:
            continue
        anno = int(m.group(1) or m.group(2))
        if not (2001 <= anno <= 2026):
            continue
        low = tit.lower().lstrip()
        # Esclude leggi di conversione e altri atti che citano la finanziaria solo nel titolo
        if not (low.startswith("disposizioni per la formazione del bilancio") or low.startswith("bilancio di previsione dello stato")):
            continue
        is_bilancio = low.startswith("bilancio di previsione dello stato")
        is_manovra_sep = ("legge finanziaria" in low) or ("legge di stabilit" in low)
        rec = {
            "anno_finanziario": anno,
            "codice": r["codice"],
            "titolo": tit,
            "data_atto": r["data_atto"],
        }
        if is_manovra_sep:
            rec["tipo_legge"] = "legge finanziaria" if "legge finanziaria" in low else "legge di stabilita"
            serie[anno].append(rec)
        elif is_bilancio:
            if anno >= 2017:
                rec["tipo_legge"] = "legge di bilancio"
                serie[anno].append(rec)
            else:
                rec["tipo_legge"] = "legge di bilancio (separata dalla finanziaria/stabilita)"
                bilancio_separate[anno].append(rec)

    links_by_src: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for cid, src_cod, act_cod in cur.execute(
        """
        SELECT s.commit_id, s.source_codice, c.act_codice
        FROM law_commit_sources s
        JOIN law_commits c ON c.id = s.commit_id
        WHERE s.source_codice IS NOT NULL
        """
    ):
        links_by_src[src_cod].append((cid, act_cod))

    def fin_metrics(rec: dict[str, Any]) -> dict[str, Any]:
        mod_acts: set[str] = set(); rep_acts: set[str] = set()
        mod_commits: set[int] = set(); rep_commits: set[int] = set()
        for cid, act_cod in links_by_src.get(rec["codice"], []):
            if cid in effective_mod_cids:
                mod_acts.add(act_cod); mod_commits.add(cid)
            elif cid in effective_rep_cids:
                rep_acts.add(act_cod); rep_commits.add(cid)
        out = dict(rec)
        out.update(
            {
                "atti_modificati": len(mod_acts),
                "commit_modifica": len(mod_commits),
                "diff_modifica": sum(diffs_by_cid.get(c, 0) for c in mod_commits),
                "atti_abrogati": len(rep_acts),
                "commit_abrogazione": len(rep_commits),
            }
        )
        return out

    serie_out = []
    for anno in range(2001, 2027):
        for rec in serie.get(anno, []):
            serie_out.append(fin_metrics(rec))
    bil_sep_out = []
    for anno in range(2001, 2017):
        for rec in bilancio_separate.get(anno, []):
            bil_sep_out.append(fin_metrics(rec))
    anni_coperti = sorted({x["anno_finanziario"] for x in serie_out})
    point5["aggiunta_2_leggi_finanziarie_stabilita_bilancio_2001_2026"] = {
        "criterio": (
            "Per ogni anno finanziario dal 2001 al 2026 la legge annuale di manovra: legge finanziaria "
            "(anni finanziari 2001-2010), legge di stabilita (2011-2016), legge di bilancio (2017-2026, "
            "da quando la legge di bilancio contiene anche la parte sostanziale). Individuate dal titolo "
            "e limitate alle leggi dello Stato. Le leggi di bilancio separate dal 2001 al 2016 sono "
            "elencate a parte. Metriche sui commit validi con la regola definitiva ed effective_date <= as_of; "
            "modifiche e abrogazioni separate con lo stesso criterio delle due classifiche del punto 5."
        ),
        "anni_coperti": len(anni_coperti),
        "anni_mancanti": [a for a in range(2001, 2027) if a not in anni_coperti],
        "leggi": serie_out,
        "leggi_di_bilancio_separate_2001_2016": bil_sep_out,
    }
    return point4, point5


def analyze_point_6(con: sqlite3.Connection) -> dict[str, Any]:
    cur = con.cursor()
    dec = cur.execute(
        """
        SELECT CASE WHEN data_atto IS NULL OR data_atto = '' THEN NULL
                    ELSE (CAST(substr(data_atto, 1, 4) AS INTEGER) / 10) * 10 END AS d,
               COUNT(*) AS n
        FROM law_acts
        GROUP BY d
        ORDER BY d
        """
    ).fetchall()
    by_decade = [
        {"decade": str(r["d"]) if r["d"] is not None else "(data non indicata)", "acts": r["n"]}
        for r in dec
    ]

    gu_null = cur.execute(
        "SELECT COUNT(*) FROM law_acts WHERE gu_date IS NULL OR gu_date = ''"
    ).fetchone()[0]
    da_null = cur.execute(
        "SELECT COUNT(*) FROM law_acts WHERE data_atto IS NULL OR data_atto = ''"
    ).fetchone()[0]

    no_date_acts = [
        {
            "codice": r["codice"],
            "titolo": r["titolo"],
            "urn": r["urn"],
            "tipo": r["tipo"],
            "tipo_da_urn": map_urn_tipo_label(extract_urn_tipo_raw(r["urn"])),
            "data_atto": r["data_atto"],
            "gu_date": r["gu_date"],
        }
        for r in cur.execute(
            """
            SELECT codice, titolo, urn, tipo, data_atto, gu_date
            FROM law_acts
            WHERE data_atto IS NULL OR data_atto = ''
            ORDER BY codice
            """
        ).fetchall()
    ]

    return {
        "campo_usato_da_by_decade": "data_atto",
        "data_atto_mancanti": da_null,
        "gu_date_mancanti": gu_null,
        "by_decade": by_decade,
        "atti_senza_data_atto": no_date_acts,
    }


def analyze_point_7(con: sqlite3.Connection) -> list[dict[str, Any]]:
    cur = con.cursor()
    # Per atto e data: l'id del commit cambia a ogni ricostruzione
    specs = [
        ("Costituzione art. 117 (2001)", "047U0001", "2001-11-08", "art_117"),
        ("Costituzione art. 9 (2022)", "047U0001", "2022-03-09", "art_9"),
        ("Costituzione art. 33 (2023)", "047U0001", "2023-10-22", "art_33"),
        ("Statuto dei lavoratori art. 18 (2012)", "070U0300", "2012-07-18", "art_18"),
    ]
    out = []
    for label, act_codice, effective_date, art_prefix in specs:
        commits = cur.execute(
            """
            SELECT id, effective_date, summary FROM law_commits
            WHERE act_codice = ? AND effective_date = ? AND commit_type = 'modification'
            """,
            (act_codice, effective_date),
        ).fetchall()
        if len(commits) != 1:
            raise ValueError(f"{label}: attesa 1 modifica al {effective_date}, trovate {len(commits)}")
        c = commits[0]
        commit_id = c["id"]
        a = cur.execute(
            "SELECT codice, titolo, urn, data_atto FROM law_acts WHERE codice = ?",
            (act_codice,),
        ).fetchone()
        srcs = [
            dict(s)
            for s in cur.execute(
                "SELECT source_codice, source_label, source_urn, event_date FROM law_commit_sources WHERE commit_id = ?",
                (commit_id,),
            ).fetchall()
        ]
        diffs = cur.execute(
            """
            SELECT d.node_key, d.eid, d.node_type, d.change_type,
                   d.words_added, d.words_deleted, d.word_diff, d.meta_diff,
                   o.num AS old_num, o.heading AS old_heading, o.text_body AS old_text,
                   n.num AS new_num, n.heading AS new_heading, n.text_body AS new_text
            FROM law_node_diffs d
            LEFT JOIN law_nodes o ON o.node_hash = d.old_node_hash
            LEFT JOIN law_nodes n ON n.node_hash = d.new_node_hash
            WHERE d.commit_id = ? AND (d.node_key = ? OR d.node_key LIKE ?)
            ORDER BY d.id
            """,
            (commit_id, art_prefix, art_prefix + "__%"),
        ).fetchall()
        if not diffs:
            raise ValueError(f"{label}: nessuna modifica a {art_prefix} il {effective_date}")

        nodes_out = []
        for d in diffs:
            nodes_out.append(
                {
                    "node_key": d["node_key"],
                    "node_type": d["node_type"],
                    "change_type": d["change_type"],
                    "words_added": d["words_added"],
                    "words_deleted": d["words_deleted"],
                    "old_num": d["old_num"],
                    "old_heading": d["old_heading"],
                    "new_num": d["new_num"],
                    "new_heading": d["new_heading"],
                    "testo_prima": d["old_text"],
                    "testo_dopo": d["new_text"],
                    "word_diff": d["word_diff"],
                    "meta_diff": d["meta_diff"],
                }
            )
        out.append(
            {
                "esempio": label,
                "act_codice": act_codice,
                "act_titolo": a["titolo"],
                "commit_id": commit_id,
                "effective_date": c["effective_date"],
                "summary": c["summary"],
                "fonti_modificatrici": srcs,
                "nodi_diff": nodes_out,
            }
        )
    return out


def build_report(data: dict[str, Any], json_path: Path, showcase_path: Path | None) -> str:
    p1 = data["punto_1_tipo_di_atto"]
    p2 = data["punto_2_testo_a_oggi"]
    p3 = data["punto_3_abrogazioni"]
    p4 = data["punto_4_cambi_veri_vs_formato"]
    p5 = data["punto_5_classifiche"]
    p6 = data["punto_6_decenni"]
    p7 = data["punto_7_esempi"]

    json_bytes = json_path.stat().st_size
    json_sha = hashlib.sha256(json_path.read_bytes()).hexdigest()

    sc = None
    if showcase_path and showcase_path.exists():
        sc = json.loads(showcase_path.read_text(encoding="utf-8"))

    lines: list[str] = []
    lines.append("DODICESIMO GIRO (ROUND 12): DATI PER LA PAGINA PUBBLICA (PR 1116)")
    lines.append(f"Data di riferimento (as_of): {data['as_of']}")
    lines.append(f"Database: {data['source_db_sha256'][:12]}... (sha256, sola lettura)")
    lines.append(f"File JSON: normativa-studio.json ({json_bytes:,} byte, {json_bytes/1024:.1f} KB, sha256 {json_sha})")
    lines.append("")

    # Confronto rapido con la vetrina attuale
    lines.append("== CONFRONTO CON LA VETRINA ATTUALE (dvns_law_versioning_showcase.json) ==")
    if sc:
        gs = sc["global_stats"]
        old_empty_tipo = next((x["acts"] for x in gs["by_tipo"] if x["tipo"] == "(non indicato)"), 0)
        old_rep = gs["repealed_breakdown"]
        old_top1 = gs["top_most_modified_acts"][0]
        old_omni1 = gs["top_omnibus_sources"][0]
        lines.append(f"- Atti senza tipo: {old_empty_tipo:,} (vetrina attuale, campo tipo) -> {p1['senza_tipo_da_urn_count']:,} (con tipo_da_urn)")
        lines.append(f"- Atti con versioni future (> {data['as_of']}): inclusi in vetrina -> esclusi ({p2['atti_con_versioni_future']:,} atti, {p2['commit_futuri_totali']:,} commit futuri)")
        part = p3["partizione_mutualmente_esclusiva"]
        lines.append(
            f"- Abrogazioni: vetrina attuale = testo {old_rep['testo']:,} + elenco {old_rep['elenco']:,} + nessuna {old_rep['']:,}; "
            f"a oggi ({data['as_of']}) = abrogati entro as_of {part['abrogati_entro_as_of']:,} "
            f"(testo {part['abrogati_entro_as_of_dettaglio']['da_testo']:,} + elenco {part['abrogati_entro_as_of_dettaglio']['da_elenco']:,}), "
            f"abrogati futuri {part['abrogati_con_effetto_futuro']:,}, "
            f"DL decaduti/non convertiti {part['decreti_legge_decaduti_o_non_convertiti']:,}, "
            f"nessuna abrogazione {part['nessuna_abrogazione_trovata']:,}"
        )
        lines.append(
            f"- Diff solo formato (regola definitiva: parole_cambiate_nette == 0 OPPURE 23G00044 alle date 2023-07-06 e 2023-09-20): 0 filtrati in vetrina -> "
            f"{p4['solo_formato_commits']:,} commit e {p4['solo_formato_diffs']:,} diff "
            f"({p4['solo_formato_pct_diffs']}% di {p4['totale_diff']:,})"
        )
        new_top1 = p5["top_30_atti_piu_modificati"][0]
        lines.append(
            f"- Primo atto piu modificato: {old_top1['codice']} ({old_top1['commits_count']} commit totali in vetrina) -> "
            f"{new_top1['codice']} ({new_top1['versioni_testo_cambiato']} versioni con testo davvero cambiato)"
        )
        lines.append(
            f"- Statuto Universita di Ferrara: in vetrina aveva {p5['verifica_statuto_universita_ferrara'][0]['commits_totali_vecchia_classifica']} commit e "
            f"{p5['verifica_statuto_universita_ferrara'][0]['diffs_totali']} diff -> ora {p5['verifica_statuto_universita_ferrara'][0]['versioni_testo_cambiato_nuova_classifica']} versioni (esce dalla classifica)"
        )
        new_rep1 = p5["top_30_abrogatori_in_blocco"][0]
        new_mod1 = p5["top_30_modificatori_di_testo"][0]
        lines.append(
            f"- Atti che ne toccano di piu: vetrina unica (1o {old_omni1['source_codice']}, {old_omni1['acts_modified']:,} atti) -> "
            f"due classifiche separate: abrogatori in blocco (1o {new_rep1['source_codice']}, {new_rep1['atti_abrogati']:,} atti) e "
            f"modificatori di testo (1o {new_mod1['source_codice']}, {new_mod1['atti_modificati']:,} atti)"
        )
    lines.append("")

    # Punto 1
    lines.append("== 1. TIPO DI ATTO (tipo_da_urn) ==")
    lines.append(f"- Campo tipo originale vuoto: {p1['tipo_originale_vuoto']:,} su {p1['totale_atti']:,} atti (pieno per {p1['tipo_originale_pieno']:,}, solo 7 tipi di una parola).")
    lines.append(f"- Dove si perde tipo: {p1['origine_perdita_tipo']}")
    lines.append(f"- Conflitti tra tipo pieno e tipo_da_urn: {p1['mismatches_tipo_vs_urn_count']} (e {p1['mismatches_frbr_vs_urn_count']} tra URN e frbr_uri).")
    lines.append(f"- Atti rimasti senza tipo_da_urn: {p1['senza_tipo_da_urn_count']} (motivo: {p1['senza_tipo_da_urn_motivi']}; 11 atti 2026 senza metadati/URN e 012G0202).")
    lines.append("- Confronto con l'ordine di grandezza atteso (vecchio archivio -> attuale):")
    for row in p1["confronto_ordine_di_grandezza"]:
        lines.append(f"  * {row['tipo_da_urn']}: {row['trovato_v8']:,} (atteso ~{row['atteso_vecchio_archivio']:,}, delta {row['differenza']:+,})")
    lines.append("")

    # Punto 2
    lines.append(f"== 2. TESTO A OGGI ({data['as_of']}), NON TESTO FUTURO ==")
    lines.append(f"- Atti con almeno una versione con effective_date > {data['as_of']}: {p2['atti_con_versioni_future']:,} ({p2['commit_futuri_totali']:,} commit: " +
                 ", ".join(f"{x['commit_type']}={x['commits']}" for x in p2["commit_futuri_per_tipo"]) + ").")
    lines.append("- Verifica atti chiave:")
    for k in p2["verifica_atti_chiave"]:
        lines.append(
            f"  * {k['codice']} ({k['label']}): ultima assoluta {k['ultima_effective_date_assoluta']} ({k['nodi_versione_assoluta']} nodi) "
            f"-> a oggi {k['ultima_effective_date_entro_as_of']} ({k['nodi_versione_as_of']} nodi)"
        )
    lines.append("")

    # Punto 3
    lines.append(f"== 3. ABROGAZIONI A OGGI ({data['as_of']}) ==")
    part = p3["partizione_mutualmente_esclusiva"]
    lines.append(f"- Abrogati con effetto entro {data['as_of']}: {part['abrogati_entro_as_of']:,} (da testo: {part['abrogati_entro_as_of_dettaglio']['da_testo']:,}; da elenco: {part['abrogati_entro_as_of_dettaglio']['da_elenco']:,})")
    lines.append(f"- Abrogati con effetto futuro (> {data['as_of']}): {part['abrogati_con_effetto_futuro']:,} (13 al 2027-01-01 tra cui TUIR 086U0917 e D.Lgs. 74/2000 000G0112; 1 al 2028-01-01: 098G0515)")
    lines.append(f"- Decreti-legge decaduti o non convertiti: {part['decreti_legge_decaduti_o_non_convertiti']:,} (riconoscibili nel testo: 'DECRETO DECADUTO' / 'non convertito' / 'mancata conversione')")
    lines.append(f"- Nessuna abrogazione trovata: {part['nessuna_abrogazione_trovata']:,}")
    lines.append(f"- Somma verifica: {part['somma_verifica']:,}")
    el = p3["abrogati_da_elenco_analisi"]
    lines.append(
        f"- Abrogati 'da elenco' ({el['totale_repealed_by_elenco']:,} totali): "
        f"{el['di_cui_dl_decaduti']:,} sono DL decaduti, {el['di_cui_con_nota_provvedimento_revocato']:,} hanno nota 'PROVVEDIMENTO REVOCATO', "
        f"{el['di_cui_con_fonte_in_law_commit_sources']:,} hanno almeno una fonte in law_commit_sources; per i restanti l'elenco di Normattiva "
        "fornisce solo codice e gu_date senza indicare l'atto abrogante."
    )
    lines.append("  Primi 10 atti collegati in law_commit_sources su atti 'da elenco':")
    for s in el["top_30_atti_collegati_da_elenco"][:10]:
        lines.append(f"  * {s['source_label']} ({s['source_codice']}): {s['atti_da_elenco_collegati']:,} atti")
    lines.append("")

    # Punto 4
    lines.append("== 4. CAMBI VERI E CAMBI DI FORMATO ==")
    lines.append(f"- Commit con diff analizzati: {p4['totale_commit_con_diff']:,} ({p4['totale_diff']:,} diff).")
    lines.append("- Distribuzione completa [commit (diff)] per nodi toccati x ratio cambio parole nette (solo descrittiva: la regola definitiva non usa nodi toccati ne ratio):")
    rb_names = ["0%", "(0-1%]", "(1-2%]", "(2-5%]", "(5-10%]", "(10-25%]", "(25-100%]"]
    lines.append(f"  {'Nodi':<8} | " + " | ".join(f"{r:>13}" for r in rb_names))
    for row in p4["distribuzione_nodi_x_ratio"]:
        vals = []
        for r in rb_names:
            c = row["fasce_ratio"][r]
            vals.append(f"{c['commits']:>5}({c['diffs']:>6})")
        lines.append(f"  {row['nodi_toccati_fascia']:<8} | " + " | ".join(vals))
    lines.append("- Conteggi per criteri alternativi, solo per confronto (non usati):")
    for k, v in p4["sensitivita_soglie"].items():
        lines.append(f"  * {k}: {v['commits']:,} commit, {v['diffs']:,} diff ({v['pct_diffs']}%)")
    lines.append(
        f"- Regola definitiva applicata per il punto 5 ({p4['regola_solo_formato']}): "
        f"{p4['solo_formato_commits']:,} commit, {p4['solo_formato_diffs']:,} diff "
        f"({p4['solo_formato_pct_diffs']}% del totale)."
    )
    lines.append(
        f"- Primi 25 commit piu grandi: {p4['top_25_commit_piu_grandi_solo_formato_count']} su 25 sono solo formato "
        "."
    )
    lines.append("")

    # Punto 5
    lines.append("== 5. CLASSIFICHE RIFATTE (testo davvero cambiato, <= as_of) ==")
    lines.append(f"- Commit sostanziali validi: {p5['commit_validi_totali']:,} (modifiche: {p5['commit_validi_modifiche']:,}, abrogazioni: {p5['commit_validi_abrogazioni']:,}).")
    lines.append("- Top 10 atti piu modificati:")
    for i, x in enumerate(p5["top_30_atti_piu_modificati"][:10], 1):
        lines.append(f"  {i:2d}. {x['codice']} ({x['versioni_testo_cambiato']} versioni, {x['diffs_count']:,} diff): {x['titolo'][:75]}")
    lines.append("- Top 10 atti che abrogano in blocco:")
    for i, x in enumerate(p5["top_30_abrogatori_in_blocco"][:10], 1):
        lines.append(f"  {i:2d}. {x['source_codice']} ({x['atti_abrogati']:,} atti): {x['titolo'][:75]}")
    lines.append("- Top 10 atti che modificano il testo:")
    for i, x in enumerate(p5["top_30_modificatori_di_testo"][:10], 1):
        lines.append(f"  {i:2d}. {x['source_codice']} ({x['atti_modificati']:,} atti, {x['commit_modifica']:,} commit): {x['titolo'][:75]}")
    y_sum = sum(x["versioni_testo_cambiato"] for x in p5["versioni_per_anno_1948_2026"])
    y_max = max(p5["versioni_per_anno_1948_2026"], key=lambda x: x["versioni_testo_cambiato"])
    lines.append(f"- Versioni 1948-2026 con testo davvero cambiato: {y_sum:,} totali; picco nel {y_max['anno']} ({y_max['versioni_testo_cambiato']:,}: {y_max['modifiche']:,} modifiche, {y_max['abrogazioni']:,} abrogazioni).")
    lines.append("")

    cp = p4["confronto_con_regola_precedente"]
    lines.append(
        f"- Rispetto alla regola precedente ({cp['regola_precedente_commits']:,} commit, {cp['regola_precedente_diffs']:,} diff): "
        f"rientrano {cp['commit_rientrati']:,} commit e {cp['diff_rientrati']:,} diff; "
        f"commit con zero parole cambiate: {cp['commit_con_zero_parole_cambiate']:,}, piu i 2 commit del Codice appalti."
    )
    lines.append("")

    a1 = p5["aggiunta_1_date_versioni_valide_11_atti"]
    lines.append("== AGGIUNTA 1. DATE DELLE VERSIONI VALIDE PER 11 ATTI (effective_date <= as_of) ==")
    for x in a1["atti"]:
        lines.append(
            f"- {x['codice']}: {x['conteggio']} versioni (atteso {x['conteggio_atteso']}, "
            f"{'coincide' if x['coincide_con_atteso'] else 'NON COINCIDE'}; modifiche {x['di_cui_modifiche']}, abrogazioni {x['di_cui_abrogazioni']}) | {x['titolo'][:70]}"
        )
    lines.append(f"- Tutti coincidenti con i valori attesi: {'si' if a1['tutti_coincidenti'] else 'no'}")
    lines.append("")

    a2 = p5["aggiunta_2_leggi_finanziarie_stabilita_bilancio_2001_2026"]
    lines.append("== AGGIUNTA 2. LEGGI FINANZIARIE, DI STABILITA E DI BILANCIO, ANNI FINANZIARI 2001-2026 ==")
    lines.append(f"- Anni coperti: {a2['anni_coperti']} su 26; anni mancanti: {a2['anni_mancanti'] or 'nessuno'}; leggi nella serie: {len(a2['leggi'])}")
    lines.append("  anno | codice | tipo | atti modificati | commit modifica | diff modifica | atti abrogati")
    for x in a2["leggi"]:
        lines.append(
            f"  {x['anno_finanziario']} | {x['codice']} | {x['tipo_legge']} | {x['atti_modificati']:,} | {x['commit_modifica']:,} | {x['diff_modifica']:,} | {x['atti_abrogati']:,}"
        )
    lines.append(f"- Leggi di bilancio separate dal 2001 al 2016 (elencate a parte): {len(a2['leggi_di_bilancio_separate_2001_2016'])}")
    for x in a2["leggi_di_bilancio_separate_2001_2016"]:
        lines.append(
            f"  {x['anno_finanziario']} | {x['codice']} | atti modificati {x['atti_modificati']:,} | commit {x['commit_modifica']:,} | diff {x['diff_modifica']:,} | atti abrogati {x['atti_abrogati']:,}"
        )
    lines.append("")

    # Punto 6
    lines.append("== 6. DECENNI E 68 ATTI SENZA DATA ==")
    lines.append(f"- Campo usato da by_decade: {p6['campo_usato_da_by_decade']} (data_atto mancante per {p6['data_atto_mancanti']} atti; gu_date mancante per {p6['gu_date_mancanti']} atti).")
    lines.append("- L'elenco completo dei 68 atti senza data_atto e in normativa-studio.json (punto_6_decenni.atti_senza_data_atto).")
    lines.append("")

    # Punto 7
    lines.append("== 7. ESEMPI COMPLETI SENZA TAGLI ==")
    for ex in p7:
        tot_chars = sum(len(n["testo_prima"] or "") + len(n["testo_dopo"] or "") + len(n["word_diff"] or "") for n in ex["nodi_diff"])
        srcs = ", ".join(s["source_label"] for s in ex["fonti_modificatrici"])
        lines.append(f"- {ex['esempio']} | commit {ex['commit_id']} ({ex['effective_date']}) | fonte: {srcs} | nodi: {len(ex['nodi_diff'])} | caratteri completi: {tot_chars:,}")

    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Genera i dati della pagina pubblica dal DB in sola lettura.")
    ap.add_argument("--db", required=True, help="Percorso al file SQLite")
    ap.add_argument("--as-of", default=DEFAULT_AS_OF, help="Data di riferimento YYYY-MM-DD")
    ap.add_argument("--out-dir", required=True, help="Cartella di output")
    ap.add_argument("--showcase-json", default=None, help="Vetrina attuale per confronto nel report")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / "normativa-studio.json"
    out_report = out_dir / "report_round12.txt"

    con = connect_ro(args.db)
    try:
        p1 = analyze_point_1(con)
        p2 = analyze_point_2(con, args.as_of)
        p3 = analyze_point_3(con, args.as_of)
        p4, p5 = analyze_point_4_and_5(con, args.as_of)
        p6 = analyze_point_6(con)
        p7 = analyze_point_7(con)
    finally:
        con.close()

    payload = {
        "as_of": args.as_of,
        "source": "Normattiva (dati pubblici)",
        "source_db_sha256": file_sha256(Path(args.db)),
        "punto_1_tipo_di_atto": p1,
        "punto_2_testo_a_oggi": p2,
        "punto_3_abrogazioni": p3,
        "punto_4_cambi_veri_vs_formato": p4,
        "punto_5_classifiche": p5,
        "punto_6_decenni": p6,
        "punto_7_esempi": p7,
    }

    # JSON compatto per restare ampiamente sotto 300 KB
    out_json.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    showcase_p = Path(args.showcase_json) if args.showcase_json else None
    report_txt = build_report(payload, out_json, showcase_p)
    out_report.write_text(report_txt, encoding="utf-8")

    print(f"OK: {out_json} ({out_json.stat().st_size:,} byte)")
    print(f"OK: {out_report} ({out_report.stat().st_size:,} byte)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
