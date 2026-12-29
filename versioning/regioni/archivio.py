"""Parte comune: scrive l'archivio SQLite (atti, versioni, testi, diff, collegamenti) e stampa i controlli."""

import collections
import json
import os
import re
import sqlite3
import sys
import unicodedata

from versioning.regioni.rinvii import Generica

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf8", errors="replace")  # Windows
# confronto senza spazi, punteggiatura e accenti (i vecchi testi scrivono piu`, e`)
norma = lambda x: re.sub(
    r"[\W_]+", "", "".join(c for c in unicodedata.normalize("NFKD", (x or "").lower()) if not unicodedata.combining(c))
)
SCHEMA = """create table atti(urn text primary key,tipo,data,numero,titolo,pubblicata,abrogato int,testo_disponibile int);
create table versioni(urn,n int,data,data_certa int,articoli int,tipo,nota_del_sito,fonte_testo,primary key(urn,n)); create table testi(urn,n int,articolo,testo);
create table diff(urn,n int,articolo,azione,prima,dopo); create table collegamenti(da,a,data,tipo,n int,origine,dubbio int default 0);"""



def gia_noti():
    """Atti gia' nel database: servono a riconoscere le leggi citate quando se ne ricostruiscono solo alcune.

    ATTI_NOTI e' un file con [[urn, e' legge, anno, numero, data, pubblicata]], preparato da aggiorna.py."""
    f = os.environ.get("ATTI_NOTI")
    return [tuple(x) for x in json.load(open(f, encoding="utf8"))] if f else []


