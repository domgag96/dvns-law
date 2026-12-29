"""Toscana, secondo giro: i testi che la scheda dell'atto offre solo come PDF "Testo Storico" o PDF del testo attuale.
Uso: python3 -m versioning.regioni.scarica_toscana_storici CARTELLA   Legge le pagine gia' scaricate e prende solo i PDF che servono. Riprende da dove si e' fermato.
"""

import html
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET

from versioning.regioni.rete import Sito

B = "https://raccoltanormativa.consiglio.regione.toscana.it/"


def pdf_della_scheda(t):
    """(testo storico, testo attuale): indirizzi dei PDF con 'id=' nella scheda, None se mancano"""
    s = a = None
    for m in re.finditer(
        r'<a\b([^>]*)href="(class/download_doc\.php\?id=[0-9a-f-]+&(?:amp;)?ext=pdf)"([^>]*)>(.{0,120}?)</a>', t, re.S
    ):
        if "Testo Storico" in m[1] + m[3] + m[4]:
            s = s or html.unescape(m[2])
        else:
            a = a or html.unescape(m[2])
    return s, a


def serve(t, akn):
    """storico: se la legge e' stata cambiata o tolta e non c'e' il file originale; attuale: se il testo attuale strutturato e' vuoto"""
    s, a = pdf_della_scheda(t)
    vuoto = tolto = note = False
    try:
        r = ET.parse(akn).getroot()
        b = [e for e in r.iter() if isinstance(e.tag, str) and e.tag.rsplit("}", 1)[-1] == "body"]
        tolto = any(x.get("status") == "removed" for x in b)
        vuoto = not "".join("".join(x.itertext()) for x in b).strip()
        note = any(isinstance(e.tag, str) and e.tag.rsplit("}", 1)[-1] == "note" for e in r.iter())
    except (OSError, ET.ParseError):
        vuoto = True
    return s if s and "file_path=originali/" not in t and (vuoto or tolto or note) else None, (
        a if a and vuoto and not tolto else None
    )


def da_avere(cart, u):
    """[(file, indirizzo)] dei PDF in piu' che servono per un atto gia' scaricato"""
    k = re.sub(r"[^\w.-]+", "_", u.split("regione.toscana:")[-1])
    f = f"{cart}/atti/{k}.html"
    if not os.path.exists(f):
        return []
    st, at = serve(open(f, encoding="utf8", errors="replace").read(), f"{cart}/akn/{k}.xml")
    return [(f"{c}/{k}.pdf", h) for c, h in (("storico", st), ("attuale", at)) if h]


def main(cart):
    s = Sito(cart, 2)
    s.get("home.html", B)
    L = []
    persi = []
    t0 = time.time()
    c = [0, 0]
    el = json.load(
        open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "elenco_toscana.json"), encoding="utf8")
    )
    for u in sorted(el):
        q = da_avere(cart, u)
        L += q
        c[0] += sum(f.startswith("storico/") for f, _ in q)
        c[1] += sum(f.startswith("attuale/") for f, _ in q)
    print("da avere: storici", c[0], "attuali", c[1], flush=True)
    for n, (f, h) in enumerate(L):
        if not s.get(f, B + h):
            persi.append(f)
        if n % 25 == 0:
            print(n, len(L), int(time.time() - t0), "s", flush=True)
    json.dump(
        {"storici": c[0], "attuali": c[1], "persi": persi},
        open(os.path.join(cart, "riepilogo_storici.json"), "w"),
        indent=1,
    )
    print("FINE storici", c[0], "attuali", c[1], "persi", len(persi), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
