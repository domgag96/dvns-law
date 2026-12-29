"""Archivio della Campania: testo originale di ogni legge e regolamento, con le modifiche che ogni legge dichiara di fare alle altre.
Il sito non pubblica testi aggiornati: le versioni successive mancano, i collegamenti si leggono negli articoli della legge che modifica.
Uso: python campania.py CARTELLA_DATI archivio.db   (CARTELLA_DATI contiene pdf/ dell'archivio 1971-2009 e sito/ dal 2010)
"""

import collections
import glob
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

from versioning.regioni.archivio import Archivio
from versioning.regioni.archivio_testo_unico import articoli, distesa, sp
from versioning.regioni.note import MESI
from versioning.regioni.rinvii import Generica, leggi_in

TIPO = "testo originale, versioni successive assenti"
VERBO = r"(?:abrogat|soppress|sostituit|modificat|integrat|inserit|aggiunt)"
AZIONE = re.compile(
    r"(?:\b(?:sono|è|vengono|viene|resta|restano)|\be['’`])\s+(?:\w+\s+){0,3}?(" + VERBO + r")[oaie]\b", re.I
)
VIRG = re.compile(r'“[^”]*(?:”|$)|«[^»]*(?:»|$)|<<.*?(?:>>|$)|"[^"]*(?:"|$)', re.S)
INCISO = re.compile(
    r"(?:\bai sensi\b|\bdi cui\b|previst\w+\s+(?:dal|nel)|disciplinat\w+\s+dal|"
    + VERBO
    + r"[oaie]\s+(?:(?:ed?|o)\s+\w+\s+)?(?:da(?:l|ll\W|lla|llo|i|gli|lle)?|con)(?<!\w\W\w)|in attuazione|modifiche\s+(?:ed?\s+integrazioni\s+)?(?:di cui|introdotte)|in conformit|secondo|introdott\w+\s+da)[^,;]{0,90}$",
    re.I,
)


def pulisci(t):
    for a, b in (
        ("â€œ", "“"),
        ("â€\u009d", "”"),
        ("â€•", "”"),
        ("â€™", "’"),
        ("â€“", "-"),
        ("Ã¨", "è"),
        ("Ã ", "à"),
        ("\u00ad", ""),
    ):
        t = t.replace(a, b)
    t = re.sub(r"Â?[°º]\+?", "°", t)
    t = re.sub(r"\b1o(?=\s+(?:" + "|".join(MESI) + r")\b)", "1", t)
    t = re.sub(r"\b([nN])\s?\.?\s?[º°]\s?(?=\d)", r"\1. ", t)
    t = re.sub(r"\b([nN])\.(?=\d)", r"\1. ", t)
    return t


def leggi_pdf(f):
    return subprocess.run(
        ["pdftotext", "-enc", "UTF-8", "-layout", f, "-"],
        capture_output=True,
        encoding="utf8",
        errors="replace",
        timeout=90,
    ).stdout


def righe(t):
    """righe del documento senza intestazioni di pagina e numeri di pagina"""
    P = pulisci(t).split("\f")
    r = []
    c = collections.Counter(sp(x) for p in P for x in p.split("\n")[:4] if sp(x))
    testate = {x for x, n in c.items() if n >= max(3, len(P) * 0.5) and not re.match(r"art", x, re.I)}
    for p in P:
        for x in p.split("\n"):
            x = sp(x)
            if (
                not x
                or x in testate
                or re.fullmatch(r"[-– ]*\d{1,3}[-– ]*", x)
                or re.match(r"fonte:\s*http", x)
                or re.match(r"BOLLETTINO UFFICIALE DELLA REGIONE CAMPANIA\s*-\s*N", x)
            ):
                continue
            r.append(
                re.sub(
                    r"^(Art(?:icolo|\.))\s*:?\s*(?=\d)",
                    r"\1 ",
                    re.sub(r"^ARTICOLO\b", "Articolo", re.sub(r"^ART\.", "Art.", x)),
                )
            )
    return r


FINE = re.compile(r"^(?:Avvertenza\s*:\s*il testo|Lavori preparatori|Note?\s+all['’]?\s*(?:art|legge|titolo))", re.I)
ALL = re.compile(r"^Allegato\s*:\s*(\d+)\s*$", re.I)


