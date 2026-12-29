"""Archivio locale dell'Umbria: atti, versioni, modifiche con fonte, collegamenti; piu controlli."""

import collections
import datetime
import glob
import json
import os
import re
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor

from versioning.regioni import leggi_umbria as umbria
from versioning.regioni.archivio import gia_noti
from versioning.regioni.note import estrai


def uno(f):
    try:
        return f, umbria.leggi(f), umbria.testata(f), None
    except Exception as e:
        return f, None, None, repr(e)[:200]


def elenco(cart):
    E = {}
    for x in json.load(open(cart + "/atti.json")):
        f = x["file"] or f"{'lr' if x['tipo']=='legge' else 'rr'}{x['anno']}-{x['n']:02d}.xml"
        d = x.get("data")
        d = "-".join(reversed(d.split("/"))) if d else None
        E.setdefault(f, (x["tipo"], x["n"], d, x["anno"], x.get("titolo")))
    return E


def main(cart, db):
    E = elenco(cart)
    fs = sorted(glob.glob(cart + "/xml/*.xml"))
    if os.path.exists(db):
        os.remove(db)
    c = sqlite3.connect(db)
    c.executescript(
        """create table atti(urn text primary key,tipo,data,numero,titolo,file,abrogato); create table versioni(urn,n,data,articoli int,tipo,primary key(urn,n)); create table testi(urn,n,articolo,testo); create table diff(urn,n,articolo,azione,prima,dopo); create table collegamenti(da,a,data,tipo,n);"""
    )
    k = collections.Counter()
    err = []
    diversi = []
    oggi = f"{datetime.date.today():%Y%m%d}"
    with ProcessPoolExecutor(4) as p:
        for f, r, h, e in p.map(uno, fs, chunksize=8):
            if e:
                err.append((f, e))
                k["illeggibili"] += 1
                continue
            v, manc, _ = r
            u = h["urn"] or ""
            k["atti"] += 1
            tp0, nu0, dt0, an0, ti0 = E[os.path.basename(f)]
            if not (
                h["tipo"] == tp0
                and h["numero"]
                and int(h["numero"]) == nu0
                and (h["data"] == dt0 if dt0 else (h["data"] or "")[:4] == str(an0))
            ):
                k["identita corretta con elenco"] += 1
                dd = dt0 or (h["data"] if (h["data"] or "")[:4] == str(an0) else str(an0))
                diversi.append((os.path.basename(f), u, dt0, nu0))
                u = f"urn:nir:regione.umbria:{tp0}:{dd};{nu0}"
                h.update(tipo=tp0, data=dd, numero=str(nu0))
            u = re.sub(r":(legge|regolamento)[^:]*:", lambda m: ":" + m.group(1) + ":", u, 1)
            if not u.startswith("urn:nir:regione.umbria:"):
                k["urn senza regione corrette"] += 1
                u = re.sub(r"^urn:nir:[^:]*:", "urn:nir:regione.umbria:", u)
            h["titolo"] = h["titolo"] or ti0
            k["con id ignoti"] += bool(manc)
            if c.execute("select 1 from atti where urn=?", (u,)).fetchone():
                k["doppi"] += 1
                err.append((f, "doppio " + u))
                continue
            pr = None
            abr = 0
            if h["senza_eventi"]:
                k["senza eventi datati"] += 1
                L = {
                    (az, q)
                    for q in h["note"]
                    for az, *q in [(x[0], x[3]) + (x[2],) for x in estrai(q)]
                    for q in [tuple(q)]
                    if q[0]
                }
                for az, (dd, nu) in L:
                    c.execute(
                        "insert into collegamenti values(?,?,?,?,?)",
                        (f"urn:nir:regione.umbria:legge:{dd};{nu}", u, None, "nota: " + az, None),
                    )
                    k["collegamenti da nota"] += 1
            for n, (g, a, fo) in enumerate(v):
                k["versioni"] += 1
                k["future"] += g > oggi
                tp = (
                    "originale"
                    if n == 0
                    else "abrogazione" if any("abrog" in (x[0] or "") for x in fo) and not a else "modifica"
                )
                abr = tp == "abrogazione"
                c.execute("insert into versioni values(?,?,?,?,?)", (u, n, g, len(a), tp))
                ch = [
                    (x, "aggiunto" if x not in (pr or {}) else "tolto" if x not in a else "cambiato")
                    for x in (a.keys() if pr is None else [y for y in pr.keys() | a.keys() if pr.get(y) != a.get(y)])
                ]
                c.executemany("insert into testi values(?,?,?,?)", [(u, n, x, a.get(x)) for x, _ in ch])
                if n:
                    k[tp] += 1
                    k[tp + " con fonte"] += any(x[2] for x in fo)
                    k[tp + " senza differenze"] += not ch
                    c.executemany(
                        "insert into diff values(?,?,?,?,?,?)", [(u, n, x, z, pr.get(x), a.get(x)) for x, z in ch]
                    )
                    for t, _, s in fo:
                        if s and t != "entrata in vigore":
                            c.execute("insert into collegamenti values(?,?,?,?,?)", (s, u, g, t, n))
                pr = a
            c.execute(
                "insert into atti values(?,?,?,?,?,?,?)",
                (u, h["tipo"], h["data"], h["numero"], h["titolo"], os.path.basename(f), int(abr)),
            )
    # aggancio per tipo+anno+numero quando la data nel riferimento e' sbagliata
    I = collections.defaultdict(set)
    c.execute("create temp table presenti as select urn from atti")
    c.executemany("insert into presenti values(?)", [x[:1] for x in gia_noti()])
    for (u,) in c.execute("select distinct urn from presenti"):
        m = re.match(r"(.*:(?:legge|regolamento)):(\d{4})[^;]*;(\d+)$", u)
        m and I[m.groups()].add(u)
    for (d,) in c.execute("select distinct da from collegamenti where da not in (select urn from presenti)").fetchall():
        m = re.match(r"(.*:(?:legge|regolamento))[^:]*:(\d{4})[^;]*;0*(\d+)", d)
        s = I.get(m.groups()) if m else None
        if s and len(s) == 1:
            k["riferimenti con data corretta"] += c.execute(
                "update collegamenti set da=? where da=?", (next(iter(s)), d)
            ).rowcount
    # refuso del file: autorita di un'altra regione ma legge umbra con stessa data e numero
    c.execute(
        "delete from collegamenti where da not glob '*;[0-9]*'"
    )  # la fonte scrive ';abrogazione' al posto del numero
    for (d,) in c.execute(
        "select distinct da from collegamenti where da like 'urn:nir:%' and da not like 'urn:nir:regione.umbria:%' and da not like 'urn:nir:stato:%'"
    ).fetchall():
        q = re.sub(r"^urn:nir:[^:]*:", "urn:nir:regione.umbria:", d)
        if c.execute("select 1 from presenti where urn=?", (q,)).fetchone():
            k["rinvii con regione corretta"] += c.execute("update collegamenti set da=? where da=?", (q, d)).rowcount
    c.commit()
    print("identita", len(diversi), diversi[:12])
    print(json.dumps(k, indent=0, ensure_ascii=False))
    print("errori", len(err), err[:8])
    print(
        "collegamenti",
        c.execute("select count(*),count(distinct da) from collegamenti").fetchone(),
        "con legge di origine in archivio",
        c.execute("select count(*) from collegamenti where da in (select urn from atti)").fetchone(),
    )
    print(
        "senza fonte",
        c.execute(
            "select count(*) from versioni v where n>0 and not exists(select 1 from collegamenti l where l.a=v.urn and l.n=v.n)"
        ).fetchone(),
    )
    print(
        "piu modificate",
        c.execute(
            "select a.titolo,a.data,count(*) from versioni v join atti a using(urn) group by urn order by 3 desc limit 5"
        ).fetchall(),
    )
    print(
        "data<origine",
        c.execute(
            "select count(*) from collegamenti where substr(replace(da,'-',''),instr(replace(da,'-',''),':legge:')+7,8)>data and da like '%:legge:%'"
        ).fetchone(),
    )


if __name__ == "__main__":
    main(*sys.argv[1:3])
