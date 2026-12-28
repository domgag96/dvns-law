"""Archivio locale del Piemonte (Arianna). Uso: python piemonte.py CARTELLA_DATI archivio.db   (non scarica nulla)"""

import glob
import html
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor

from versioning.regioni.archivio import Archivio
from versioning.regioni.rinvii import AZ

P = "urn:nir:regione.piemonte:"
pul = lambda x: re.sub(r"\s+", " ", html.unescape(html.unescape(re.sub(r"<[^>]+>", " ", x)))).strip()
nome = lambda u: re.sub(r"[^\w.-]+", "_", u.replace(P, ""))


def cronologia(t):
    return [(n, html.unescape(u)) for n, u in re.findall(r'"nota":"([^"]*)"\s*,\s*"urn":"[^"]*?urnLegge=([^"&]+)', t)]


def pagina(f):
    t = open(f, encoding="utf8", errors="replace").read()
    t = re.sub(r"<(script|style)\b.*?</\1>|<!--.*?-->", " ", t, flags=re.S)
    i = t.find('id="articolato"')
    fi = min(
        [
            x
            for x in (
                t.find('class="formulafinale"', i),
                t.find('class="conclusione"', i),
                t.find('class="notecoordinate"', i),
            )
            if x > 0
        ]
        or [len(t)]
    )
    corpo = t[t.find(">", i) + 1 : fi] if i >= 0 else ""
    A = {}
    ndr = {}
    pz = re.split(r'<a id="(art[\w.-]*?)" name="[^"]*"></a>\s*<div class="articolo">', corpo)
    for k, x in zip(pz[1::2], pz[2::2]):
        for r in re.findall(r'href="#(ndr[\w]+)"', x):
            ndr[r] = k
        x = re.sub(r"<sup>.*?</sup>", " ", x, flags=re.S)
        x = re.split(r'<a id="(?:cap|tit|sez|par|lib|all)[\w.-]*" name', x)[0]
        y = k[3:] or k
        b = y
        q = 2
        while y in A:
            y = f"{b}#{q}"
            q += 1
        A[y] = pul(x)
    note = []
    for r, x in re.findall(r'<span id="(ndr\w+)">(.*?)</span>\s*</p>', t, re.S):
        tx = pul(x)
        az = [(m.start(), m[1].lower()) for m in AZ.finditer(tx)]
        L = re.findall(r"urnLegge=(urn:nir:regione\.piemonte:legge:\d{4}-\d\d-\d\d;\d+)", html.unescape(x))
        note.append(
            (
                ndr.get(r),
                az[-1][1] if az else None,
                L[-1] if L and az and re.search(r"ad opera|\b(?:dal|dall|dalla|dagli|dalle)\b", tx) else None,
                L,
                tx,
            )
        )
    ini = t.find("Torna indietro")
    test = pul(t[ini if ini > 0 else 0 : (t.find("Sommario", ini) if t.find("Sommario", ini) > 0 else ini + 3000)])
    return A, note, test, pul(corpo)


def uno(f):
    t = open(f, encoding="utf8", errors="replace").read()
    C = cronologia(t)
    B = os.path.dirname(os.path.dirname(f))
    out = []
    for n, u in C:
        p = f"{B}/versioni/{nome(u)}.html"
        m = re.match(r"dal (\d\d)/(\d\d)/(\d{4})(?: al (\d\d)/(\d\d)/(\d{4}))?", n)
        d = u.split("@")[1] if "@" in u else None
        d2 = f"{m[3]}-{m[2]}-{m[1]}" if m else None
        out.append(
            (n, u, d or d2, d != d2 and bool(d2 and d))
            + ((True,) + pagina(p) if os.path.exists(p) and os.path.getsize(p) else (False, {}, [], "", ""))
        )
    return f, out, pagina(f) if not C else None


def main(cart, db):
    fs = sorted(glob.glob(cart + "/schede/*.html"))
    a = Archivio(db, "piemonte")
    k = a.k
    with ProcessPoolExecutor(max(1, min(6, os.cpu_count() or 1))) as p:
        R = list(p.map(uno, fs, chunksize=10))
    U = []
    strani = []
    for f, V, sola in R:
        if not V:
            k["schede senza cronologia"] += 1
            strani.append((os.path.basename(f), sola[2][:200]))
            continue
        u = V[0][1].split("@")[0]
        m = re.match(r".*:(\w+):(\d{4})-(\d\d)-(\d\d);(\d+)$", u)
        if not m:
            k["urn non riconosciute"] += 1
            strani.append(u)
            continue
        U.append((u, m, V))
    a.indice([(u, m[1] == "legge", int(m[2]), int(m[5]), f"{m[2]}-{m[3]}-{m[4]}", V[0][2]) for u, m, V in U])
    visti = set()
    for u, m, V in U:
        if u in visti:
            k["schede doppie"] += 1
            continue
        visti.add(u)
        Q = []
        link = set()
        V = sorted(V, key=lambda x: x[2] or "")
        test = ""
        for n, uu, d, div, ce, A, note, te, corpo in V:
            k["versioni elencate"] += 1
            k["pagine mancanti"] += not ce
            k["date discordanti"] += div
            test = te or test
            if ce and not A:
                k["pagine senza articoli"] += 1
                strani.append((nome(uu), n, te[:160], corpo[:120], [x[4][:120] for x in note[:2]]))
            for art, az, da, L, tx in note:
                k["note"] += 1
                k["note senza legge riconosciuta"] += not da
                if da:
                    link.add((da, u, az, "nota"))
            if not ce:
                continue
            leg = {x[2] for x in note if x[2]}
            Q.append(dict(data=d, certa=1, arts=A, leggi=leg, nota=n, fonte=nome(uu) + ".html", tipo=None))
        abr = bool(re.search(r"\babrogat", test, re.I)) or bool(Q and not Q[-1]["arts"] and len(Q) > 1)
        for i, x in enumerate(Q):
            if i and not x["arts"]:
                x["tipo"] = "abrogazione"
            elif i == 0:
                x["tipo"] = "originale" if not x["leggi"] else "prima versione disponibile"
        ti = re.search(r'"(.*?)"\s*\.?\s*(?:\[\d+\]\s*)*\(\s*B\.? ?U', test) or re.search(r'"(.*?)"', test)
        a.atto(u, m[1], f"{m[2]}-{m[3]}-{m[4]}", m[5], ti[1].strip() if ti else None, V[0][2], abr, Q, link)
    a.fine()
    print("casi da guardare", len(strani))
    [print("  ", x) for x in strani[:15]]


if __name__ == "__main__":
    main(*sys.argv[1:3])
