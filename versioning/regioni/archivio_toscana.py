"""Archivio locale della Toscana. Uso: python3 -m versioning.regioni.archivio_toscana CARTELLA_DATI elenco_atti.json archivio.db   (non scarica nulla; serve pdftotext)"""

import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor

from versioning.regioni.archivio import Archivio, norma
from versioning.regioni.multivigenza import versioni
from versioning.regioni.note import MESI
from versioning.regioni.pdfart import leggi
from versioning.regioni.rinvii import AZ, leggi_in, subiti

B = "https://raccoltanormativa.consiglio.regione.toscana.it/"
idd = lambda h: hashlib.sha256(h.encode()).hexdigest()[:12]
sp = lambda x: re.sub(r"\s+", " ", x or "").strip()
loc = lambda e: e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""


def giorno(x, dal="1970-01-01"):
    """la data solo se esiste davvero e non viene prima della legge: il sito a volte scrive '--' o '.197-46-05'"""
    try:
        return x if re.fullmatch(r"\d{4}-\d\d-\d\d", x or "") and datetime.date.fromisoformat(x) and x >= dal else None
    except ValueError:
        return None


def testo(e):
    return (e.text or "") + "".join(
        (testo(x) if loc(x) not in ("noteRef", "note") else "")
        + (" " if loc(x) in ("num", "heading", "p", "list", "clause", "content") else "")
        + (x.tail or "")
        for x in e
    )


def chiave(x):
    m = re.search(
        r"(\d+)\s*[°º]?\s*[-.]?\s*((?:bis|ter|quater|quinquies|sexies|septies|octies|novies|decies|undecies|duodecies)?(?:\s*\.?\s*\d+)?)\b",
        x,
        re.I,
    )
    return sp(m[1].lstrip("0") + " " + m[2].lower()) if m else sp(x) or "senza numero"


DP = re.compile(
    r"\bd\s?\.?\s?p\s?\.?\s?g\s?\.?\s?r\s?\.?\s*(?:(\d{1,2})[°º]?\s+("
    + "|".join(MESI)
    + r")\s+(\d{4})\s*,?\s*)?n?\s?\.?\s*(\d+)\s*/?\s*R(?:\s*/\s*(\d{4}))?",
    re.I,
)
MM = "|".join(MESI)


def aggiusta(n):
    """refusi ricorrenti nelle note toscane: "con R. 2 aprile", "conl.r.", "sostituito l.r.", "brogata con", "9luglio", "2004. n. 5" """
    n = re.sub(r"\b(?:reg(?:olamento)?\.?)\s*(?:\(int(?:erno|\.)?\)|interno)(?=\s+\d)", "Regolamento", n, flags=re.I)
    n = re.sub(r"\bd\.?p[.,]g\.?r\.", "d.p.g.r.", n, flags=re.I)
    n = re.sub(r"\bfebraio\b", "febbraio", n, flags=re.I)
    n = re.sub(r"(\d{4}),?\s+n,\s*(?=\d)", r"\1, n. ", n)
    n = re.sub(r"\bl[.:]\s?r\.{1,2}(?=\s)", "l.r.", n, flags=re.I)
    n = re.sub(r"^(\W*)brogat", r"\1Abrogat", sp(n))
    n = re.sub(r"\bcon(?=l\.? ?r)", "con ", n, flags=re.I)
    n = re.sub(
        r"\b(con|dalla|dall)\s+R\.\s*(?=\d{1,2}\W*\s*(?:" + MM + r")\b|n\.\s*\d+\s+del\s+\d{4})",
        r"\1 l.r. ",
        n,
        flags=re.I,
    )
    n = re.sub(
        r"\b((?:abrogat|sostituit|modificat|inserit|aggiunt|soppress)[oaie]) (?=l\. ?r\.)", r"\1 con ", n, flags=re.I
    )
    n = re.sub(r"(\d)(?=(?:" + MM + r")\b)", r"\1 ", n, flags=re.I)
    return re.sub(r"(\b\d{4})\.\s*(?=n\.)", r"\1, ", n)