def unisci_righe(L):
    """una riga per comma o lettera: le andate a capo del PDF si tolgono"""
    o = []
    for x in L:
        if o and not re.match(r"^(?:\d{1,3}\s?(?:bis|ter|quater)?\s?[.)]|[a-z]{1,2}\s?\)|[-•])\s?", x):
            if re.search(r"[a-zà]-$", o[-1][-1][-3:]) and re.match(r"[a-z]", x):
                o[-1][-1] = o[-1][-1][:-1] + x
            else:
                o[-1] += [" ", x]
        else:
            o.append([x])
    return "\n".join("".join(y) for y in o)


def dopo_formula(R):
    """posizione in cui finisce la legge: dopo 'farla osservare come legge della Regione Campania' e la firma"""
    for i in range(len(R)):
        if re.search(r"osservare\s+come\s+legge", " ".join(R[i : i + 2]), re.I):
            j = i + 1
            while (
                j < len(R)
                and j < i + 7
                and len(R[j]) < 60
                and not re.match(r"alleg|tab|articolo|art\.|elenco|prospetto|statuto", R[j], re.I)
            ):
                j += 1
            return j
    return len(R)


def documento(t):
    """(intestazione, {articolo: testo}, note della redazione)"""
    R = righe(t)
    k = next((i for i, x in enumerate(R) if i > 8 and FINE.match(x)), len(R))
    note = R[k:]
    R = R[:k]
    f = dopo_formula(R)
    fuori = R[f:] if sum(map(len, R[f:])) > 200 and not any(ALL.match(x) for x in R) else []
    R = R[:f] if fuori else R
    q = [i for i, x in enumerate(R) if ALL.match(x)]
    coda = [(ALL.match(R[i])[1], R[i + 1 : j]) for i, j in zip(q, q[1:] + [len(R)])]
    testa, A = articoli(R[: q[0]] if q else R)
    A = {a: unisci_righe(L) for a, L in A.items()}
    if fuori:
        coda.append((str(len(coda) + 1), fuori))
    if not A:
        i = next((i for i, x in enumerate(testa) if re.match(r"Art(?:icolo|\.)?\s*:?\s*unico", x, re.I)), None)
        u = next(
            (i + 1 for i, x in enumerate(testa) if re.search(r"la\s+seguente\s+legge|seguente\s+regolamento", x, re.I)),
            0,
        )
        A = {"unico" if i is not None else "testo": unisci_righe(testa[i + 1 if i is not None else u :])}
        testa = testa[: i if i is not None else u]
    for n, L in coda:
        a = f"allegato {n}"
        x = unisci_righe(L)
        A[a] = A[a] + "\n" + x if a in A else x
    return testa, {a: x for a, x in A.items() if x.strip()}, "\n".join(note)


GMA = r"\d{1,2}°?\s+(?:" + "|".join(MESI) + r")\s+\d{4}"


def elenchi(x):
    """'leggi regionali n. 7 del 5 agosto 1972 e n. 10 dell'11 marzo 1974' diventa 'legge regionale 5 agosto 1972, n. 7 e legge regionale 11 marzo 1974, n. 10'"""
    x = re.sub(r"\bn\s?\.?\s*(\d{1,3})\s+del(?:l\s?['’])?\s*(" + GMA + ")", r"\2, n. \1", x, flags=re.I)
    while True:
        y = re.sub(
            r"(\blegg[ei]\s+regional[ei]\s+"
            + GMA
            + r"\s*,?\s*n\.\s*\d+)((?:\s*[,;]\s*(?:e\s+)?|\s+e\s+(?:del(?:la|l[\'’])?\s+)?))(?="
            + GMA
            + r"\s*,?\s*n)",
            r"\1\2legge regionale ",
            x,
            flags=re.I,
        )
        if y == x:
            return x
        x = y


LIMITE = re.compile(
    r"^.{0,50}?\bn\.\s*\d+\s*(?:\W{1,4}|\W+(?:recante|concernente)[^;]{0,150}\W)(?:limitatamente|articol|art\.|comm[ai]\b|(?:nel|al)l['’]\s?(?:art|allegato))",
    re.I,
)


def cita(x):
    return leggi_in(distesa(elenchi(x)))


PARTE = re.compile(
    r"\b(?:articol|art\.|comm[ai]|letter|alline|capo|titolo|punt[oi]|parol|tabell|allegat|norm|disposizion|termin)",
    re.I,
)


