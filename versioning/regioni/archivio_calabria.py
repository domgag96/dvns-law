"""Archivio della Calabria: il sito pubblica un solo PDF per legge, aggiornato, con in testa l'elenco delle leggi che l'hanno cambiata e le note a pie' di pagina.
Uso: python3 -m versioning.regioni.archivio_calabria CARTELLA_DATI elenco.json archivio.db   (CARTELLA_DATI contiene leggi/ANNO_NUMERO.bin; non scarica nulla)
"""

import collections
import html
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor

from versioning.regioni.archivio import Archivio
from versioning.regioni.archivio_campania import MASSIMO, modifiche, unisci_righe
from versioning.regioni.archivio_testo_unico import articoli, distesa, sp
from versioning.regioni.note import MESI
from versioning.regioni.rinvii import Generica, leggi_in, subiti

MARCA = re.compile(r"\x01(\d+)\x02")
PAGINE = 300  # oltre ci sono solo gli allegati di bilancio
GMA = r"\d{1,2}°?\s+(?:" + "|".join(MESI) + r")\s+\d{4}"
ATTIVA = re.compile(
    r"^\W*(?:L|Gli|Il|I|La|Le)\W{1,2}(?:art|comm|letter|l\.\s?r|legge|punt|numer)[^“\"«]{0,160}?\b(soppri|sostitui|aggiung|inseri|modific|abrog|integr|introdu)\w*\b",
    re.I,
)
NOMI = {
    "soppri": "soppress",
    "sostitui": "sostituit",
    "aggiung": "aggiunt",
    "inseri": "inserit",
    "modific": "modificat",
    "abrog": "abrogat",
    "integr": "integrat",
    "introdu": "introdott",
}


def linee(f):
    """per pagina, le righe come [(dimensione, testo)]: servono i caratteri per distinguere testo, richiami e note"""
    x = subprocess.run(
        ["pdftohtml", "-xml", "-i", "-hidden", "-stdout", "-l", str(PAGINE), f], capture_output=True, timeout=170
    ).stdout.decode("utf8", "replace")
    F = {}
    P = []
    for pg in re.split(r"<page ", x)[1:]:
        for i, s in re.findall(r'<fontspec id="(\d+)" size="(-?\d+)"', pg):
            F[i] = int(s)
        T = [
            (int(t), int(l), F.get(fo, 0), html.unescape(re.sub(r"<[^>]+>", "", z)), int(h))
            for t, l, h, fo, z in re.findall(
                r'<text top="(-?\d+)" left="(-?\d+)" width="-?\d+" height="(-?\d+)" font="(\d+)">(.*?)</text>', pg, re.S
            )
        ]
        R = []  # righe: pezzi alla stessa altezza; il richiamo in apice e' piu' in alto di poco
        for t, l, s, z, h in T:
            if R and -9 < t - R[-1][0] < 9 and (l >= R[-1][1] or not z.strip()):
                R[-1][2].append((s, z))
                R[-1][1] = l
            else:
                R.append([t, l, [(s, z)]])
        P.append([(t, r) for t, _, r in sorted(R, key=lambda y: y[0]) if "".join(z for _, z in r).strip()])
    return P


BURC = re.compile(r"\s*(?:fonte\s*:\s*http|Burc\s+n)", re.I)


def allegati(P):
    """prima pagina degli allegati: sono ritagliati dal Bollettino e ne portano l'intestazione, il testo della legge no"""
    S = [any(BURC.match("".join(z for _, z in r)) for _, r in p) for p in P]
    return next((i for i, x in enumerate(S) if x and i), len(P)) if S and not S[0] else len(P)


