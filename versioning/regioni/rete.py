"""Scaricatore lento e riprendibile: una richiesta alla volta per sito, si ferma se il sito rifiuta."""

import datetime
import hashlib
import json
import os
import subprocess
import time

UA = "Mozilla/5.0 (compatible; ricerca-dati-aperti)"


class Rifiutato(Exception):
    pass


class Sito:
    def __init__(s, cart, pausa=1.0):
        s.c = cart
        s.p = pausa
        s.t = 0
        s.err = 0
        os.makedirs(cart, exist_ok=True)

    def get(s, nome, url, dati=None, extra=()):
        f = os.path.join(s.c, nome)
        if os.path.exists(f) and os.path.getsize(f):
            return open(f, "rb").read()
        os.makedirs(os.path.dirname(f), exist_ok=True)
        for prova in range(3):
            w = s.p - (time.time() - s.t)
            if w > 0:
                time.sleep(w)
            cmd = ["curl", "-sS", "-L", "--max-time", "90", "-A", UA, "-o", f + ".tmp", "-w", "%{http_code}", *extra]
            for k, v in (dati or {}).items():
                cmd += ["--data-urlencode", f"{k}={v}"]
            r = subprocess.run(cmd + [url], capture_output=True, text=True)
            s.t = time.time()
            cod = r.stdout.strip()
            if cod == "200":
                b = open(f + ".tmp", "rb").read()
                os.replace(f + ".tmp", f)
                s.err = 0
                with open(os.path.join(s.c, "richieste.jsonl"), "a") as l:
                    l.write(
                        json.dumps(
                            {
                                "url": url,
                                "file": nome,
                                "quando": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                                "byte": len(b),
                                "sha256": hashlib.sha256(b).hexdigest(),
                            }
                        )
                        + "\n"
                    )
                return b
            if cod in ("401", "403", "429"):
                raise Rifiutato(f"{cod} {url}")
            if cod == "404":
                break
            time.sleep((5, 30, 0)[prova])  # alcuni siti ogni tanto chiudono la connessione
        s.err += 1
        with open(os.path.join(s.c, "errori.jsonl"), "a") as l:
            l.write(json.dumps({"url": url, "codice": cod, "err": r.stderr[-150:]}) + "\n")
        if s.err >= 15:
            raise Rifiutato("troppi errori di fila: " + url)
        return None
