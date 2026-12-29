"""Calabria: scarica la pagina di ogni legge dell'elenco Normattiva, nei limiti di robots.txt del Consiglio regionale:
solo fra le 06:00 e le 08:45 UTC, una pagina ogni 30 secondi. Si ferma da solo e riprende da dove era arrivato.
Uso: python scarica_calabria.py CARTELLA elenco.json [minuti massimi]"""

import datetime
import json
import os
import re
import sys
import time

from versioning.regioni.rete import Rifiutato, Sito

H = "https://www.consiglioregionale.calabria.it"
APERTO, CHIUSO, PAUSA = datetime.time(6, 0), datetime.time(8, 44), 31
ora = lambda: datetime.datetime.now(datetime.timezone.utc)
in_orario = lambda t: APERTO <= t.time() < CHIUSO


def regole(testo):
    """(secondi fra due pagine, inizio, fine) scritti in robots.txt; None dove manca"""
    r = re.search(r"^\s*Request-rate:\s*(\d+)/(\d+)", testo, re.I | re.M)
    v = re.search(r"^\s*Visit-time:\s*(\d{4})\s*-\s*(\d{4})", testo, re.I | re.M)
    return (int(r[2]) / int(r[1]) if r else None), (v[1] if v else None), (v[2] if v else None)


def indirizzo(u):
    m = re.search(r"numero=(\w+)&anno=(\d{4})", u)
    return (
        (
            f"{m[2]}_{int(m[1]):03d}" if m[1].isdigit() else f"{m[2]}_{m[1]}",
            f"{H}/bdf/api/BDF?numero={m[1]}&anno={m[2]}",
        )
        if m
        else None
    )


def main(cart, elenco, minuti=9999.0):
    if not in_orario(ora()):
        print("fuori orario, nessuna richiesta", ora().time())
        return
    fine = time.time() + minuti * 60
    s = Sito(cart, PAUSA)
    g = ora().date().isoformat()
    b = s.get(f"robots/{g}.txt", H + "/robots.txt")
    if not b:
        print("robots.txt non leggibile: mi fermo")
        return
    r = regole(b.decode("utf8", "replace"))
    print("regole di oggi", r, flush=True)
    if r != (30.0, "0600", "0845"):
        print("le regole del sito sono cambiate: mi fermo")
        return
    L = sorted({x for x in map(indirizzo, json.load(open(elenco))) if x}, reverse=True)
    fatti = 0
    try:
        for k, u in L:
            f = f"{cart}/leggi/{k}.bin"
            if os.path.exists(f) and os.path.getsize(f):
                continue
            if not in_orario(ora() + datetime.timedelta(seconds=PAUSA)) or time.time() > fine:
                break
            fatti += bool(s.get(f"leggi/{k}.bin", u))
            if fatti % 25 == 1:
                print(ora().strftime("%H:%M"), k, "scaricate ora", fatti, flush=True)
    except Rifiutato as e:
        print("IL SITO RIFIUTA, mi fermo:", e)
    n = sum(os.path.exists(f"{cart}/leggi/{k}.bin") for k, _ in L)
    print("FINE GIRO", ora().strftime("%F %H:%M"), "scaricate ora", fatti, "in tutto", n, "su", len(L), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 9999.0)