def fine_legge(R):
    """riga dopo l'articolo sull'entrata in vigore, se poi non ci sono altri articoli della legge"""
    for i, x in enumerate(R):
        if (
            re.match(r"\W*(?:Disposizion\w+ finali?\W+(?:e|ed)\W+)?entrata in vigore\W*$", MARCA.sub("", x), re.I)
            and i
            and re.match(r"[\[\s]*art", R[i - 1], re.I)
        ):
            j = i + 1
            while (
                j < len(R)
                and j < i + 15
                and not (
                    re.search(r"(?:vigore|calabria|regione|bollettino|pubblicazione|20\d\d)", R[j], re.I)
                    and re.search(r"[.\]]\W*(?:\x01\d+\x02)?$", R[j])
                )
            ):
                j += 1
            if j < min(len(R), i + 15) and not any(
                re.match(r"[\[\s]*Art\.\s*\d+(?:-\w+)?\s*\]?$", MARCA.sub("", y)) for y in R[j + 1 : j + 25]
            ):
                return j + 1
    return len(R)


def separa(P):
    """(righe del testo, con i richiami scritti come \\x01n\\x02; note [(numero, testo)])"""
    c = collections.Counter()
    for p in P[:40]:
        for _, r in p:
            for s, z in r:
                c[s] += len(z.strip())
    base = c.most_common(1)[0][0] if c else 0
    corpo = []
    note = []
    for p in P:
        dentro = False
        for _, r in p:
            pieni = [(s, z) for s, z in r if z.strip()]
            mx = max(s for s, _ in pieni)
            tx = "".join(z for _, z in r)
            primo = pieni[0]
            apice = re.fullmatch(r"\s*\(?\d{1,3}\)?\s*", primo[1]) and (primo[0] <= 0.72 * base)
            if mx < base * 0.92 and apice and not dentro or mx < base * 0.92 and apice:
                dentro = True
                note.append(
                    [
                        int(re.search(r"\d+", primo[1])[0]),
                        sp(
                            "".join(z for _, z in r)[len("".join(z for _, z in r).split(primo[1])[0]) + len(primo[1]) :]
                        ),
                    ]
                )
                continue
            if dentro and mx < base * 0.92:
                note[-1][1] = sp(note[-1][1] + " " + tx)
                continue
            dentro = False
            if re.match(r"\s*(?:fonte\s*:|Burc n)|\s*-?\s*\d{1,4}\s*-?\s*$", tx) and mx <= base:
                continue
            corpo.append(
                sp(
                    "".join(
                        "\x01" + z.strip() + "\x02" if s <= 0.75 * mx and re.fullmatch(r"\s*\d{1,3}\s*", z) else z
                        for s, z in r
                    )
                )
            )
    return [x for x in corpo if x], [(n, t) for n, t in note if t]


def testata(h):
    """(data, numero, titolo, pubblicata, avvertenze) dall'inizio del documento. L'anno a volte manca: '2 dicembre, n. 39'"""
    m = re.match(
        r"\W*legge\s+(?:regionale|statutaria)(?:\s+statutaria)?\s+(\d{1,2})\W{0,2}\s*([a-z]+)\s*(\d{4})?\s*,?\s*n\W{0,2}\s*(\d+)\W*",
        h,
        re.I,
    )
    mm = MESI.get(m[2].lower()) if m else None
    b = re.search(
        r"\(\s*(?:BUR|B\.\s?U\.|Bollettino)[^()]*?\bdel(?:l\W)?\s*(\d{1,2})\W{0,2}\s*([a-z]+)\s*(\d{4})[^()]*\)",
        h,
        re.I,
    )
    bb = MESI.get(b[2].lower()) if b else None
    pb = f"{b[3]}-{bb:02d}-{int(b[1]):02d}" if bb else None
    a = m and m[3] or (pb or "")[:4]
    ti = sp(h[m.end() : b.start() if b else None]) if m else None
    return dict(
        data=f"{a}-{mm:02d}-{int(m[1]):02d}" if mm and a else None,
        num=int(m[4]) if m else None,
        titolo=ti.strip(" .") if ti and len(ti) < 1500 else None,
        pubbl=pb,
        avv=h[b.end() :] if b else "",
    )


