"""Elenco ufficiale delle leggi di una Regione dal motore federato di Normattiva: titolo, stato, indirizzo sul sito regionale.
Uso: python -m versioning.regioni.elenco_normattiva 2 8   (scrive raw/elenchi/basilicata.json e raw/elenchi/lazio.json)
"""

import html
import json
import re
import sys
import time

from versioning.regioni.rete import Sito

U = "https://www.normattiva.it/mfr/ricerca/avanzata/1"
TOT = {
    2: ("basilicata", 2318),
    8: ("lazio", 2533),
    4: ("calabria", 1952),
}  # numero della Regione nel motore di Normattiva, nome, leggi attese il 28/12/2026


def leggi(b):
    t = b.decode("utf8", "replace")
    m = re.search(
        r"([\d.]+)\s*att[oi]\b",
        re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", t[t.find("Risultato") :] if "Risultato" in t else "")),
    )
    n = int(m[1].replace(".", "")) if m else 0
    L = [
        (html.unescape(a), re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", "", x))).strip())
        for a, x in re.findall(r'<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', t, re.S)
    ]
    return n, [x for x in L if re.search(r" n\. ?\S+ del ", x[1])]


def main(r):
    nome, tot = TOT[r]
    s = Sito(f"raw/elenchi/{nome}", 1.2)
    A = {}
    persi = []

    def q(a, m=""):
        f = f'{a}{"-"+m if m else ""}.html'
        for _ in range(4):
            b = s.get(
                f,
                U,
                extra=[
                    "-X",
                    "POST",
                    "-d",
                    f"regioneList={r}&_regioneList=on&tipoLeggeList=LEGGEP&tipoLeggeList=LEGGES&tipoLeggeList=LEGGER&tipoLeggeList=REGO&_tipoLeggeList=on&titoloContainsType=ALL_WORDS&testoContainsType=ALL_WORDS&annoProvvedimento={a}&meseProvvedimento={m}",
                ],
            )
            if b:
                s.err = 0
                return leggi(b)
            time.sleep(6)
        persi.append((a, m))
        return 0, []

    for a in range(1970, 2027):
        n, L = q(a)
        if n > len(L):
            L = []
            for m in range(1, 13):
                k, l = q(a, str(m))
                L += l
                if k > len(l):
                    persi.append((a, m, k, len(l)))
        if n != len({u for u, _ in L}):
            persi.append((a, "attesi", n, "letti", len(L)))
        for u, x in L:
            A[u] = x
    json.dump(A, open(f"raw/elenchi/{nome}.json", "w"), ensure_ascii=False, indent=0)
    print(nome, "letti", len(A), "attesi", tot, "persi", persi, flush=True)


if __name__ == "__main__":
    for r in map(int, sys.argv[1:]):
        main(r)