def intera(c, da, p):
    """vero se in c la legge nominata in posizione p e' l'oggetto diretto dell'abrogazione, non un suo articolo"""
    z = re.split(r"\blegg[ei]\b.*?\d{4}|[;:]", c[da:p])[-1]
    return (
        not PARTE.search(z)
        and not re.search(r"\b(?:dell[ae]|nell[ae]|dall[ae]|all[ae]|sull[ae]|con|di|da|per)\s*$", z, re.I)
        and not LIMITE.match(c[p:])
        and not re.match(
            r".{0,60}?\bn\.\s*\d+[^;]{0,60}\b(?:salvo|tranne|eccetto|(?:ad|fatta)\s+eccezione)\b", c[p:], re.I
        )
    )


def senza_titoli(c):
    """toglie il titolo tra parentesi dopo il numero: 'legge regionale 23 ottobre 2007, n. 11 (... Attuazione della legge 8 novembre 2000, n. 328)'"""
    return re.sub(r"(\bn\.\s*\d+)\s*\((?!\d{1,2}\))[^()]*(?:\([^()]*\)[^()]*)*\)", r"\1", c)


ELENCO = re.compile(r"^.{0,60}?\bn\.\s*\d+[\s;,]*(?:ed?\s+)?$")
PEZZO = re.compile(
    r":|\bcos[iì]'?\s|\bartt?\.|\barticol[oi]\b|\bcomm[ai]\b|\blettere?\b|\bparol[ae]\b|\bperiodo\b|\b(?:sostituit|aggiunt|inserit|soppress|apportat)",
    re.I,
)
ESCLUSO = re.compile(
    r"[^.;]{0,160}?\b(?:con (?:l'|la )?esclusione|ad eccezione|ad esclusione|eccetto|tranne|fatt[aeio] salv|fatta eccezione|salvo|limitatamente|nella parte)\b",
    re.I,
)


def abrogata(c, da, v):
    """'la legge X e' abrogata': tra la legge e il verbo non ci sono pezzi di legge ('la legge X e' cosi' modificata: a) l'articolo 5 e' abrogato')"""
    return (
        intera(c, 0, da)
        and not PEZZO.search(
            re.sub(
                r"(?:oggetto|concernente|recante)\s*:|\be\s+(?:tutte\s+le|ogni)\s+altr[ae]\s+disposizion.*",
                "",
                c[da : v.start()],
            )
        )
        and not ESCLUSO.match(c[v.end() :])
    )


def modifiche(titolo, A):
    """[(azione, (e' legge, anno), numero, data, intera)]: solo quello che la legge dichiara di fare, fuori dai testi riportati tra virgolette"""
    out = []
    for a, t in A.items():
        if a.startswith("allegato"):
            continue
        for c in re.split(
            r"\n(?=\d{1,3}\s?(?:bis|ter)?\s?[.)])|(?<=[a-z)])\.\s+(?=[A-Z])", senza_titoli(VIRG.sub(" § ", t))
        ):
            c = distesa(elenchi(sp(c)))
            V = list(AZIONE.finditer(c))
            if not V:
                continue
            L = []
            fuori = None  # 'modificata dalle leggi A, B e C': se A non conta, non contano nemmeno B e C
            for x in leggi_in(c):
                if INCISO.search(c[: x[0]]) or fuori is not None and ELENCO.match(c[fuori : x[0]]):
                    fuori = x[0]
                else:
                    fuori = None
                    L.append(x)
            for v in V:
                az = v[1].lower()
                dopo = [x for x in L if x[0] >= v.end()]
                prima = [x for x in L if x[0] < v.start()]
                if az in ("abrogat", "soppress") and dopo and not prima:
                    prec = None
                    for x in dopo:
                        if prec is None or not ELENCO.match(c[prec[0] : x[0]]):
                            tutta = intera(c, v.end(), x[0])  # in un elenco vale quello che si e' detto per la prima
                        elif LIMITE.match(c[x[0] :]):
                            tutta = False
                        out.append((az, x[1:3], x[3], x[4], az == "abrogat" and tutta))
                        prec = x
                elif prima:
                    tutte = (
                        [x for x in prima if abrogata(c, x[0], v)]
                        if az == "abrogat"
                        and re.match(r"sono|vengono|restano", v[0], re.I)
                        and intera(c, 0, prima[-1][0])
                        else []
                    )
                    for x in tutte or prima[-1:]:
                        out.append((az, x[1:3], x[3], x[4], az == "abrogat" and abrogata(c, x[0], v)))
                elif dopo and az not in ("inserit", "aggiunt"):
                    out.append((az, dopo[0][1:3], dopo[0][3], dopo[0][4], False))
    h = re.split(
        r'["“«<]|\b(?:recante|concernente|avente ad oggetto)\b', senza_titoli(sp(titolo or "")).strip(' "“«<')
    )[0]
    m = re.search(r"\b(modific|integrazion|abrogazion|sostituzion|abrog|variazion[ei] all)", h, re.I)
    if m:
        out += [
            (
                "abrogat" if m[1].lower().startswith("abrog") else "modificat",
                x[1:3],
                x[3],
                x[4],
                m[1].lower() == "abrogazione" and not re.search(r"articol|art\.|comm", h2[: x[0]], re.I),
            )
            for h2 in [distesa(elenchi(h[m.end() :]))]
            for x in leggi_in(h2)
        ]
    return out