def coordinate(x):
    """leggi elencate in 'Testo coordinato con le modifiche di cui alle leggi regionali: 7 luglio 2021, n. 18; 28 dicembre 2021, n. 44'"""
    out = []
    for m in re.finditer(r"\(\s*testo\s+coordinato\b(.*?)(?=\)\s*(?:\(|$)|\)\s*[A-Z\[]|$)", x, re.I | re.S):
        y = re.sub(r"(?:l\.\s?r\.|legg[ei]\s+(?:regional[ei]|statutari[ae]))\W*", " ", m[1], flags=re.I)
        out += [
            (True, int(a), int(n), f"{a}-{MESI[mm.lower()]:02d}-{int(g):02d}")
            for g, mm, a, n in re.findall(
                r"(\d{1,2})\W{0,2}\s*(" + "|".join(MESI) + r")\s+(\d{4})\s*,?\s*n\W{0,2}\s*(\d+)", y, re.I
            )
        ]
    return out


def letta(q):
    """[(azione, (e' legge, anno), numero, data)] da una nota: 'Articolo abrogato dall'art. 1 della l.r. ...' oppure 'L'art. 1 della l.r. ... sopprime le parole'"""
    c = distesa(q)
    m = ATTIVA.match(
        re.sub(
            r'(\bn\.\s*\d+.*?)(?:“[^”]*”|"[^"]*"|«[^»]*»)', lambda z: z[1] + " " * (len(z[0]) - len(z[1])), c, count=1
        )
    )
    if m:
        L = [x for x in leggi_in(c[: m.start(1)])]
        if L:
            return [(NOMI[m[1].lower()], x[1:3], x[3], x[4]) for x in L[:1]]
    return subiti(c) or [
        ("modificat", x[1:3], x[3], x[4])
        for x in (
            leggi_in(c)[:1]
            if re.search(
                r"\bha\s+(?:cos[iì]\s+)?(?:soppress|sostituit|aggiunt|inserit|modificat|abrogat|introdott|integrat|dispost)",
                c,
                re.I,
            )
            else []
        )
    ]


def in_fila(A):
    K = [int(a) for a in A if a.isdigit()]
    return K == list(range(1, len(K) + 1)) and not any("#" in a for a in A)


def riportati(R):
    """mette un segno davanti ai titoli di articolo che stanno dentro virgolette aperte"""
    o = []
    ap = 0
    for x in R:
        o.append("\x03" + x if ap > 0 and re.match(r"[\[\s]*art", x, re.I) else x)
        ap = max(0, ap + x.count("“") - x.count("”"))
    return o


def documento(f):
    if open(f, "rb").read(4) != b"%PDF":
        return None
    P = linee(f)
    z = allegati(P)
    corpo, note = separa(P[:z])
    z2 = fine_legge(corpo)
    coda = corpo[z2:] + separa(P[z:])[0]
    corpo = corpo[:z2]
    if len(coda) < 3:
        corpo += coda
        coda = []
    ult = max([int(x) for y in corpo for x in MARCA.findall(y)], default=0)
    note = [x for x in note if x[0] <= ult + 1]  # nelle tabelle i numeri piccoli non sono note
    righe = [MARCA.sub("", x) if re.match(r"[\[\s]*art", x, re.I) else x for x in corpo]
    testa, A = articoli(righe)
    if not in_fila(A):  # articoli di un'altra legge riportati tra virgolette, scambiati per articoli di questa
        testa2, A2 = articoli(riportati(righe))
        if in_fila(A2):
            testa = [x.replace("\x03", "") for x in testa2]
            A = {a: [x.replace("\x03", "") for x in L] for a, L in A2.items()}
            corpo = riportati(corpo)
    h = " ".join(testa)
    dove = {}
    cur = "titolo"
    # a quale articolo sta ogni richiamo: si riconoscono i titoli nello stesso ordine
    K = list(A)
    i = -1
    for x in corpo:
        y = MARCA.sub("", x)
        if (
            i + 1 < len(K)
            and re.match(r"[\[\s]*art", y, re.I)
            and re.search(r"\d+|unico", y)
            and re.search(r"\d+|unico", K[i + 1])
            and re.search(r"\d+|unico", y)[0]
            == re.findall(r"\d+|unico", K[i + 1])[-1 if K[i + 1].startswith("allegato") else 0]
        ):
            i += 1
            cur = K[i]
        for n in MARCA.findall(x):
            dove.setdefault(int(n), cur)
    if not A:
        j = next(
            (i for i, x in enumerate(testa) if re.match(r"\W*art(?:icolo|\.)?\s*unico\b", MARCA.sub("", x), re.I)), None
        )
        u = next((i + 1 for i, x in enumerate(testa) if re.search(r"\bB\.?U\.?R", x)), 0)
        z = j if j is not None else u
        A = {"unico" if j is not None else "testo": testa[z + 1 if j is not None else u :]}
        testa = testa[:z]
        h = " ".join(testa)
    A = {a: MARCA.sub("", unisci_righe(L)).strip() for a, L in A.items()}
    if coda:
        A["allegato"] = MARCA.sub("", unisci_righe(coda)).strip()
    return dict(
        testata(MARCA.sub("", h)),
        arts={a: x for a, x in A.items() if x},
        note=[(dove.get(n), t) for n, t in note],
        h=MARCA.sub("", h),
    )


