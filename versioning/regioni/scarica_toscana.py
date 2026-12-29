"""Toscana: per ogni atto scheda Multivigenza, testo attuale (Akoma Ntoso) e versioni in PDF.
Uso: python scarica_toscana.py CARTELLA [anno_da anno_a]   Riprende da dove si e' fermato."""

import hashlib
import html
import json
import os
import re
import sys
import time

from versioning.regioni.multivigenza import link, versioni
from versioning.regioni.rete import Sito

B = "https://raccoltanormativa.consiglio.regione.toscana.it/"
idd = lambda h: hashlib.sha256(h.encode()).hexdigest()[:12]


# solo i PDF delle versioni: i tre link del testo attuale hanno 'id='
def link_pdf(t):
    return {h for h in link(t) if "?id=" not in h}


def scarica_atto(s, u):
    """(versioni, testo storico si'/no, file non arrivati)"""
    persi = []
    k = re.sub(r"[^\w.-]+", "_", u.split("regione.toscana:")[-1])
    t = (s.get(f"atti/{k}.html", B + f"articolo?urndoc={u}&pr=allegati,1") or b"").decode("utf8", "replace")
    m = re.search(r"class/download_doc\.php\?id=[0-9a-f-]+&(?:amp;)?ext=akm", t)
    if not t:
        persi.append(u)
    elif not m or not s.get(f"akn/{k}.xml", B + html.unescape(m.group(0))):
        persi.append(u + " testo attuale")
    V = dict.fromkeys(h for h, _, _ in versioni(t))
    persi += [u + " non letta " + h for h in link_pdf(t) - set(V)]
    for h in V:
        if not s.get(f"pdf/{k}__{idd(h)}.pdf", B + h):
            persi.append(u + " " + h)
    o = re.search(
        r'class/download_doc\.php\?file_path=(originali/[\w.-]+\.pdf)&(?:amp;)?[^"]*', t
    )  # testo storico: la legge com'era all'inizio
    if o:
        if not s.get(o.group(1), B + html.unescape(o.group(0))):
            persi.append(u + " " + o.group(1))
    return len(V), bool(o), persi


def main(cart, da, a_):
    s = Sito(cart, 2)
    s.get("home.html", B)
    qui = os.path.dirname(os.path.abspath(__file__))
    atti = json.load(open(os.path.join(qui, "elenco_toscana.json"), encoding="utf8"))
    anno = lambda u: int(re.search(r":(\d{4})-", u).group(1))
    atti = {u: x for u, x in atti.items() if da <= anno(u) <= a_}
    nv = no = 0
    persi = []
    t0 = time.time()
    for n, u in enumerate(sorted(atti)):
        v, o, p = scarica_atto(s, u)
        nv += v
        no += o
        persi += p
        if n % 50 == 0:
            print(n, len(atti), int(time.time() - t0), "s", flush=True)
    json.dump(
        {"atti": len(atti), "versioni": nv, "originali": no, "persi": persi},
        open(os.path.join(cart, f"riepilogo_{da}_{a_}.json"), "w"),
        indent=1,
    )
    print("FINE atti", len(atti), "versioni", nv, "originali", no, "persi", len(persi), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], *((int(x) for x in sys.argv[2:4]) if len(sys.argv) > 3 else (1900, 2100)))
