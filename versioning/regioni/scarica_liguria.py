"""Liguria: albero degli atti, poi per ognuno scheda Multivigenza, testo attuale (Akoma Ntoso) e versioni passate in PDF."""

import hashlib
import html
import json
import os
import re
import sys

from versioning.regioni.multivigenza import versioni
from versioning.regioni.rete import Sito

B = "https://lrv.regione.liguria.it/liguriass_prod/"


def main(cart):
    s = Sito(cart)
    jar = os.path.join(cart, "cookie")
    ck = ("-c", jar, "-b", jar)
    if not os.path.exists(jar):
        s.get("home.html", B, extra=ck)
    f = cart + "/atti.json"
    if os.path.exists(f):
        atti = json.load(open(f))
    else:
        atti = {}
        persi = []

        def nodo(i, nome):
            t = (
                s.get(f"albero/{nome}.xml", B + "ajaxtree/ajaxtree.php" + (f"?id={i}" if i else ""), extra=ck) or b""
            ).decode("utf8", "replace")
            if "<block" not in t:
                persi.append(nome)
            return re.findall(r'<item id="([^"]*)"[^>]*type="(\w+)"[^>]*>\s*<a([^>]*)>(.*?)</a>', t, re.S)

        pila = [(x, [x[3]]) for x in nodo(None, "radice")]
        visti = set()
        while pila:
            (i, tp, at, tx), via = pila.pop()
            if i in visti:
                continue
            visti.add(i)
            m = re.search(r'urndoc=([^&"]+)', at)
            if m:
                ti = re.search(r'title="([^"]*)"', at)
                atti[html.unescape(m.group(1))] = {"via": via, "titolo": html.unescape(ti.group(1)) if ti else tx}
                continue
            for x in nodo(i, re.sub(r"[^\w-]", "_", i)):
                pila.append((x, via + [html.unescape(x[3])]))
        print("atti", len(atti), "nodi persi", persi, flush=True)
        if len(atti) < 1500:
            raise SystemExit("elenco troppo corto, mi fermo")
        json.dump(atti, open(f, "w"), ensure_ascii=False, indent=0)
    for n, u in enumerate(sorted(atti)):
        k = re.sub(r"[^\w.-]+", "_", u.split("regione.liguria:")[-1])
        t = (s.get(f"atti/{k}.html", B + f"articolo?urndoc={u}&pr=allegati,1") or b"").decode("utf8", "replace")
        m = re.search(r"class/download_doc\.php\?id=[0-9a-f-]+&(?:amp;)?ext=akm", t)
        if m:
            s.get(f"akn/{k}.xml", B + html.unescape(m.group(0)))
        for h, _, _ in versioni(t):
            s.get(f"pdf/{k}__{hashlib.sha256(h.encode()).hexdigest()[:12]}.pdf", B + h)
        if n % 100 == 0:
            print(n, len(atti), flush=True)
    print("FINE", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