def uno(x):
    k, f = x
    try:
        return k, documento(f)
    except Exception as e:
        return k, f"{type(e).__name__}: {e}"


def main(cart, elenco, db):
    E = {}
    for u, t in json.load(open(elenco, encoding="utf8")).items():
        m = re.search(r"numero=(\d+)&anno=(\d+)", u)
        d = re.search(r" n\. ?\S+ del (\d{1,2}) (\w+) (\d{4})", t)
        E.setdefault((int(m[2]), int(m[1])), []).append(
            (
                f"{d[3]}-{MESI[d[2].lower()]:02d}-{int(d[1]):02d}",
                "STATUTARIA" in t.upper(),
                "ABROGATO" in t.upper(),
                (re.search(r"pubblicazione: (\d\d)/(\d\d)/(\d{4})", t) or [None] * 4),
            )
        )
    F = {k: f"{cart}/leggi/{k[0]}_{k[1]:03d}.bin" for k in sorted(E)}
    C = {k: f for k, f in F.items() if os.path.exists(f)}
    R = Archivio(db, "calabria")
    K = R.k
    K["non ancora scaricate"] = len(F) - len(C)
    D = []
    X = {}
    with ProcessPoolExecutor(min(6, os.cpu_count() or 1)) as p:
        doc = dict(p.map(uno, C.items(), chunksize=2))
    for k, p in doc.items():
        if not isinstance(p, dict):
            K["file non letti"] += 1
            D.append((k, p))
            p = dict(data=None, num=None, titolo=None, pubbl=None, avv="", arts={}, note=[], h="")
        V = E[k]
        date = [v[0] for v in V]
        d = p["data"]
        if d and p["num"] != k[1]:
            D.append((k, "numero nel testo", p["num"]))
            K["numero diverso nel testo"] += 1
            d = None
        if d and d not in date:
            K["data corretta con quella nel testo"] += 1
            D.append((k, "date", d, date))
        if d and d[:4] != str(k[0]):
            D.append((k, "anno nel testo", d))
            d = None
        pb = V[0][3]
        p["pubbl"] = p["pubbl"] or (f"{pb[3]}-{pb[2]}-{pb[1]}" if pb[3] else None)
        p["data"] = d or date[0]
        if p["pubbl"] and p["pubbl"] < p["data"]:
            D.append((k, "pubblicata prima della legge", p["data"], p["pubbl"]))
            K["pubblicazione prima della legge"] += 1
            p["pubbl"] = None
        p["tipo"] = "legge.statutaria" if V[0][1] else "legge"
        p["urn"] = f"urn:nir:regione.calabria:{p['tipo']}:{p['data']};{k[1]}"
        m = re.search(
            r"legge\s+(?:regionale\s+)?(?:è\s+stata\s+)?(?:interamente\s+)?abrogata",
            p["avv"][:600] + " " + (p["note"][0][1] if p["note"] and p["note"][0][0] is None else ""),
            re.I,
        )
        p["abr"] = V[0][2] or bool(m)
        K["abrogata nel testo, non nell elenco"] += bool(m) and not V[0][2]
        X[k] = p
    R.indice([(p["urn"], True, k[0], k[1], p["data"], p["pubbl"]) for k, p in X.items()])
    R.c.execute("create table note(urn,articolo,azione,da,decorrenza,testo_precedente,nota)")
    L = collections.defaultdict(set)
    detto = collections.defaultdict(set)
    fin = {}
    for k, p in X.items():  # quello che ogni legge dichiara di fare alle altre
        for az, (l, a), n, d, tutta in modifiche(p["titolo"], {x: y for x, y in p["arts"].items() if len(y) < MASSIMO}):
            if isinstance(l, Generica) and not R.I.get((l, a, n)):
                K["leggi dello Stato citate, non modificate"] += 1
                continue
            v = R.urn(l, a, n, d)
            if v != p["urn"] and not v.startswith("urn:nir:stato"):
                L[k].add((p["urn"], v, az, "testo della legge che modifica"))
                detto[v].add(p["urn"])
                tutta and fin.setdefault(v, p["urn"])
    for k, p in X.items():
        u = p["urn"]
        leg = {R.urn(*z) for z in coordinate(p["avv"][:3000])} - {u}
        K["testo coordinato"] += bool(leg)
        for art, q in p["note"]:
            Z = letta(q)
            K["note"] += 1
            K["note senza legge"] += not Z
            for az, (l, a), n, d in Z or [(None, (None, None), None, None)]:
                s = R.urn(l, a, n, d) if n else None
                if s and s != u:
                    leg.add(s)
                    L[k].add((s, u, az, "nota"))
                R.c.execute("insert into note values(?,?,?,?,?,?,?)", (u, art, az, s, None, None, q))
        m = re.search(r"abrogata\b(.{0,200})", p["avv"][:900], re.I)
        z = leggi_in(distesa(m[1])) if m else []
        chi = R.urn(*z[0][1:]) if z else fin.get(u) if p["abr"] else None
        if p["abr"] and chi:
            L[k].add((chi, u, "abrogat", "nota" if z else "testo della legge che modifica"))
        K["abrogate senza legge"] += p["abr"] and not chi
        manca = [s for s in detto[u] if s not in leg and s != chi and (R.pubblicata(s) or "") > ""]
        K["modificate da leggi non riportate nel testo"] += bool(manca)
        for a in [a for a, y in p["arts"].items() if len(y) > MASSIMO]:
            K["allegati di bilancio non salvati" if a == "allegato" else "ARTICOLI TROPPO LUNGHI"] += 1
            D.append(("troppo lungo", u, a, len(p["arts"].pop(a))))
        K["articoli"] += len(p["arts"])
        K["testo non diviso in articoli"] += list(p["arts"]) == ["testo"]
        K["senza titolo"] += not p["titolo"]
        K["senza data di pubblicazione"] += not p["pubbl"]
        leg -= {chi}
        nota = "modificata anche da: " + "; ".join(sorted(manca)) if manca else None
        R.atto(
            u,
            p["tipo"],
            p["data"],
            str(k[1]),
            p["titolo"],
            p["pubbl"],
            p["abr"],
            [
                dict(
                    data=None if leg else p["pubbl"] or p["data"],
                    certa=not leg and bool(p["pubbl"]),
                    arts=p["arts"],
                    leggi=leg,
                    nota=nota,
                    fonte="pdf",
                    tipo="testo aggiornato, versioni passate assenti" if leg else "testo unico disponibile",
                )
            ],
            L[k],
        )
    print("da guardare", len(D))
    [print("  ", x) for x in D[:60]]
    R.fine()


if __name__ == "__main__":
    main(*sys.argv[1:4])
