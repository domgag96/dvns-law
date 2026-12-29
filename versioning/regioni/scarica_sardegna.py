"""Leggi della Sardegna (leggiregionali.regione.sardegna.it): elenco, vigenze, testo di ogni vigenza (HTML/AKN, oppure PDF)."""

import json
import sys
import time

from versioning.regioni.rete import Sito

B = "https://leggiregionali.regione.sardegna.it/regional-laws/front-office/"


def elenco(s):
    A = []
    p = 0
    while True:
        d = json.loads(s.get(f"elenco/{p:03d}.json", f"{B}search?page={p}&size=200"))
        A += d["content"]
        p += 1
        if d["last"]:
            assert len({x["id"] for x in A}) == d["totalElements"], (len({x["id"] for x in A}), d["totalElements"])
            return A


def scarica_atto(s, a):
    """(testi dell'atto, quelli non arrivati)"""
    i = a["id"]
    persi = []
    vig = s.get(f"vigenze/{i}.json", B + i + "/vigenze")
    I = [i]
    for x in json.loads(vig or b"[]"):
        c = [r["id"] for r in x["revisions"] if r["current"]] or [x["id"]]
        I += [z for z in c if z not in I]
    if vig is None:
        persi.append(i)
    for j in I:
        ok = None
        if a["fileType"] == "AKN" or j != i:
            ok = s.get(f"testi/{j}.html", f"{B}{j}/rendering")
        if not ok:
            ok = s.get(f"pdf/{j}.pdf", f"{B}{j}/files/pdf")
        if not ok:
            persi.append(i + " " + j)
    return I, persi


def main(cart, solo=None, limite=0, parte=None):
    s = Sito(cart, 0.6)
    A = elenco(s)
    t0 = time.time()
    persi = []
    nv = 0
    if solo == "elenco":
        return A
    if parte is not None:
        A = A[parte::2]
    for n, a in enumerate(A):
        if limite and time.time() - t0 > limite:
            print("tempo", n, len(A))
            return
        I, p = scarica_atto(s, a)
        nv += len(I)
        persi += p
        if n % 50 == 0:
            print(n, len(A), nv, "persi", len(persi), int(time.time() - t0), "s", flush=True)
    json.dump(
        {"atti": len(A), "testi": nv, "persi": persi},
        open(f'{cart}/riepilogo{"" if parte is None else parte}.json', "w"),
    )
    print("FINE", len(A), nv, "persi", len(persi), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], None, 0, int(sys.argv[2]) if len(sys.argv) > 2 else None)
