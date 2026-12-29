"""Archivio di Lazio e Basilicata: il sito pubblica un solo testo per legge, aggiornato, con le leggi che lo hanno modificato.
Uso: python testo_unico.py lazio|basilicata CARTELLA_DATI elenco.json archivio.db"""

import collections
import html
import json
import os
import re
import sys

from versioning.regioni.archivio import Archivio
from versioning.regioni.note import MESI
from versioning.regioni.rinvii import fatti, leggi_in, subiti

sp = lambda x: re.sub(r"\s+", " ", x).strip()
NUM = r"(?:bis|ter|quater|quinquies|sexies|septies|octies|nonies|novies|decies|undecies|duodecies)"
ART = re.compile(
    r'^[\[\s(«"“]*art(?:icolo|\.)?\s*(\d+)\s*[°º]?\s*[-.]?\s*('
    + NUM
    + r'(?:\s*\.?\s*\d+)?)?\b(?=\s*(?:[-–.(\[«"“)\]]|$|[A-Z]))\s*[-–.]?\s*(.*)$',
    re.I,
)
RIF = re.compile(
    r"(?:BASILICATA|LAZIO|\w[\w ]*) - (LEGGE (?:REGIONALE|STATUTARIA)|REGOLAMENTO[\w ]*|STATUTO[\w ]*) n\. ?(\S+) del (\d{1,2}) (\w+) (\d{4})",
    re.I,
)
MM = list(MESI)
AN = lambda a: a if len(a) == 4 else ("19" if int(a) >= 70 else "20") + a
PREC = re.compile(
    r'(?:testo (?:originario|precedente|previgente)|precedente (?:testo|formulazione)|\bera cos[iì])[^"“«]{0,60}["“«](.+)["”»]\W*$',
    re.I | re.S,
)
INV = re.compile(
    r"(\bL\s?\.{1,2}\s?R\s?\.?|\blegge(?:\s+regionale)?)\s*(?:n\s?\.?\s*)?(\d{1,3})\s+del(?:l['’])?\s*(\d{1,2})[°º]?\s*(?:[./-]\s?(\d{1,2})\s?[./-]\s?(\d{4}|\d\d)\b|\s("
    + "|".join(MESI)
    + r")\s+(\d{4}))",
    re.I,
)


def distesa(x):
    """porta alla forma 'L.R. 14 aprile 2000, n. 49' le altre: 'L.R. n. 49 del 14.04.2000', 'L.R. 14/4/00 n. 49', 'L.R. DI ABROGAZIONE TOTALE ...'"""
    x = re.sub(r"\bL\s?\.\.\s?R\b", "L.R", x)
    x = re.sub(r"\b1\s?\^", "1", x)
    x = re.sub(r"\bn,(?=\s*\d)", "n.", x)
    x = re.sub(r"(?<=[a-z])\.(?=\d{4}\b)", " ", x)
    x = re.sub(r"^(Testo aggiornato con )(?=\d{1,2} [a-z]+ \d{4})", r"\1L.R. ", x, flags=re.I)
    x = re.sub(
        r"\b(\d{1,2})\s?[./-]\s?(\d{1,2})\s?[./-]\s?(\d{4}|\d\d)(?=\s*,?\s*n\b)",
        lambda m: f"{m[1]} {MM[int(m[2])-1]} {AN(m[3])}" if 0 < int(m[2]) < 13 else m[0],
        x,
    )
    x = INV.sub(
        lambda m: (
            f"{m[1]} {m[3]} {m[6] or MM[int(m[4])-1]} {m[7] or AN(m[5])}, n. {m[2]}"
            if m[6] or 0 < int(m[4]) < 13
            else m[0]
        ),
        x,
    )
    x = re.sub(
        r"(?<=[a-z] )(\d{4})\.\s*(?:n\.\s*)?(?=\d{1,3}\b)", r"\1, n. ", x.replace("giungo", "giugno")
    )  # "13 agosto 2015. 36"
    return re.sub(
        r"^.*?(?:L\.?\s*R\.?|LEGGE)\s*DI\s+ABROGAZIONE\s+TOTALE(?:\s*L\.?\s*R\.?)?",
        "Legge abrogata dalla L.R.",
        x,
        flags=re.I,
    )


def righe(t):
    """testo della pagina, una riga per capoverso"""
    t = re.sub(r"<(script|style|xml)\b.*?</\1>|<!--.*?-->|<o:p>.*?</o:p>", " ", t, flags=re.S | re.I)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"<br\b[^>]*>|</(?:p|div|tr|h\d|li|table)\s*>|<(?:p|div|tr|h\d|li|table)\b[^>]*>", "\n", t, flags=re.I)
    return [x for x in (sp(html.unescape(re.sub(r"<[^>]+>", "", y))) for y in t.split("\n")) if x]