def rinvii(n):
    """(azione, e' legge, anno, numero, data) di chi ha cambiato questo testo"""
    n = re.sub(
        r"(\bn\.\s*\d+(?:/R)?)\s*\([^()]*\)", r"\1", aggiusta(n)
    )  # il titolo tra parentesi puo' citare altre leggi
    out = [(az, L, a, num, d) for az, (L, a), num, d in subiti(n)]
    for m in DP.finditer(n):
        q = [z for z in AZ.finditer(n[: m.start()])]
        if q and re.search(r"\b(?:con|dal|da|dall|dalla|del)\b", n[q[-1].end() : m.start()], re.I) and (m[3] or m[5]):
            out.append(
                (
                    q[-1][1].lower(),
                    False,
                    int(m[3] or m[5]),
                    m[4] + "/R",
                    f"{m[3]}-{MESI[m[2].lower()]:02d}-{int(m[1]):02d}" if m[3] else None,
                )
            )
    return out


def akn(f):
    r = ET.parse(f).getroot()
    A = {}
    T = lambda n: [e for e in r.iter() if loc(e) == n]
    for a in T("article"):
        nu = [x for x in a if loc(x) == "num"]
        he = [x for x in a if loc(x) == "heading"]
        z = testo(nu[0]) if nu else ""
        # articolo senza numero proprio: il numero sta nella rubrica ("Art. 1 - Finalita'")
        if not sp(z) and he and re.match(r"\s*art(?:\.|icolo)\s*(?:\d|unico)", testo(he[0]), re.I):
            z = re.split(r"\s[-–]\s", testo(he[0]))[0]
        c = b = "unico" if re.search(r"\bunic[oa]\b", z, re.I) else chiave(z)
        i = 2
        while c in A:
            c = f"{b}#{i}"
            i += 1
        A[c] = sp(" ".join(testo(x) for x in a if loc(x) != "num"))
    p = T("publication")
    ti = T("docTitle")
    bo = T("body")
    return dict(
        pubbl=p[0].get("date") if p else None,
        titolo=sp(testo(ti[0])) if ti else None,
        arts=A,
        note=[sp("".join(n.itertext())) for n in T("note")],
        tolto=any(b.get("status") == "removed" for b in bo),
        corpo=sp(" ".join(testo(b) for b in bo)),
    )


def pdf(f):
    if not (os.path.exists(f) and os.path.getsize(f)):
        return None
    try:
        g, a, n = leggi(f, True)
    except Exception:
        return None
    m = re.fullmatch(r"(\d\d)/(\d\d)/(\d{4})", g or "")
    return (giorno(f"{m[3]}-{m[2]}-{m[1]}") if m else None, a, n)


def uno(x):
    C, u = x
    k = re.sub(r"[^\w.-]+", "_", u.split("regione.toscana:")[-1])
    f = f"{C}/atti/{k}.html"
    t = open(f, encoding="utf8", errors="replace").read() if os.path.exists(f) else ""
    try:
        at = akn(f"{C}/akn/{k}.xml")
    except (OSError, ET.ParseError):
        at = None
    if at:
        at["scritta"] = at["pubbl"]
        at["pubbl"] = giorno(at["pubbl"], re.search(r":(\d{4}-\d\d-\d\d);", u)[1])
    o = re.search(r"file_path=(originali/[\w.-]+\.pdf)", t)
    V = []
    vis = set()
    for h, e, n in versioni(t):
        if h in vis:
            continue
        vis.add(h)
        V.append((e, f"{k}__{idd(h)}.pdf", pdf(f"{C}/pdf/{k}__{idd(h)}.pdf")))
    o = o and o[1]
    if not o and os.path.exists(f"{C}/storico/{k}.pdf"):
        o = f"storico/{k}.pdf"
    if at and not at["arts"] and not at["corpo"] and not at["tolto"] and (z := pdf(f"{C}/attuale/{k}.pdf")):
        at["arts"] = z[1]
        at["dal pdf"] = bool(z[1])
    # testo vuoto e nota "Legge abrogata con ...": e' abrogata anche se il file non lo segna
    if (
        at
        and not at["tolto"]
        and not at["arts"]
        and not at["corpo"]
        and any(
            re.match(r"\W*(?:(?:legge|regolamento)(?:\s+(?:regionale|interno))?\s+)?abrogat[ao]\s+(?:con|da)", n, re.I)
            for n in at["note"]
        )
    ):
        at["tolto"] = at["da nota"] = True
    return u, bool(t), at, (o, pdf(f"{C}/{o}")) if o else None, V