class Archivio:
    def __init__(s, db, regione):
        if os.path.exists(db):
            os.remove(db)
        s.c = sqlite3.connect(db)
        s.c.executescript(SCHEMA)
        s.r = regione
        s.k = collections.Counter()
        s.I = {}
        s.D = {}
        s.es = []

    def indice(s, atti):
        """atti: (urn, e' legge, anno, numero, data, pubblicata)"""
        atti = list(atti)
        qui = {x[0] for x in atti}
        for u, L, a, n, d, p in atti + [x for x in gia_noti() if x[0] not in qui]:
            s.I.setdefault((L, a, n), []).append((u, d, p))
            s.D[u] = (d, p)

    def urn(s, L, a, n, d=None):
        x = s.I.get((L, a, n)) or []
        ge = isinstance(L, Generica)
        if d:
            x = [y for y in x if y[1] == d] or (x if not ge else [])
        if ge and L.tipo != "legge":
            x = []
        if len(x) == 1:
            return x[0][0]
        if ge and not x:
            s.k["rinvii a leggi dello Stato"] += 1
            return f"urn:nir:stato:{L.tipo}:{d or a};{n}"
        s.k["rinvii ambigui o fuori archivio"] += 1
        return f"urn:nir:regione.{s.r}:{'legge' if L else 'regolamento'}:{d or a};{n}"

    def pubblicata(s, u):
        d = s.D.get(u) or (None, None)
        return d[1] or d[0]

    def atto(s, u, tipo, data, num, titolo, pubbl, abr, V, link):
        """V: versioni in ordine, dict(data,certa,arts,leggi=set di urn,nota,fonte,tipo). link: (da,a,azione,origine)"""
        k = s.k
        k["atti"] += 1
        k["abrogati"] += bool(abr)
        k["con piu versioni"] += len(V) > 1
        k["senza testo"] += not any(v["arts"] for v in V)
        s.c.execute(
            "insert into atti values(?,?,?,?,?,?,?,?)",
            (u, tipo, data, num, titolo, pubbl, int(bool(abr)), int(any(v["arts"] for v in V))),
        )
        pr = None
        visti = set()
        for n, v in enumerate(V):
            ar = v["arts"]
            t = v.get("tipo") or ("modifica" if n else "prima versione disponibile")
            k["versioni"] += 1
            k[t] += 1
            s.c.execute(
                "insert into versioni values(?,?,?,?,?,?,?,?)",
                (u, n, v["data"], int(v["certa"]), len(ar), t, v.get("nota"), v.get("fonte")),
            )
            ch = (
                [(x, "aggiunto") for x in ar]
                if pr is None
                else [
                    (x, "aggiunto" if x not in pr else "tolto" if x not in ar else "cambiato")
                    for x in sorted(pr.keys() | ar.keys())
                    if (x in pr) != (x in ar) or norma(pr.get(x)) != norma(ar.get(x))
                ]
            )
            s.c.executemany("insert into testi values(?,?,?,?)", [(u, n, x, ar.get(x)) for x, _ in ch])
            if n:
                s.c.executemany(
                    "insert into diff values(?,?,?,?,?,?)", [(u, n, x, z, pr.get(x), ar.get(x)) for x, z in ch]
                )
                k["passaggi senza differenze"] += not ch
                nu = v["leggi"] - (set() if v.get("ripeti") else visti) - {u}
                k["passaggi con fonte"] += bool(nu)
                k["passaggi"] += 1
                if not nu:
                    s.es.append((u, n, v["data"], len(ch)))
                for q in nu:
                    s.c.execute("insert into collegamenti values(?,?,?,?,?,?,0)", (q, u, v["data"], t, n, "versione"))
            pr = ar
            visti |= v["leggi"]
        s.c.executemany(
            "insert into collegamenti values(?,?,null,?,null,?,0)", sorted({(da, a, az, o) for da, a, az, o in link})
        )

    def fine(s):
        c = s.c
        k = s.k
        q = lambda x: c.execute(x).fetchall()
        k["collegamenti dubbi"] = c.execute(
            "update collegamenti set dubbio=1 where da=a or exists(select 1 from atti x,atti y where x.urn=da and y.urn=a and x.data<y.data)"
        ).rowcount
        c.executescript(
            "create index i1 on testi(urn,n);create index i2 on diff(urn,n);create index i3 on collegamenti(a,n);create index i4 on collegamenti(da);"
        )
        c.commit()
        print("ARCHIVIO", json.dumps(k, indent=0, ensure_ascii=False))
        print(
            "collegamenti",
            q(
                "select origine,count(*),sum(da in (select urn from atti) and a in (select urn from atti)) from collegamenti group by 1"
            ),
            "coppie distinte",
            q("select count(*) from (select distinct da,a from collegamenti)")[0][0],
        )
        print(
            "versioni per tipo e data certa",
            q("select tipo,count(*),sum(data is null),sum(data_certa) from versioni group by 1"),
        )
        print(
            "versioni fuori ordine",
            q("select count(*) from versioni v join versioni w on w.urn=v.urn and w.n=v.n-1 where v.data<w.data")[0][0],
        )
        print(
            "sbalzi (numero articoli)",
            q(
                "select v.urn,v.n,w.articoli,v.articoli,v.nota_del_sito from versioni v join versioni w on w.urn=v.urn and w.n=v.n-1 where v.tipo='modifica' and w.articoli>4 and (v.articoli<w.articoli*0.6 or v.articoli>w.articoli*1.7) limit 15"
            ),
        )
        print("passaggi senza fonte, esempi", s.es[:8])
        print(
            "piu versioni",
            q("select a.titolo,count(*) from versioni join atti a using(urn) group by urn order by 2 desc limit 4"),
        )
        # tenuta: dalle differenze si torna al numero di articoli dichiarato
        T = {}
        b = 0
        cu = None
        K = set()
        for u, n, x, z in c.execute("select urn,n,articolo,testo is null from testi"):
            T.setdefault((u, n), []).append((x, z))
        for u, n, m in q("select urn,n,articoli from versioni order by urn,n"):
            if u != cu:
                K = set()
                cu = u
            for x, z in T.get((u, n), []):
                K.discard(x) if z else K.add(x)
            b += len(K) != m
        print("versioni ricostruite male", b)
        s.incrocio()

    def incrocio(s):
        """la legge indicata come causa nomina davvero la legge modificata? e gli articoli cambiati?"""
        q = s.c.execute
        R = q(
            "select l.a,l.n,l.da from collegamenti l where l.origine='versione' group by l.a,l.n having count(*)=1"
        ).fetchall()
        tot = cit = art = 0
        M = {}
        for a, n, da in R:
            if da not in M:
                M[da] = " ".join(x or "" for x, in q("select testo from testi where urn=? and n=0", (da,)))
            t = M[da]
            m = re.search(r":(\d{4})[^;]*;(\d+)$", a)
            if len(t) < 200 or not m:
                continue
            tot += 1
            c = bool(
                re.search(rf"n\.?\s*{m[2]}\b|\b{m[2]}\s*[/-]\s*(?:{m[1]}|{m[1][2:]})\b|\b{m[2]}\s+del\s+{m[1]}", t)
            )
            cit += c
            ch = [
                re.findall(r"\d+", x[0].split("#")[0])
                for x in q("select articolo from diff where urn=? and n=?", (a, n))
            ]
            ch = [x[0] for x in ch if x]
            art += (
                c
                and bool(ch)
                and sum(bool(re.search(r"(?:articol[oi]|art\.)[^.;]{0,60}\b" + x + r"\b", t, re.I)) for x in ch)
                >= len(ch) * 0.5
            )
        print(
            "verifica incrociata: passaggi con una sola legge",
            tot,
            "la legge nomina la modificata",
            cit,
            "e gli articoli cambiati",
            art,
        )