def titolo_art(x):
    """numero dell'articolo se la riga e' un titolo di articolo, non un articolo citato tra virgolette"""
    m = ART.match(x) if len(x) < 250 else None
    return m if m and x.lstrip('[ («"“')[0] == "A" and x[0] not in '«"“(' else None


def dopo_indice(R):
    """posizione del vero articolo 1 quando la legge comincia con l'indice: titoli fitti, poi la numerazione riparte da 1"""
    T = [(n, int(m[1])) for n, m in ((n, titolo_art(x)) for n, x in enumerate(R)) if m]
    for j, (n, k) in enumerate(T):
        if k != 1 or j < 2:
            continue
        prima = [x for _, x in T[:j]]
        car = sum(map(len, R[T[0][0] : n]))
        if prima == sorted(prima) and car < 260 * j and len(T) - j >= j * 0.6:
            return n
        return 0
    return 0


def articoli(R):
    """divide in articoli; quello che viene prima del primo articolo e' l'intestazione"""
    A = collections.OrderedDict()
    cur = None
    ult = 0
    z = dopo_indice(R)
    testa = R[:z]
    visti = set()
    pre = ""
    na = 0
    legge = 0
    T = [(i, int(m[1])) for i, m in ((i, titolo_art(R[i])) for i in range(z, len(R))) if m]
    segue = {i: [k for _, k in T[j + 1 : j + 3]] for j, (i, _) in enumerate(T)}
    for i in range(z, len(R)):
        x = R[i]
        m = titolo_art(x)
        n = int(m[1]) if m else 0
        solo = m and not m[3]
        if (
            m and n == 1 and ult >= 2 and segue[i] == [2, 3]
        ):  # la numerazione riparte: e' un allegato (statuto, regolamento, convenzione)
            legge = legge or ult
            na += 1
            pre = f"allegato {na} art. "
            ult = 0
            visti = set()
        elif m and pre and n == legge + 1 and n != ult + 1:
            pre = ""
            ult = legge
            legge = 0  # era un testo riportato: la legge riprende
        # un articolo vero segue il precedente; un titolo fuori posto si accetta se quel numero manca ancora
        if m and (n in (ult, ult + 1) or ult < n <= ult + 4 or not ult or (solo and n < ult and n not in visti)):
            ult = n if n > ult or not solo else ult
            visti.add(n)
            k = b = pre + sp(m[1] + " " + (m[2] or "").lower())
            j = 2
            while k in A:
                k = f"{b}#{j}"
                j += 1
            A[k] = [m[3]] if m[3] else []
            cur = k
            continue
        (A[cur] if cur else testa).append(x)
    return testa, A


DOS = {"…": "à", "Š": "è", "‚": "é", "\x8d": "ì", "•": "ò", "—": "ù"}


def accenti(t):
    """alcune pagine vecchie hanno gli accenti della codifica DOS: 'attivit…' per 'attivita'. Si toccano solo se la pagina non ne ha di giusti"""
    t = re.sub(r"&(?:hellip|Scaron|sbquo|bull|mdash);", lambda m: html.unescape(m[0]), t)
    t = re.sub(
        r"(?<=[a-z][ie]t)…", DOS["…"], re.sub(r"(?<=\bnonch)[Š‚]", "é", t)
    )  # casi sicuri anche nelle pagine miste
    if re.search(r"[àèìòù]|&[aeiou]grave;", t):
        return t
    return re.sub(
        r"(?<=[A-Za-z])(?:(?<!s)…|[Š‚\x8d•—])(?![A-Za-z])|(?<=[A-Za-z])[Š\x8d•](?=[a-z])|(?<=[\s'])Š(?=\s)",
        lambda m: DOS[m[0]],
        t,
    )


def totale(x):
    """'Pubblicata sul BUR ... e abrogata dall'art. 19 ..., a sua volta abrogata ...': conta solo la prima abrogazione"""
    m = re.match(
        r"(?:Pubblicata s?n?[eu]l .{0,160}?\be )?(?:implicitamente |successivamente |gi[aà] )?abrogata (?=d|ai sensi)",
        x,
        re.I,
    )
    return "Legge abrogata " + re.split(r",? (?:a sua volta|anche quest)", x[m.end() :])[0] if m else x


