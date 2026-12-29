"""Archivio locale della Liguria: atti, versioni, modifiche con fonte, collegamenti; piu controlli."""

import collections
import glob
import json
import os
import re
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor

from versioning.regioni.archivio import gia_noti
from versioning.regioni.leggi_liguria import C, attuale, passate
from versioning.regioni.pdfart import leggi as pdf
from versioning.regioni.pdfart import norma
from versioning.regioni.rinvii import Generica, fatti, leggi_in, subiti

COD = re.compile(
    r"\s*\b(?:TITOLO|CAPO|SEZIONE|PARTE)\s+[IVXLC\d]+(?:\s*(?:BIS|TER|QUATER))?\b[^a-z]*(?:Artt?\..*\(Omissis\))?\s*$"
)


def pulisci(x):
    for _ in range(4):
        y = COD.sub("", x)
        if y == x:
            break
        x = y
    return x


def uno(k):
    r = {"k": k, "akn": None}
    if os.path.exists(f"{C}/akn/{k}.xml"):
        r["akn"] = attuale(k)
    V = []
    for x in passate(k):
        if x["c_e"] and open(x["file"], "rb").read(4) == b"%PDF":
            x["agg"], x["arts"], x["note"] = pdf(x["file"])
            x["arts"] = {a: pulisci(b) for a, b in x["arts"].items()}
        else:
            x["c_e"] = False
        V.append(x)
    r["v"] = V
    return r


