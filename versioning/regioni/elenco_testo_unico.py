"""Elenco delle leggi di Basilicata e Lazio, preso dai siti dei due Consigli regionali.

    python3 -m versioning.regioni.elenco_testo_unico basilicata lazio     (scrive raw/elenchi/NOME.json)

Il Lazio ha un elenco per anno. La Basilicata da' a ogni testo un codice progressivo e, quando aggiorna una legge, la
ripubblica con un codice nuovo: `elenco_basilicata.json` dice a quale legge corrisponde ogni codice gia' visto, i
successivi si provano in ordine finche' finiscono.
"""

import datetime
import html
import json
import os
import re
import sys

from versioning.regioni.note import MESI
from versioning.regioni.rete import Sito

LAZIO = "https://www.consiglio.regione.lazio.it/"
BASILICATA = "https://atticonsiglio.consiglio.basilicata.it/ad_elenco_leggi"
NOTI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "elenco_basilicata.json")
NOMI = {v: k for k, v in MESI.items()}
VUOTE = 6  # codici vuoti di fila dopo i quali non ce ne sono altri


def voce(regione, tipo, data, numero):
    a, m, g = data.split("-")
    return f"{regione.upper()} - LEGGE {'STATUTARIA' if tipo == 'legge.statutaria' else 'REGIONALE'} n. {numero} del {int(g)} {NOMI[int(m)]} {a}"


def lazio_anno(s, anno):
    """{codice della scheda: (tipo, data, numero)}"""
    out = {}
    p = 1
    while True:
        b = s.get(f"elenchi/{anno}_{p}.html", f"{LAZIO}?vw=leggiregionali&sv=vigente&annoLegge={anno}&pg={p}")
        if b is None:
            raise ValueError(f"elenco {anno} non arrivato")
        t = b.decode("cp1252", "replace")
        for n, g, m, a, i in re.findall(
            r"<li>\s*Legge n&deg;\s*(\w+)\s+del\s+(\d{1,2}) (\w+) (\d{4})\s*<br>\s*<a href='\?vw=leggiregionalidettaglio&amp;id=(\d+)&amp;sv=vigente'",
            t,
        ):
            d = f"{a}-{MESI[m.lower()]:02d}-{int(g):02d}"
            if ("legge", d, n) not in out.values():  # la prima scheda, se una legge ne ha due
                out[int(i)] = ("legge", d, n)
        if f"annoLegge={anno}&amp;pg={p + 1}'" not in t:
            return out
        p += 1


def testata(t):
    """(tipo, data, numero) dalla prima riga del testo, None se la pagina e' vuota, False se non si capisce"""
    i = t.find('id="MainContent_LblLegge"')
    x = re.sub(r"<!--.*?-->|<xml.*?</xml>|<style.*?</style>", "", t[t.find(">", i) + 1 : t.find("<footer", i)], flags=re.S)
    x = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip()
    if i < 0 or len(x) < 50:
        return None
    m = re.search(
        r"\bLegge\s+(Regionale|Statutaria)(?:\s+Regionale)?\W+(\d{1,2})\W{0,3}\s*(" + "|".join(MESI) + r")\s+(\d{4})\W+n\W{0,4}(\d+)",
        x[:3000],
        re.I,
    )
    if not m:
        return False
    return (
        "legge.statutaria" if m[1].lower() == "statutaria" else "legge",
        f"{m[4]}-{MESI[m[3].lower()]:02d}-{int(m[2]):02d}",
        m[5],
    )


def pagina_basilicata(s, codice):
    return s.get(f"leggi/ad_elenco_leggi_codice_{codice}.html", f"{BASILICATA}?codice={codice}")


def basilicata(s):
    """({(tipo, data, numero): codice piu' recente}, codici nuovi, problemi)"""
    noti = {int(c): tuple(x) for c, x in json.load(open(NOTI, encoding="utf8")).items()}
    nuovi = {}
    problemi = []
    c, vuote = max(noti), 0
    while vuote < VUOTE:
        c += 1
        b = pagina_basilicata(s, c)
        x = testata(b.decode("utf8", "replace")) if b else None
        vuote = vuote + 1 if b and x is None else 0
        if not b:
            problemi.append(f"codice {c}: pagina non arrivata")
            if len(problemi) > 10:
                raise ValueError("troppe pagine non arrivate")
        elif x is False:
            problemi.append(f"codice {c}: legge non riconosciuta")
        elif x:
            nuovi[c] = x
    return {x: k for k, x in sorted((noti | nuovi).items())}, nuovi, problemi


def main(nomi):
    for nome in nomi:
        if nome == "lazio":
            s = Sito("raw/lazio", 1.0)
            A = {}
            for a in range(1971, datetime.date.today().year + 1):
                A |= {f"https://www.consiglio.regione.lazio.it?vw=leggiregionalidettaglio&id={c}&sv=vigente": voce("lazio", *x)
                      for c, x in lazio_anno(s, a).items()}
        else:
            L, nuovi, problemi = basilicata(Sito("raw/basilicata", 1.0))
            A = {f"{BASILICATA}?codice={c}": voce("basilicata", *x) for x, c in L.items()}
            print("codici nuovi", len(nuovi), "problemi", problemi)
        os.makedirs("raw/elenchi", exist_ok=True)
        json.dump(A, open(f"raw/elenchi/{nome}.json", "w"), ensure_ascii=False, indent=0)
        print(nome, "leggi", len(A), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