def lazio(t):
    t = accenti(t)
    i = t.find("id='contenuto_legge'")
    j = t.find("</page>", i)
    if i < 0:
        return None
    d = re.search(r"<div id='dati_legge'>(.*?)</div>", t, re.S)
    d = d[1] if d else ""
    pb = re.search(r"Data BUR</strong>\s*:\s*(\d\d)/(\d\d)/(\d{4})", d)
    ti = re.search(r"id='titolo_contenuto'>(.*?)</h4>", t, re.S)
    R = righe(t[t.find(">", i) + 1 : j])
    R = [x for x in R if not x.startswith("Il testo non ha valore legale")]
    q = next(
        (
            n
            for n in range(len(R) - 1, -1, -1)
            if re.match(r"^\W*note?\s*:?\s*(?:$|\()", R[n], re.I)
            and len(R[n]) < 400
            or re.match(r"^\W*note\s*:", R[n], re.I)
        ),
        len(R),
    )
    corpo, nn = R[:q], " \n".join(R[q:])
    nn = re.sub(
        r"[ )]\(?(\d{1,2}[a-z]?)\)\s*(?=(?:Legge|Articolo|Comma|Lettera) )", r"\n(\1) ", nn.replace("L egge", "Legge")
    )
    nn = re.sub(r"(?m)^\s*(\d{1,2}[a-z]?\))", r"(\1", re.sub(r"^[^\w(]*note?\s*:?\s*", "", nn, flags=re.I))
    note = [
        (m[1].replace(" ", "").lower(), sp(m[2]))
        for m in re.finditer(
            r"\(\s*(\d+\s*[a-z]{0,3}(?:\s?\d+)?)\s*\)\s*(.*?)(?=\n\s*\(\s*\d+\s*[a-z]{0,3}(?:\s?\d+)?\s*\)|\Z)",
            nn,
            re.S,
        )
    ]
    if not note and sp(nn):
        note = [("", sp(nn))]
    testa, A = articoli(corpo)
    if not A and testa:
        # le prime righe sono data e titolo, gia' salvati a parte
        r = [x for x in testa if not re.match(r"L\.?R\.? \d", x)]
        r = r[1:] if r else r
        r = [x for x in r if not re.fullmatch(r"[\W\d]*", x)]
        if (
            r
            and re.match(
                r"\W*(?:Pubblicata sul B.{0,120}? e )?(?:gi[aà] )?abrogat", r[0] + " " + " ".join(r[1:3]), re.I
            )
            and sum(map(len, r)) < 600
        ):
            note.append(("", "Legge abrogata" + re.split(r"abrogata", " ".join(r), maxsplit=1, flags=re.I)[-1]))
            r = []
        if sum(map(len, r)) > 60:
            A = collections.OrderedDict(testo=r)
    dove = {}
    for a, L in A.items():
        for z in re.findall(r"\(\s*(\d+\s*[a-z]{0,3}(?:\s?\d+)?)\s*\)", "\n".join(L)):
            dove.setdefault(z.replace(" ", "").lower(), a)
    note = [(z, totale(distesa(x))) for z, x in note]
    N = [(dove.get(z), x) for z, x in note]
    mk = {z for z, _ in note}

    def netto(L):  # i rimandi (3a) non sono testo di legge: si tolgono solo se la nota esiste
        x = "\n".join(L)
        return "\n".join(
            s
            for s in (
                sp(y)
                for y in re.sub(
                    r"\s*\(\s*(\d+\s*[a-z]{0,3}(?:\s?\d+)?)\s*\)",
                    lambda m: "" if m[1].replace(" ", "").lower() in mk else m[0],
                    x,
                ).split("\n")
            )
            if s
        )

    abr = next(
        (
            x
            for _, x in note
            if re.match(r"\W*(?:la )?(?:presente )?(?:legge|regolamento)(?: regionale)?(?: \w+){0,2} abrogat", x, re.I)
            or re.search(r"la presente legge (?:è|e.) (?:stata )?abrogata", x, re.I)
        ),
        None,
    )
    return dict(
        pubbl=f"{pb[3]}-{pb[2]}-{pb[1]}" if pb else None,
        titolo=sp(re.sub(r"\(\s*\d+\s*[a-z]?\s*\)", "", html.unescape(re.sub("<[^>]+>", "", ti[1])))) if ti else None,
        arts={a: netto(L) for a, L in A.items()},
        note=N,
        abr=abr,
    )


NOTA = re.compile(r"\W*\d+\s*(?:[a-z]{3,}\s*)?[)\]]")


