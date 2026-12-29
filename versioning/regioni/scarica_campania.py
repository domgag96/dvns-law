"""Campania: leggi e regolamenti dal sito del Consiglio regionale (licenza CC BY 4.0), una richiesta ogni 10 secondi come chiede robots.txt.
Le leggi fino al 2009 sono quasi tutte nell'archivio unico SLR3.zip; dal sito si prendono quelle dal 2010 e le poche che nell'archivio mancano. Riprende da dove era arrivato.
Uso: python scarica_campania.py CARTELLA [minuti massimi]"""

import html
import json
import os
import re
import sys
import time
import zipfile

from versioning.regioni.rete import Rifiutato, Sito

H = "https://www.cr.campania.it"
E = H + "/leggi-progetti/leggi-regolamenti"
pul = lambda x: re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", " ", x))).strip()


def voci(t):
    """[(id, data, numero, titolo)] di una pagina dell'elenco"""
    V = []
    prima = 0
    for m in re.finditer(r"dettaglio-documento\?id=(\d+)", t):
        x = pul(t[prima : m.start()] + ">")
        prima = m.end()
        d = re.findall(r"data:\s*(\d\d/\d\d/\d{4})\s*numero:\s*(\S*)\s*titolo:\s*(.*)", x)
        if d:
            V.append((int(m[1]), d[-1][0], d[-1][1], re.sub(r"\s*Vai al.*$", "", d[-1][2]).strip()))
    return V


def documento(t):
    """indirizzo del testo principale nella scheda: quello dopo la voce "documento:" """
    i = t.find("documento:")
    m = re.search(r'href="([^"]*prendiDocumento\?id=\d+)"', t[i:] if i > 0 else t)
    return html.unescape(m[1]) if m else None


def scarica_atto(s, k):
    """None se la scheda non ha un documento, altrimenti se e' arrivato"""
    b = s.get(f"schede/{k}.html", f"{E}/dettaglio-documento?id={k}")
    u = documento(b.decode("utf8", "replace")) if b else None
    return bool(s.get(f"documenti/{k}.bin", u)) if u else None


def archivio_unico(cart):
    """scarica SLR3.zip e scrive i PDF in cart/pdf; ritorna gli (anno, numero) che contiene"""
    f = cart + "/storico.zip"
    b = Sito(cart, 10.0).get("storico.zip", H + "/TraspAmmArc/archivio-leggi/SLR3.zip")
    gia = set()
    if not b:
        raise SystemExit("archivio unico non scaricato")
    os.makedirs(cart + "/pdf", exist_ok=True)
    z = zipfile.ZipFile(f)
    for i in z.infolist():
        m = re.match(r".*/(\d{4})/([\w ]+\.pdf)$", i.filename, re.I)
        if not m:
            continue
        p = f"{cart}/pdf/{m[1]}__{m[2]}"
        n = re.search(r"LR_0*(\d+)", m[2])
        if not os.path.exists(p):
            open(p, "wb").write(z.read(i))
        if n and not re.search("All", m[2], re.I):
            gia.add((int(m[1]), int(n[1])))
    return gia


def main(cart, minuti=9999.0):
    gia = archivio_unico(cart)
    cart += "/sito"
    fine = time.time() + minuti * 60
    s = Sito(cart, 10.0)
    A = {}
    senza = []
    mancano = []
    try:
        b = s.get("elenco/0.html", E)
        n = max(map(int, re.findall(r"\?page=(\d+)", b.decode("utf8", "replace"))))
        for p in range(n + 1):
            if time.time() > fine:
                print("FINE GIRO elenco", p, "di", n)
                return
            b = s.get(f"elenco/{p}.html", f"{E}?page={p}" if p else E)
            V = voci(b.decode("utf8", "replace")) if b else []
            if len(V) < 10 and p < n:
                mancano.append((p, len(V)))
            for v in V:
                A[v[0]] = v
        json.dump(sorted(A.values(), reverse=True), open(cart + "/elenco.json", "w"), ensure_ascii=False, indent=0)
        print("elenco", len(A), "pagine corte", mancano, flush=True)
        for i, (k, d, num, _) in enumerate(sorted(A.values(), key=lambda v: -v[0])):
            x = re.search(r"\d+", num)
            if int(d[-4:]) < 2010 and x and (int(d[-4:]), int(x[0])) in gia:
                continue
            if time.time() > fine:
                print("FINE GIRO", i, "di", len(A), flush=True)
                return
            if scarica_atto(s, k) is None:
                senza.append(k)
                continue
            if i % 40 == 0:
                print(i, "di", len(A), flush=True)
        print("FINITO", len(A), "senza documento", senza, flush=True)
    except Rifiutato as e:
        print("IL SITO RIFIUTA, mi fermo:", e)


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 9999.0)
