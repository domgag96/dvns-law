"""Liguria: albero degli atti, poi per ognuno scheda Multivigenza, testo attuale (Akoma Ntoso) e versioni passate in PDF."""

import hashlib
import html
import json
import os
import re
import sys

from versioning.regioni import albero
from versioning.regioni.multivigenza import versioni
from versioning.regioni.rete import Sito

B = "https://lrv.regione.liguria.it/liguriass_prod/"


def biscotti(s, base=B):
    """Il sito vuole un cookie di sessione."""
    jar = os.path.join(s.c, "cookie")
    ck = ("-c", jar, "-b", jar)
    if not os.path.exists(jar):
        s.get("home.html", base, extra=ck)
    return ck


def scarica_atto(s, u):
    """file non arrivati"""
    k = re.sub(r"[^\w.-]+", "_", u.split("regione.liguria:")[-1])
    t = (s.get(f"atti/{k}.html", B + f"articolo?urndoc={u}&pr=allegati,1") or b"").decode("utf8", "replace")
    persi = [] if t else ["pagina"]
    m = re.search(r"class/download_doc\.php\?id=[0-9a-f-]+&(?:amp;)?ext=akm", t)
    if m:
        if not s.get(f"akn/{k}.xml", B + html.unescape(m.group(0))):
            persi.append("testo attuale")
    for h, _, _ in versioni(t):
        if not s.get(f"pdf/{k}__{hashlib.sha256(h.encode()).hexdigest()[:12]}.pdf", B + h):
            persi.append("versione " + h)
    return persi


def main(cart):
    s = Sito(cart)
    ck = biscotti(s)
    f = cart + "/atti.json"
    if os.path.exists(f):
        atti = json.load(open(f))
    else:
        atti = {}
        persi = []

        def nodo(i=None):
            x = albero.nodo(s, B, i, ck)
            if x is None:
                persi.append(i)
            return x or []

        pila = [(x, [x[3]]) for x in nodo()]
        visti = set()
        while pila:
            (i, tp, at, tx), via = pila.pop()
            if i in visti:
                continue
            visti.add(i)
            if y := albero.atto(at, tx):
                atti[y[0]] = {"via": via, "titolo": y[1]}
                continue
            for x in nodo(i):
                pila.append((x, via + [html.unescape(x[3])]))
        print("atti", len(atti), "nodi persi", persi, flush=True)
        if len(atti) < 1500:
            raise SystemExit("elenco troppo corto, mi fermo")
        json.dump(atti, open(f, "w"), ensure_ascii=False, indent=0)
    for n, u in enumerate(sorted(atti)):
        scarica_atto(s, u)
        if n % 100 == 0:
            print(n, len(atti), flush=True)
    print("FINE", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
