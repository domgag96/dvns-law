"""Scarica la pagina di ogni legge dell'elenco Normattiva di una Regione. Aspetta che l'elenco sia pronto."""

import json
import os
import re
import sys
import time

from versioning.regioni.rete import Sito


def main(nome, pausa=1.0, limite=0):
    f = f"raw/elenchi/{nome}.json"
    while not os.path.exists(f):
        time.sleep(20)
    A = json.load(open(f))
    s = Sito("raw/" + nome, pausa)
    persi = []
    t0 = time.time()
    for n, u in enumerate(sorted(A)):
        k = re.sub(r"\W+", "_", re.sub(r"^https?://[^/?]+/?", "", u))[-90:]
        w = re.sub(r"^http:", "https:", u)
        w = re.sub(r"(\.it)\?", r"\1/?", w)
        if not s.get(f"leggi/{k}.html", w):
            persi.append(u)
        if n % 100 == 0:
            print(n, len(A), "persi", len(persi), int(time.time() - t0), "s", flush=True)
        if limite and n >= limite:
            return
    json.dump({"atti": len(A), "persi": persi}, open(f"raw/{nome}/riepilogo.json", "w"))
    print("FINE", len(A), "persi", len(persi), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 1.0)
