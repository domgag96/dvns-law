"""Piemonte (Arianna): elenco per anno, scheda di ogni legge e tutte le versioni della cronologia.
Uso: python scarica_piemonte.py CARTELLA [anno_da anno_a]   Riprende da dove si e' fermato."""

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


if __name__ == "__main__":
    s = Sito(sys.argv[1], 4)
    da, a = (int(x) for x in sys.argv[2:4]) if len(sys.argv) > 3 else (1971, 2026)
    tot = nv = 0
    persi = []
    for y in range(da, a + 1):
        L = elenco(s, y)
        print(y, "leggi", len(L), flush=True)
        for u in L:
            b = s.get(f'schede/{nome(u.split("@")[0])}.html', D + u)
            tot += 1
            if not b:
                persi.append(u)
                continue
            for n, v in cronologia(b.decode("utf8", "replace")):
                nv += 1
                if not s.get(f"versioni/{nome(v)}.html", D + v):
                    persi.append(v)
    json.dump(
        {"leggi": tot, "versioni": nv, "persi": persi},
        open(os.path.join(sys.argv[1], f"riepilogo_{da}_{a}.json"), "w"),
        indent=1,
    )
    print("FINE leggi", tot, "versioni", nv, "persi", len(persi))