def main(db):
    ks = sorted(os.path.basename(f)[:-5] for f in glob.glob(C + "/atti/*.html"))
    el = {
        re.sub(r"[^\w.-]+", "_", u.split("regione.liguria:")[-1]): (u, z)
        for u, z in json.load(open(C + "/atti.json")).items()
    }
    if os.path.exists(db):
        os.remove(db)
    c = sqlite3.connect(db)
    c.executescript(
        """create table atti(urn text primary key,tipo,data,numero,titolo,pubblicata,abrogato,testo_disponibile); create table versioni(urn,n,data,data_certa,articoli int,tipo,nota_del_sito,fonte_testo,primary key(urn,n)); create table testi(urn,n,articolo,testo); create table diff(urn,n,articolo,azione,prima,dopo); create table collegamenti(da,a,data,tipo,n,origine); create table allegati(urn,data,nota,file);"""
    )
    k = collections.Counter()
    I = {}
    pend = []
    with ProcessPoolExecutor(4) as p:
        R = list(p.map(uno, ks, chunksize=20))
    for r in R:
        u, _ = el[r["k"]]
        m = re.match(r".*regione\.liguria:([\w.]+):(\d{4})-(\d\d)-(\d\d);(\d*)", u)
        r["u"] = u
        r["m"] = m
        if m[5]:
            I.setdefault((m[1] == "legge", int(m[2]), int(m[5])), []).append(
                (u, r["akn"] and r["akn"]["pubblicata"], m[2] + "-" + m[3] + "-" + m[4])
            )

    qui = {r["u"] for r in R}
    for u, L, y, n, d, p in gia_noti():
        if u not in qui:
            I.setdefault((L, y, n), []).append((u, p, d))

    def urn(a, n, d, solo=True):
        s = I.get((*a, n)) or []
        ge = isinstance(a[0], Generica)
        if d:
            s = [x for x in s if x[2] == d] or ([] if ge else s)
        if ge and (a[0].tipo != "legge" or not s):
            return f"urn:nir:stato:{a[0].tipo}:{d or a[1]};{n}"
        if len(s) == 1:
            k["date dei rinvii corrette"] += bool(d) and s[0][2] != d
            return s[0][0]
        k["rinvii ambigui o fuori archivio"] += 1
        return f"urn:nir:regione.liguria:{'legge' if a[0] else 'regolamento'}:{d or a[1]};{n}"

    for r in R:
        u, m, a = r["u"], r["m"], r["akn"]
        k["atti"] += 1
        note = a["note"] if a else []
        arts = a["arts"] if a else {}
        abr = (
            any(
                re.match(
                    r"\W*(?:\d+\W+)?\s*(?:legge |regolamento |l\.r\. )?(?:gi[aà] )?(?:\w+ e )?abrogat[ao]\b", n, re.I
                )
                for n in note[:2]
            )
            and len(a["corpo"]) < 50
            if a
            else False
        )
        abr = abr or any(
            re.match(r"\W*(?:\d+\W+)?\s*(?:legge|regolamento)( regionale)? abrogat", n, re.I) for n in note
        )
        ha = bool(a) and len(a["corpo"]) >= 50 and bool(arts)
        VV = [x for x in r["v"] if x["c_e"] and not x["allegato"] and x["arts"]]
        mx = max((len(x["arts"]) for x in VV), default=0)
        VV = [
            x
            for x in VV
            if not re.match(r"\W*(tabell|document)", x["nota"], re.I)
            and ("testo" in x["nota"].lower() or len(x["arts"]) > mx / 2)
        ]
        for x in r["v"]:
            k["file versioni"] += 1
            if not x["c_e"]:
                k["pdf mancanti o illeggibili"] += 1
            elif x not in VV:
                k["allegati"] += 1
                c.execute(
                    "insert into allegati values(?,?,?,?)", (u, x["data"], x["nota"], os.path.basename(x["file"]))
                )
        for x in VV:
            x["fo"] = {(b, n) for q in x["note"] for _, b, n, _ in subiti(q)}
        for (
            x
        ) in (
            VV
        ):  # data del sito anteriore alla legge che ha prodotto la versione: refuso, si usa la pubblicazione di quella legge
            x["ce"] = 1
            e = leggi_in(x["nota"])
            s = I.get((*e[0][1:3], e[0][3])) if e else None
            if s and x["data"] and x["data"] < s[0][2]:
                k["date del sito impossibili corrette"] += 1
                print("data", u, x["data"], x["nota"], s[0][1:])
                x["nota"] += f" [data sul sito: {x['data']}]"
                x["data"] = s[0][1] or s[0][2]
                x["ce"] = 0
        VV = [x for x in VV if x["data"] or k.update(["versioni senza data"])]
        VV.sort(key=lambda x: (x["data"], len(x["fo"]), len(x["note"])))
        U = []
        for x in VV:  # stesso giorno e stesso testo: una sola
            if (
                U
                and U[-1]["data"] == x["data"]
                and {q: norma(z) for q, z in U[-1]["arts"].items()} == {q: norma(z) for q, z in x["arts"].items()}
            ):
                k["doppioni stesso giorno"] += 1
                continue
            k["stesso giorno testo diverso"] += bool(U) and U[-1]["data"] == x["data"]
            U.append(x)
        Q = [(x["data"], x["ce"], x["arts"], x["fo"], x["nota"], os.path.basename(x["file"])) for x in U]
        fo = {(b, n) for q in note for _, b, n, _ in subiti(q)}
        if ha:
            if not Q:
                Q = [(a["pubblicata"] or f"{m[2]}-{m[3]}-{m[4]}", 0 if fo else 1, arts, fo, "testo attuale", "attuale")]
            elif {q: norma(z) for q, z in Q[-1][2].items()} != {q: norma(z) for q, z in arts.items()}:
                nuove = fo - Q[-1][3]
                ds = sorted(z[1] for b, n in nuove for z in (I.get((*b, n)) or [])[:1] if z[1])
                k["attuale diverso dall ultimo pdf"] += 1
                k["  con legge nuova nelle note"] += bool(ds)
                Q.append((ds[-1] if ds and ds[-1] >= Q[-1][0] else None, 0, arts, fo, "testo attuale", "attuale"))
            else:
                k["attuale uguale all ultimo pdf"] += 1
        k["senza testo sul sito"] += not Q
        k["senza testo e non abrogati"] += not Q and not abr
        k["abrogati"] += abr
        k["con piu versioni"] += len(Q) > 1
        chi = (
            [
                (b, n, d)
                for q in note
                for az, b, n, d in subiti(q)
                if az == "abrogat"
                and re.search(r"(legge|regolamento|^\W*(\d+\W+)?)\s*(regionale )?(gi[aà] )?abrogat", q, re.I)
            ][:1]
            if abr
            else []
        )
        if abr and Q and not ha:
            s = (I.get((*chi[0][0], chi[0][1])) or [(0, 0)])[0] if chi else (0, 0)
            dd = s[1] or None
            Q.append(
                (
                    dd if dd and dd >= Q[-1][0] else None,
                    0,
                    {},
                    Q[-1][3] | {x[:2] for x in chi},
                    "abrogazione",
                    "nessuno",
                )
            )
        pr = None
        prf = set()
        for n, (g, ce, ar, fo_, nota, f) in enumerate(Q):
            k["versioni"] += 1
            tp = (
                ("testo unico disponibile" if not fo_ else "testo aggiornato, passate assenti")
                if len(Q) == 1
                else "prima versione disponibile" if n == 0 else "abrogazione" if f == "nessuno" else "modifica"
            )
            c.execute("insert into versioni values(?,?,?,?,?,?,?,?)", (u, n, g, ce, len(ar), tp, nota, f))
            if pr is None:
                ch = [(x, "aggiunto") for x in ar]
            else:
                ch = [
                    (x, "aggiunto" if x not in pr else "tolto" if x not in ar else "cambiato")
                    for x in sorted(pr.keys() | ar.keys())
                    if (x in pr) != (x in ar) or norma(pr.get(x, "")) != norma(ar.get(x, ""))
                ]
            c.executemany("insert into testi values(?,?,?,?)", [(u, n, x, ar.get(x)) for x, _ in ch])
            if n:
                k[tp] += 1
                c.executemany(
                    "insert into diff values(?,?,?,?,?,?)", [(u, n, x, z, pr.get(x), ar.get(x)) for x, z in ch]
                )
                k["modifiche senza differenze"] += not ch
                e = {((b0, b), q) for _, b0, b, q, _ in leggi_in(nota)}
                nu = fo_ - prf
                k["etichette con legge"] += bool(e)
                k["  la legge e nelle note del testo"] += bool(e) and bool(e & fo_)
                S = e | nu
                k["modifiche con fonte"] += bool(S)
                for b, q in S:
                    c.execute(
                        "insert into collegamenti values(?,?,?,?,?,?)", (urn(b, q, None), u, g, tp, n, "versione")
                    )
            pr = ar
            prf = fo_
        for q in note:
            for az, b, n, d in subiti(q):
                pend.append((urn(b, n, d), u, None, az, None, "nota"))
            for az, b, n, d in fatti(q):
                pend.append((u, urn(b, n, d), None, az, None, "nota della legge che modifica"))
        c.execute(
            "insert into atti values(?,?,?,?,?,?,?,?)",
            (
                u,
                m[1],
                f"{m[2]}-{m[3]}-{m[4]}",
                m[5],
                el[r["k"]][1]["titolo"],
                a and a["pubblicata"],
                int(abr),
                int(bool(Q)),
            ),
        )
    c.executemany("insert into collegamenti values(?,?,?,?,?,?)", sorted(set(pend), key=str))
    # rinvii impossibili (legge che modifica piu' vecchia della modificata, o se stessa): refusi delle note, segnati
    c.execute("alter table collegamenti add column dubbio int default 0")
    k["collegamenti dubbi"] = c.execute(
        "update collegamenti set dubbio=1 where da=a or exists(select 1 from atti x,atti y where x.urn=da and y.urn=a and x.data<y.data)"
    ).rowcount
    c.commit()
    print(json.dumps(k, indent=0, ensure_ascii=False))
    q = lambda s: c.execute(s).fetchall()
    print(
        "collegamenti",
        q(
            "select origine,count(*),count(distinct da),sum(da in (select urn from atti) and a in (select urn from atti)) from collegamenti group by 1"
        ),
        "coppie distinte",
        q("select count(*) from (select distinct da,a from collegamenti)"),
    )
    print(
        "se stessi",
        q("select count(*) from collegamenti where da=a"),
        "data<legge",
        q("select count(*) from collegamenti l join atti a on a.urn=l.da where l.data<a.data"),
        "legge modificante piu vecchia della modificata",
        q("select count(*) from collegamenti l join atti a on a.urn=l.da join atti b on b.urn=l.a where a.data<b.data"),
    )
    print(
        "piu versioni",
        q("select a.titolo,count(*) from versioni join atti a using(urn) group by urn order by 2 desc limit 4"),
    )


if __name__ == "__main__":
    main(sys.argv[1])