def stacca_note(L):
    """(righe dell'articolo, note numerate che lo seguono dopo la formula di chiusura della legge)"""
    fine = next((n for n, x in enumerate(L) if re.search(r"\bfatto\s+obbligo\s+a\s+chiunque", x, re.I)), len(L))
    j = next((n for n in range(fine + 1, len(L)) if NOTA.match(L[n]) or re.fullmatch(r"\W*NOTE\W*", L[n])), len(L))
    note = []
    for x in L[j:]:
        if x.startswith("Elenco Allegati"):
            break  # menu del sito
        if NOTA.match(x):
            note.append(x)
        elif note and re.search(r"\w", x):
            note[-1] += " " + x
    return L[:j], note


def basilicata(t):
    i = t.find('id="MainContent_LblLegge"')
    j = t.find("<footer", i)
    if i < 0:
        return None
    R = righe(t[t.find(">", i) + 1 : j if j > 0 else len(t)])
    testa, A = articoli(R)
    h = " ".join(testa)
    N = []
    m = re.search(r"TESTO\s+(?:AGGIOR\w+|COORDINATO)(.*)", h, re.I | re.S)
    if m:
        s = re.sub(r"L\s*\.\s*\.?\s*R\s*\.\s*\.?", "L.R. ", re.split(r"_{5,}|\bCapo\b|\bTITOLO\b", m[1])[0])
        N += [
            (None, "Testo aggiornato con " + sp(x))
            for x in re.split(r";|(?<=\d) e (?=con |L\.R)|,(?=\s*L\.R)", s)
            if re.search(r"\d", x)
        ]
        N = [
            (
                a,
                distesa(
                    sp(
                        re.sub(
                            r"^Testo aggiornato con (?:E COORDINATO )?(?:con\W+)*",
                            lambda m: "Testo aggiornato con ",
                            x,
                            flags=re.I,
                        )
                    )
                ),
            )
            for a, x in N
        ]
    pie = []
    for a in list(A):  # dopo la formula finale ("e' fatto obbligo a chiunque spetti...") ci sono solo le note numerate
        L, coda = stacca_note(A[a])
        A[a] = L
        pie += [(None, distesa(x)) for x in coda]
    for a in list(A):  # note a pie' di pagina, di solito "(1) Comma sostituito dall'art. ..."
        L = A[a]
        q = [
            n
            for n, x in enumerate(L)
            if re.match(
                r"^\W*\(?\[?\d+[\])]\W*.{0,80}\b(?:abrogat|sostituit|modificat|inserit|aggiunt|soppress|integrat)[oaie]\b.{0,60}\b(?:dall|con |L\.)",
                x,
                re.I,
            )
        ]
        pie += [(None, distesa(L[n])) for n in q]
        A[a] = [x for n, x in enumerate(L) if n not in q and not re.fullmatch(r"_{4,}", x)]
    if not A:  # senza articoli: il testo comincia dopo la riga di trattini; a volte e' solo in PDF
        u = max([n for n, x in enumerate(testa) if re.fullmatch(r"[_\s-]{5,}", x)][:1], default=-1)
        r = [x for x in testa[u + 1 :] if not re.fullmatch(r"[_\s-]{5,}", x)] if u >= 0 else testa
        q = [
            x
            for x in r
            if re.match(
                r"^\W*\(?\d+\W+.{0,90}\b(?:abrogat|sostituit|modificat|inserit|aggiunt|soppress|integrat)[oaie]\b",
                x,
                re.I,
            )
        ]
        pie += [(None, distesa(x)) for x in q]
        r = [x for x in r if x not in q]
        solo_pdf = any("allegato in formato PDF" in x for x in r)
        if not solo_pdf and sum(map(len, r)) > 100:
            A = collections.OrderedDict(testo=r)
    b = re.search(r"\d{4}\s*,?\s*n\s*\.?\s*\d+\s*(.{10,400}?)(?:B\.\s?U|Bollettino)", h, re.S | re.I)
    pb = re.search(
        r"(?:B\.\s?U\.?|Bollettino Ufficiale).{0,60}?\b(?:del|dell\W)\s*(\d{1,2})\s*(?:[/.-]\s*(\d{1,2})\s*[/.-]|(\w+))\s*(\d{4})",
        h,
        re.I,
    )
    mm = (pb[2] or MESI.get((pb[3] or "").lower())) if pb else None
    abr = next(
        (
            x
            for _, x in N + pie
            if re.match(r"\W*(?:\d+\W+)?(?:la )?(?:presente )?legge(?: regionale)?(?: \w+){0,2} abrogat", x, re.I)
        ),
        None,
    )
    return dict(
        pubbl=f"{pb[4]}-{int(mm):02d}-{int(pb[1]):02d}" if mm and int(mm) < 13 else None,
        titolo=sp(re.sub(r"\(\s*\d+\s*\)", "", b[1])).strip('"“” ') if b else None,
        arts={a: "\n".join(L) for a, L in A.items()},
        note=N + pie,
        abr=abr,
    )