def data_legge(h, n):
    m = re.search(
        r"(?:LEGGE|REGOLAMENTO)[\w ]*?N\.?\s*\d+\s*DEL(?:L\W)?\s*(\d{1,2})[°º]?\s*(?:/(\d{1,2})/|(\w+)\s+)(\d{4})",
        h,
        re.I,
    ) or re.search(r"(?:legge|regolamento)\s+regionale\s+(\d{1,2})[°º]?\s*(?:/(\d{1,2})/|(\w+)\s+)(\d{4})", h, re.I)
    mm = int(m[2]) if m and m[2] else MESI.get((m[3] or "").lower()) if m else None
    return f"{m[4]}-{mm:02d}-{int(m[1]):02d}" if mm and 0 < mm < 13 else None


def testata(h):
    """(data, numero) scritti in testa al documento, nelle forme '28 ottobre 2019, n. 17' e 'N. 3 DEL 11 FEBBRAIO 2011'.
    Conta solo quello che segue subito la prima 'legge regionale' o 'regolamento': dopo ci sono le leggi citate nel titolo.
    """
    m = re.search(r"\b(?:legge\s+region(?:al)?e|regolamento(?:\s+regionale)?)\b", h[:400], re.I)
    r = h[m.end() :] if m else ""
    a = re.match(r"\W*(\d{1,2})\W?\s+([a-z]+)\s+(\d{4})\s*,?\s*n\W{0,2}\s*(\d+)", r, re.I)
    b = re.match(r"\W*n\W{0,2}\s*(\d+)\s*,?\s+del(?:l\W)?\s*(\d{1,2})\W?\s+([a-z]+)\s+(\d{4})", r, re.I)
    g, mm, y, n = (a[1], a[2], a[3], a[4]) if a else (b[2], b[3], b[4], b[1]) if b else (0, "", 0, 0)
    mm = MESI.get(mm.lower())
    return (f"{y}-{mm:02d}-{int(g):02d}", int(n)) if mm else (None, None)


def pubblicata(h):
    m = re.search(r"BOLLETTINO.{0,80}?\bDEL(?:L\W)?\s*(\d{1,2})[°º]?\s*(?:/(\d{1,2})/|(\w+)\s+)(\d{4})", h, re.I | re.S)
    mm = (int(m[2]) if m[2] else MESI.get((m[3] or "").lower())) if m else None
    return f"{m[4]}-{mm:02d}-{int(m[1]):02d}" if mm and 0 < mm < 13 else None


