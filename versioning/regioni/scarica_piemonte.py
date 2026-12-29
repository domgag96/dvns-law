"""Piemonte (Arianna): elenco per anno, scheda di ogni legge e tutte le versioni della cronologia.
Uso: python scarica_piemonte.py CARTELLA [anno_da anno_a]   Riprende da dove si e' fermato."""

import datetime
import html
import json
import os
import re
import sys

from versioning.regioni.rete import Sito

H = "https://arianna.cr.piemonte.it"
D = H + "/iterlegcoordweb/dettaglioLegge.do?urnLegge="


def elenco(s, a):
    urn = {}
    p = 1
    while p < 30:
        t = (s.get(f"elenchi/{a}_{p}.html", H + f"/iterlegfo/elencoLeggi.do?annoLegge={a}&pagina={p}") or b"").decode(
            "utf8", "replace"
        )
        n = [html.unescape(u) for u in re.findall(r'dettaglioLegge\.do\?urnLegge=([^"&]+)', t)]
        nuovi = [u for u in n if u not in urn]
        if not nuovi:
            break
        urn.update(dict.fromkeys(nuovi))
        p += 1
    return list(urn)


def cronologia(t):
    return [(n, html.unescape(u)) for n, u in re.findall(r'"nota":"([^"]*)"\s*,\s*"urn":"[^"]*?urnLegge=([^"&]+)', t)]


def nome(u):
    return re.sub(r"[^\w.-]+", "_", u.replace("urn:nir:regione.piemonte:", ""))


def scarica_atto(s, u):
    """(versioni in cronologia, pagine non arrivate)"""
    b = s.get(f'schede/{nome(u.split("@")[0])}.html', D + u)
    if not b:
        return 0, [u]
    V = cronologia(b.decode("utf8", "replace"))
    return len(V), [v for _, v in V if not s.get(f"versioni/{nome(v)}.html", D + v)]


if __name__ == "__main__":
    s = Sito(sys.argv[1], 4)
    da, a = (int(x) for x in sys.argv[2:4]) if len(sys.argv) > 3 else (1971, datetime.date.today().year)
    tot = nv = 0
    persi = []
    for y in range(da, a + 1):
        L = elenco(s, y)
        print(y, "leggi", len(L), flush=True)
        for u in L:
            tot += 1
            v, p = scarica_atto(s, u)
            nv += v
            persi += p
    json.dump(
        {"leggi": tot, "versioni": nv, "persi": persi},
        open(os.path.join(sys.argv[1], f"riepilogo_{da}_{a}.json"), "w"),
        indent=1,
    )
    print("FINE leggi", tot, "versioni", nv, "persi", len(persi))