def main(reg, cart, elenco, db):
    E = json.load(open(elenco, encoding="utf8"))
    R = Archivio(db, reg)
    R.c.executescript("create table note(urn,articolo,azione,da,decorrenza,testo_precedente,nota)")
    K = R.k
    L = []
    persi = []
    for u, x in E.items():
        m = RIF.search(x)
        if not m or m[4].lower() not in MESI:
            K["voci non riconosciute"] += 1
            persi.append(x)
            continue
        d = f"{m[5]}-{MESI[m[4].lower()]:02d}-{int(m[3]):02d}"
        tp = (
            "legge.statutaria"
            if "STATUTARIA" in m[1].upper()
            else "legge" if m[1].upper().startswith("LEGGE") else m[1].split()[0].lower()
        )
        n = int(re.match(r"\d+", m[2])[0]) if re.match(r"\d+", m[2]) else 0
        k = re.sub(r"\W+", "_", re.sub(r"^https?://[^/?]+/?", "", u))[-90:]
        f = f"{cart}/leggi/{k}.html"
        if not os.path.exists(f):
            K["pagine non ancora scaricate"] += 1
            continue
        b = open(f, "rb").read()
        t = b.decode("cp1252" if reg == "lazio" else "utf8", "replace")
        p = (lazio if reg == "lazio" else basilicata)(t)
        if p is None:
            K["pagine senza legge"] += 1
            persi.append(x)
            p = dict(pubbl=None, titolo=None, arts={}, note=[], abr=None)
        L.append((f"urn:nir:regione.{reg}:{tp}:{d};{m[2]}", tp, d, n, m[2], p, x))
    c = collections.Counter(x[0] for x in L)
    K["urn doppie"] = sum(v - 1 for v in c.values())
    vis = set()
    R.indice(
        [(u, tp == "legge", int(d[:4]), n, d, p["pubbl"]) for u, tp, d, n, _, p, _ in {x[0]: x for x in L}.values()]
    )
    for u, tp, d, n, num, p, x in L:
        if u in vis:
            persi.append("doppia " + x)
            continue
        vis.add(u)
        link = set()
        leg = set()
        for art, q in p["note"]:
            K["note"] += 1
            S = subiti(q)
            if not S and q.startswith("Testo aggiornato con"):
                S = [("modificat", (y[1], y[2]), y[3], y[4]) for y in leggi_in(q)]
            if not S and p["abr"] == q:
                S = [("abrogat", (y[1], y[2]), y[3], y[4]) for y in leggi_in(q)[:1]]
            S = [s for s in S if not (s[1] == (tp.startswith("legge"), int(d[:4])) and s[2] == n)]
            K["note con legge"] += bool(S)
            for az, (l, an), nu, dt in fatti(q):
                link.add((u, R.urn(l, an, nu, dt), az, "nota della legge che modifica"))
                K["note della legge che modifica"] += 1
            for az, (l, an), nu, dt in S:
                v = R.urn(l, an, nu, dt)
                leg.add(v)
                link.add((v, u, az, "nota"))
            if q.startswith(("Pubblicata", "Legge pubblicata")) and not S:
                continue
            az, (l, an), nu, dt = S[0] if S else (None, (1, 0), 0, None)
            pr = PREC.search(q)
            R.c.execute(
                "insert into note values(?,?,?,?,?,?,?)",
                (u, art, az, R.urn(l, an, nu, dt) if nu else None, None, sp(pr[1]) if pr else None, q),
            )
            K["note con testo precedente"] += bool(pr)
        K["senza note di modifica"] += not leg
        K["articoli"] += len(p["arts"])
        K["testo non diviso in articoli"] += list(p["arts"]) == ["testo"]
        abr = bool(p["abr"])
        V = [
            dict(
                data=None if leg else p["pubbl"] or d,
                certa=not leg,
                arts=p["arts"],
                leggi=leg,
                nota=None,
                fonte="sito",
                tipo="testo aggiornato, versioni passate assenti" if leg else "testo unico disponibile",
            )
        ]
        R.atto(u, tp, d, num, p["titolo"], p["pubbl"], abr, V, link)
    print("da guardare", len(persi), persi[:12])
    R.fine()


if __name__ == "__main__":
    main(*sys.argv[1:5])