def storico(cart):
    """1971-2009: un PDF per legge, gli allegati in file a parte"""
    G = collections.defaultdict(dict)
    for f in sorted(glob.glob(cart + "/pdf/*.pdf")):
        m = re.match(r"(\d{4})__LR_0*(\d+)(?:_(\d\d)|All)?(.*)\.pdf", os.path.basename(f), re.I)
        if "__LR_09All" in f:
            k, s = (int(m[1]), 2), "All_12"  # allegato 12 della legge 2 del 2009, scritto male
        else:
            k, s = (int(m[1]), int(m[2])), m[4]
        G[k][s] = f
    with ThreadPoolExecutor(4) as X:
        T = dict(zip([(k, s) for k in G for s in G[k]], X.map(leggi_pdf, [G[k][s] for k in G for s in G[k]])))
    for (a, n), F in sorted(G.items()):
        S = sorted(F)
        p = [s for s in S if s.startswith("_ptr")]
        testo = "\f".join(T[(a, n), s] for s in ([""] if "" in F else p))
        testa, A, note = documento(testo)
        h = " ".join(testa)
        for i, s in enumerate((s for s in S if s and s not in p), 1):
            A[f"allegato {i}"] = unisci_righe(righe(T[(a, n), s]))
        ti = re.search(
            r"LEGGE\s+REGIONALE\s+N\.?\s*\d+\s*DEL\s*(?:\d+/\d+/\d+|\d+\S?\s+\w+\s+\d{4})\s*(.+?)\s*(?:Fonte\s*:|IL\s+CONSIGLIO|BOLLETTINO|$)",
            h,
            re.I,
        )
        d = data_legge(h, n)
        yield dict(
            tipo="legge",
            anno=a,
            num=n,
            data=d,
            titolo=ti[1].strip(' <>“”"«».') if ti else None,
            pubbl=pubblicata(h),
            arts=A,
            note=note,
        )


def burc(x):
    """data del Bollettino nella prima riga: 'n. 92 del 28 Dicembre 2023'"""
    m = re.match(r"\W*n\.\s*\d+[\w ]*?\s+del\s+(\d{1,2})\W?\s+(\w+)\s+(\d{4})", x, re.I)
    mm = MESI.get(m[2].lower()) if m else None
    return f"{m[3]}-{mm:02d}-{int(m[1]):02d}" if mm else None


def leggi_sito(f):
    """(inizio del documento, documento diviso); a volte al posto della legge c'e' solo un rinvio al Bollettino"""
    t = ""
    if f:
        b = open(f, "rb").read(8)
        t = (
            leggi_pdf(f)
            if b[:4] == b"%PDF"
            else (
                subprocess.run(
                    ["pandoc", "-f", "docx", "-t", "plain", "--wrap=none", f],
                    capture_output=True,
                    encoding="utf8",
                    errors="replace",
                ).stdout
                if b[:2] == b"PK"
                else ""
            )
        )
    return pulisci(t[:600]), documento(t) if len(sp(t[:5000])) > 200 else ([], {}, "")


def sito(cart, gia=()):
    """dal sito: tutto dal 2010, prima solo quello che manca nell'archivio unico"""
    E = json.load(open(cart + "/sito/elenco.json", encoding="utf8"))
    F = {}
    for k, d, n, t in E:
        x = re.search(r"\d+", n)
        if int(d[-4:]) < 2010 and x and (int(d[-4:]), int(x[0])) in gia:
            continue
        f = f"{cart}/sito/documenti/{k}.bin"
        F[k] = (d, n, t, f if os.path.exists(f) else None)
    with ProcessPoolExecutor(4) as X:
        T = dict(zip(F, X.map(leggi_sito, [v[3] for v in F.values()], chunksize=4)))
    for k, (d, n, t, f) in sorted(F.items()):
        inizio, (testa, A, note) = T[k]
        h = " ".join(testa)
        g, m, a = d.split("/")
        reg = bool(re.match(r"\W*regolament[oi]\b", t, re.I)) or bool(
            re.match(r".{0,300}?\bREGOLAMENTO\s+(?:REGIONALE\s+)?(?:\d|N)", h)
            and not re.search(r"LEGGE REGIONALE", h[:300], re.I)
        )
        ti = (
            re.sub(
                r"^\W*(?:legge|regolamento)\s+(?:regionale\s+)?(?:\d{1,2}\W?\s+\w+\s+\d{4}\s*,?\s*)?n\.?\s*\d+\W*",
                "",
                t,
                flags=re.I,
            ).strip(' ()"“”.')
            or t
        )
        x = re.search(r"\d+", n) or re.search(r"n\.\s*(\d+)", t)
        yield dict(
            tipo="regolamento" if reg else "legge",
            anno=int(a),
            num=int(re.search(r"\d+", x[0])[0]) if x else 0,
            data=f"{a}-{m}-{g}",
            nel_testo=testata(h),
            titolo=ti,
            pubbl=burc(inizio) or pubblicata(h),
            arts=A,
            note=note,
            id=k,
            h=h,
        )