def main(C, elenco, db):
    if not shutil.which("pdftotext"):
        sys.exit("Manca pdftotext (programma poppler): va installato prima.")
    E = json.load(open(elenco, encoding="utf8"))
    if os.environ.get("SOLO_PRESENTI") or "prova" in sys.argv[4:]:
        E = {
            u: x
            for u, x in E.items()
            if os.path.exists(f"{C}/akn/{re.sub(r'[^\w.-]+','_',u.split('regione.toscana:')[-1])}.xml")
        }
    a = Archivio(db, "toscana")
    k = a.k
    P = lambda u: re.search(r":([\w.]+):((\d{4})-\d\d-\d\d);(.+)$", u)
    with ProcessPoolExecutor(max(1, min(6, os.cpu_count() or 1))) as p:
        R = list(p.map(uno, [(C, u) for u in sorted(E)], chunksize=10))
    a.indice(
        [
            (
                u,
                P(u)[1] == "legge",
                int(P(u)[3]),
                int(P(u)[4]) if P(u)[4].isdigit() else P(u)[4],
                P(u)[2],
                r[2] and r[2]["pubbl"],
            )
            for r in R
            for u in [r[0]]
        ]
    )
    strani = []

    def fai(u, ce, at, ori, V):
        m = P(u)
        k["pagine mancanti"] += not ce
        k["data di pubblicazione illeggibile"] += bool(at and at["scritta"] and not at["pubbl"])
        at and at["scritta"] and not at["pubbl"] and strani.append((u, "data di pubblicazione", at["scritta"]))
        k["testo attuale mancante"] += at is None
        k["abrogati solo secondo la nota"] += bool(at and at.get("da nota"))
        k["testo attuale preso dal PDF"] += bool(at and at.get("dal pdf"))
        k["versioni elencate"] += len(V)
        k["originali elencati"] += bool(ori)
        k["  di cui dal Testo Storico della scheda"] += bool(ori and ori[0].startswith("storico/"))
        at = at or dict(pubbl=None, titolo=None, arts={}, note=[], tolto=False, corpo="")
        dn = at["pubbl"] or m[2]
        Q = []
        link = set()
        mio = (m[1] == "legge", int(m[3]), m[4])
        LG = {}

        def da(note, o="nota"):
            s = set()
            for n in note:
                for az, L, y, num, d in rinvii(n):
                    q = a.urn(L, y, num, d)
                    if q != u:
                        s.add(q)
                        LG[q] = az
                        link.add((q, u, az, o))
            return s

        prop = [x for x in V if (y := re.search(r"(\d+)/(\d{4})", x[0])) and (y[1], int(y[2])) == (m[4], mio[1])]
        prima = None
        viste = set()
        for e, f, p in V:
            if p is None:
                k["pdf mancanti o illeggibili"] += 1
                strani.append((u, f, "pdf vuoto o illeggibile"))
                continue
            g, A, n = p
            y = re.search(r"(\d+)/(\d{4})", e)
            L = da(n)
            if (
                e,
                f,
                p,
            ) in prop:  # la legge stessa: e' il testo iniziale solo se le note non parlano gia' di leggi successive
                if not A:
                    k["prima versione senza articoli nel PDF"] += 1
                else:
                    prima = dict(
                        data=(
                            dn
                            if not L
                            else max(
                                (a.pubblicata(q) or "" for q in L if (a.pubblicata(q) or "9") <= (g or "9")), default=""
                            )
                            or None
                        ),
                        certa=int(not L),
                        arts=A,
                        leggi=L,
                        nota=e,
                        fonte=f,
                        tipo="originale" if not L else "prima versione disponibile",
                    )
                    viste |= L
                continue
            q = a.urn(True, int(y[2]), int(y[1])) if y else None
            k["versioni senza legge indicata"] += q is None
            dl = a.pubblicata(q) if q else None
            vic = bool(g and dl and dl <= g <= f"{int(dl[:4])+1}{dl[4:]}")
            k["date del PDF lontane dalla legge"] += bool(q and not vic)
            if not A:
                k["versioni senza articoli nel PDF"] += 1
                strani.append((u, e, f, "0 articoli"))
                viste |= {q} if q else set()
                continue
            riv = bool(
                q in viste or (prima and prima["data"] and dl and prima["tipo"] != "originale" and dl <= prima["data"])
            )
            k["revisioni del sito"] += riv
            Q.append(
                dict(
                    data=(g if riv else g if vic else dl or None),
                    certa=int(vic and not riv),
                    arts=A,
                    leggi=set() if riv else {q} if q else L,
                    nota=e,
                    fonte=f,
                    tipo="testo rivisto dal sito" if riv else None,
                )
            )
            viste |= {q} if q else set()
        p = ori[1] if ori else None
        if ori and p is None:
            k["originali mancanti o illeggibili"] += 1
            strani.append((u, ori[0], "pdf vuoto o illeggibile"))
        elif ori and not p[1]:
            k["originali senza articoli"] += 1
            strani.append((u, ori[0], "0 articoli"))
        S = (
            dict(data=dn, certa=1, arts=p[1], leggi=set(), nota="testo storico", fonte=ori[0], tipo="originale")
            if p and p[1]
            else None
        )
        if S and prima:
            A = prima["arts"]
            ug = all(norma(A.get(x)) == norma(S["arts"].get(x)) for x in A.keys() | S["arts"].keys())
            k["originali confrontati"] += 1
            k["  originale uguale alla prima versione"] += ug
            if prima["tipo"] != "originale":
                prima["tipo"] = None if prima["leggi"] else "testo rivisto dal sito"
                Q[:0] = [S, prima]
            else:
                Q.insert(0, S)
        elif S or prima:
            Q.insert(0, S or prima)
        if S and len(Q) > 1:  # trascrizioni diverse: "l.r. 34/1994" e "l.r. n. 34/1994" non sono una modifica
            lo = lambda x: norma(re.sub(r"\bn\s?\.\s*(?=\d)", "", x or ""))
            X = Q[1]["arts"]
            for z in X.keys() & S["arts"].keys():
                if norma(X[z]) != norma(S["arts"][z]) and lo(X[z]) == lo(S["arts"][z]):
                    S["arts"][z] = X[z]
                    k["articoli uguali salvo trascrizione"] += 1
        # l'ordine e' quello della tabella; se la data dice altro, vince la data
        b = Q[:1] if Q and Q[0]["tipo"] in ("originale", "prima versione disponibile") else []
        r = Q[len(b) :]
        if all(x["data"] for x in r):
            z = sorted(r, key=lambda x: x["data"])
            k["atti riordinati per data"] += z != r
            r = z
        Q = b + r
        note = da(at["note"])
        nuove = note - set().union(*[x["leggi"] for x in Q]) if Q else note
        ab = [
            n
            for n in at["note"]
            if re.search(r"\babrogat[ao]\s+(?:prima\s+|poi\s+)?(?:con|dal|da|ai sensi)", aggiusta(n)[:70], re.I)
        ]
        if at["tolto"]:
            s = [a.urn(L, y, n, d) for t in ab for az, L, y, n, d in rinvii(t)][:1] or [
                a.urn(*z)
                for t in at["note"][:1]
                if len(t) < 160 and re.match(r"\W*(?:con )?(?:l\.? ?r|\[?Abro)", t, re.I)
                for _, *z in leggi_in(aggiusta(t))
            ][:1]
            k["abrogazioni senza legge"] += not s
            if not Q:
                Q.append(
                    dict(data=dn, certa=1, arts={}, leggi=set(), nota=None, fonte=None, tipo="testo non disponibile")
                )
            Q.append(
                dict(
                    data=(
                        (a.pubblicata(s[0]) or (re.search(r":(\d{4}-\d\d-\d\d);", s[0]) or [None] * 2)[1])
                        if s
                        else None
                    ),
                    certa=0,
                    arts={},
                    leggi=set(s),
                    nota=ab[0] if ab else None,
                    fonte="testo attuale",
                    tipo="abrogazione",
                    ripeti=True,
                )
            )
        elif at["arts"]:
            A = at["arts"]
            ug = bool(Q) and all(
                norma(A.get(x)) == norma(Q[-1]["arts"].get(x)) for x in A.keys() | Q[-1]["arts"].keys()
            )
            if not Q:
                Q.append(
                    dict(
                        data=dn,
                        certa=int(not note),
                        arts=A,
                        leggi=note,
                        nota=None,
                        fonte="testo attuale",
                        tipo="prima versione disponibile" if note else "originale",
                    )
                )
            elif ug:
                k["attuale uguale all ultima versione"] += 1
            else:
                k["attuale diverso dall ultima versione"] += 1
                k["  con legge nuova nelle note"] += bool(nuove)
                d = max([a.pubblicata(q) or "" for q in nuove], default="") or None
                if d and Q[-1]["data"] and d < Q[-1]["data"]:
                    d = None
                Q.append(
                    dict(
                        data=d,
                        certa=0,
                        arts=A,
                        leggi=nuove,
                        nota=None if nuove else "testo attuale, differenze senza legge indicata",
                        fonte="testo attuale",
                        tipo=None if nuove else "testo attuale",
                    )
                )
        elif at["corpo"]:
            k["testo attuale senza articoli"] += 1
            strani.append((u, at["corpo"][:120]))
            Q or Q.append(
                dict(
                    data=dn,
                    certa=1,
                    arts={"testo": at["corpo"]},
                    leggi=set(),
                    nota=None,
                    fonte="testo attuale",
                    tipo="originale",
                )
            )
        if not Q:
            Q.append(dict(data=dn, certa=1, arts={}, leggi=set(), nota=None, fonte=None, tipo="testo non disponibile"))
        lim = None  # una data non certa che supera quella di una versione successiva non vale: e' la data del sito
        for x in reversed(Q):
            if x["data"] and lim and x["data"] > lim and not x["certa"]:
                x["data"] = None
                k["date del sito scartate"] += 1
            elif x["data"]:
                lim = min(lim or x["data"], x["data"])
        for x in Q[1:]:  # ne' vale una data non certa che viene prima del testo iniziale
            if x["data"] and Q[0]["data"] and x["data"] < Q[0]["data"] and not x["certa"]:
                x["data"] = None
                k["date prima del testo iniziale scartate"] += 1
        if not at["pubbl"]:  # senza Bollettino vale la data della legge, ma non e' certa
            for x in Q:
                if x["data"] == m[2]:
                    x["certa"] = 0
        a.atto(u, m[1], m[2], m[4], at["titolo"] or sp(E[u]["titolo"]) or None, at["pubbl"], at["tolto"], Q, link)

    err = []
    for x in R:
        try:
            fai(*x)
        except Exception as e:
            err.append(x[0])
            print("ERRORE", x[0], type(e).__name__, e, "riga", e.__traceback__.tb_next.tb_lineno)
    print("atti non riusciti", len(err))
    a.fine()
    print("casi da guardare", len(strani))
    [print("  ", x) for x in strani]


if __name__ == "__main__":
    main(*sys.argv[1:4])
