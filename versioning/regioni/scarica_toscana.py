"""Toscana: albero degli atti, poi per ognuno scheda Multivigenza, testo attuale (Akoma Ntoso) e versioni in PDF."""

import hashlib
import html
import json
import os
import re
import sys
import time

from versioning.regioni.multivigenza import versioni
from versioning.regioni.rete import Sito

B = "https://raccoltanormativa.consiglio.regione.toscana.it/"
idd = lambda h: hashlib.sha256(h.encode()).hexdigest()[:12]


def main(cart):
    s = Sito(cart)
    jar = cart + "/cookie"
    ck = ("-c", jar, "-b", jar)
    f = cart + "/atti.json"
    s.get("home.html", B, extra=ck)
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

        for giro in range(6):  # i nodi persi si richiedono: quelli gia' presi sono su disco
            del persi[:]
            atti.clear()
            pila = [(x, [x[3]]) for x in nodo(None, "radice")]
            visti = set()
            n = 0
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
                n += 1
                print("nodo", n, via[-1][:60], len(atti), flush=True) if n % 10 == 1 else 0
                for x in nodo(i, re.sub(r"[^\w-]", "_", i)):
                    pila.append((x, via + [html.unescape(x[3])]))
            print("giro", giro, len(atti), "persi", len(persi), flush=True)
            if not persi:
                break
            s.err = 0
            time.sleep(20)
        print("atti", len(atti), "nodi persi", persi, flush=True)
        if len(atti) < 3000:
            raise SystemExit("elenco troppo corto, mi fermo")
        json.dump(atti, open(f, "w"), ensure_ascii=False, indent=0)
    t0 = time.time()
    for n, u in enumerate(sorted(atti)):
        k = re.sub(r"[^\w.-]+", "_", u.split("regione.toscana:")[-1])
        t = (s.get(f"atti/{k}.html", B + f"articolo?urndoc={u}&pr=allegati,1") or b"").decode("utf8", "replace")
        m = re.search(r"class/download_doc\.php\?id=[0-9a-f-]+&(?:amp;)?ext=akm", t)
        if m:
            s.get(f"akn/{k}.xml", B + html.unescape(m.group(0)))
        for h, _, _ in versioni(t):
            s.get(f"pdf/{k}__{idd(h)}.pdf", B + h)
        if n % 50 == 0:
            print(n, len(atti), int(time.time() - t0), "s", flush=True)
    print("FINE", flush=True)


main(sys.argv[1])