MASSIMO = 300_000  # oltre sono tabelle di bilancio, illeggibili una volta estratte dal PDF


def main(cart, db):
    L = list(storico(cart))
    L += (
        list(sito(cart, {(x["anno"], x["num"]) for x in L if x["arts"]}))
        if os.path.exists(cart + "/sito/elenco.json")
        else []
    )
    R = Archivio(db, "campania")
    K = R.k
    D = []
    vis = {}
    for x in L:
        if re.match(r"\W*(?:errata corrige|rettifica della giunta|avviso di rettifica)", x["titolo"] or "", re.I):
            K["errata corrige, non sono leggi"] += 1
            continue
        d, n = x.get("nel_testo") or (None, None)
        if d and (
            abs(int(d[:4]) - x["anno"]) > 1 or n != x["num"] and re.search(rf"n\W+{n}\b", x["titolo"] or "", re.I)
        ):
            D.append(("testata non credibile", x["id"], d, n))
            d = None
        if d and (d, n) != (x["data"], x["num"]):  # il sito a volte scrive la data del Bollettino o un numero di elenco
            K["data o numero corretti con quelli nel testo"] += 1
            D.append(("corretta", x["id"], x["data"], x["num"], d, n))
            x["data"], x["num"], x["anno"] = d, n, int(d[:4])
        if not x["data"]:
            K["data dalla sola annata"] += 1
            D.append((x["anno"], x["num"], "senza data"))
        elif int(x["data"][:4]) != x["anno"]:
            D.append((x["anno"], x["num"], x["data"]))
        x["urn"] = f"urn:nir:regione.campania:{x['tipo']}:{x['data'] or x['anno']};{x['num']}"
        if x["urn"] in vis:
            K["doppie nel sito"] += 1
            D.append(("doppia", x["urn"]))
            vis[x["urn"]] = max(vis[x["urn"]], x, key=lambda y: sum(map(len, y["arts"].values())))
            continue
        vis[x["urn"]] = x
    L = list(vis.values())
    R.indice([(x["urn"], x["tipo"] == "legge", x["anno"], x["num"], x["data"], x["pubbl"]) for x in L])
    M = []
    abr = {}
    fuori = set()  # leggi abrogate per intero che non stanno in questo giro
    for x in L:
        for az, (l, a), n, d, tutta in modifiche(x["titolo"], x["arts"]):
            if isinstance(l, Generica) and not R.I.get((l, a, n)):
                K["leggi dello Stato citate, non modificate"] += 1
                continue  # una Regione non modifica leggi dello Stato
            v = R.urn(l, a, n, d)
            if v.startswith("urn:nir:stato:"):
                continue
            if v != x["urn"]:
                M.append((x["urn"], v, az))
            if tutta and v != x["urn"]:
                if v in vis:
                    abr.setdefault(v, x["urn"])
                elif v in R.D:
                    fuori.add(v)
    G = collections.defaultdict(set)
    for da, a, az in M:
        G[da].add((da, a, az, "testo della legge che modifica"))
    for x in L:
        for a in [a for a, y in x["arts"].items() if len(y) > MASSIMO]:
            K["allegati di bilancio non salvati" if a.startswith("allegato") else "ARTICOLI TROPPO LUNGHI"] += 1
            D.append(("troppo lungo", x["urn"], a, len(x["arts"].pop(a))))
        K["articoli"] += len(x["arts"])
        K["testo non diviso in articoli"] += list(x["arts"]) == ["testo"]
        K["senza titolo"] += not x["titolo"]
        K["senza data di pubblicazione"] += not x["pubbl"]
        R.atto(
            x["urn"],
            x["tipo"],
            x["data"],
            str(x["num"]),
            x["titolo"],
            x["pubbl"],
            x["urn"] in abr,
            [
                dict(
                    data=x["pubbl"] or x["data"],
                    certa=bool(x["pubbl"]),
                    arts=x["arts"],
                    leggi=set(),
                    fonte="pdf",
                    tipo=TIPO,
                )
            ],
            G[x["urn"]],
        )
    R.c.execute("create table abrogati_altrove(urn)")
    R.c.executemany("insert into abrogati_altrove values(?)", sorted((v,) for v in fuori))
    print("da guardare", len(D), D[:25])
    R.fine()


if __name__ == "__main__":
    main(*sys.argv[1:3])
