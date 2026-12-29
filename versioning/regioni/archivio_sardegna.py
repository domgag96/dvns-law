"""Archivio Sardegna: testo di ogni vigenza pubblicata, note con legge, data di decorrenza e testo precedente.
python3 src/sardegna.py raw/sardegna sardegna.db"""

import collections
import datetime
import glob
import html
import json
import os
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

from versioning.regioni import rinvii
from versioning.regioni.archivio import Archivio
from versioning.regioni.note import MESI

sys.setrecursionlimit(20000)
sp = lambda x: re.sub(r"\s+", " ", x).strip()
piano = lambda x: sp(html.unescape(re.sub(r"<[^>]+>", " ", x)))
ROMA = ZoneInfo("Europe/Rome")
giorno = lambda z: (
    datetime.datetime.fromisoformat(z.replace("Z", "+00:00")).astimezone(ROMA).date().isoformat() if z else None
)
NOTA = re.compile(r"<authorialNote\b[^>]*?(?:/>|>.*?</authorialNote>)", re.S)
DEC = re.compile(r"a decorrere dal(?:l[’\'])?\s*(\d{1,2})[°º]?\s+(" + "|".join(MESI) + r")\s+(\d{4})", re.I)
PREC = re.compile(
    r'(?:testo (?:originario|precedente|previgente)|\bera cos[iì])[^"“«]{0,60}["“«](.+)["”»]\s*\.?\s*$', re.I | re.S
)
TIPO = {"LEGGE_REGIONALE": "legge", "LEGGE_REGIONALE_STATUTARIA": "legge.statutaria"}


def articoli(t):
    """({articolo: testo}, [(articolo, nota)]); le note non fanno parte del testo"""
    A = collections.OrderedDict()
    N = []
    i = t.find("<aknBody")
    corpo = t[i:] if i >= 0 else t
    pez = re.split(r"(?=<article\b)|(?=<attachment\b)", corpo)
    for b in pez:
        all_ = b.startswith("<attachment")
        art = b.startswith("<article")
        if art:
            b = b.split("</article>")[0]
        nn = [piano(x) for x in NOTA.findall(b)]
        s = NOTA.sub("", b)
        if art:
            m = re.search(r"<num\b[^>]*>(.*?)</num>", s, re.S)
            k = piano(m[1]) if m else ""
            k = re.sub(r"^(?:art(?:icolo|\.)?)\s*", "", k, flags=re.I).strip(" .").lower() or "unico"
            s = s[: m.start()] + s[m.end() :] if m else s
        elif all_:
            k = "allegato"
        else:
            if not piano(s) or "aknP" not in s:
                N += [("", x) for x in nn if x]
                continue
            k = "testo"
        # a capo tra commi e lettere, poi spazi puliti
        s = re.sub(r"</(?:paragraph|point|subparagraph|heading|tr|p|aknP)>", "\n", s)
        s = "\n".join(x for x in (sp(html.unescape(re.sub("<[^>]+>", " ", y))) for y in s.split("\n")) if x)
        s = re.sub(r"^(\(?\w{1,3}(?:[ -](?:bis|ter|quater|quinquies))?[.)])\n", r"\1 ", s, flags=re.M)
        if not s and not nn:
            continue
        q = k
        z = 2
        while q in A:
            q = f"{k}#{z}"
            z += 1
        A[q] = s
        N += [(q, x) for x in nn if x]
    return A, N


def articoli_pdf(f):
    """come articoli(), dai PDF: titoli in grassetto, note numerate in fondo a ogni articolo"""
    x = subprocess.run(
        ["pdftohtml", "-xml", "-i", "-stdout", f], capture_output=True, encoding="utf8", errors="replace"
    ).stdout
    P = []
    pt = None
    for pg in x.split("<page ")[1:]:
        for m in re.finditer(r'<text top="(-?\d+)" left="(\d+)"[^>]*>(.*?)</text>', pg, re.S):
            s = piano(m[3]).replace("ﬁ", "fi").replace("ﬂ", "fl").replace("ﬀ", "ff").replace("ﬃ", "ffi")
            if not s:
                continue
            y, b = int(m[1]), bool(re.match(r"\s*<b>", m[3]))
            i = bool(re.match(r"\s*<i>", m[3]))
            # stessa riga, o riga seguente dello stesso capoverso; a cambio pagina il capoverso continua se la frase non e' finita
            tit = r"Art(?:\.|icolo)\s*(?:\d+|unico)(?:\s*(?:bis|ter|quater))?\W*$"
            segue = (
                not re.match(tit, s)
                and P
                and not re.match(tit, P[-1][2])
                and P[-1][:2] == [b, i]
                and ((-3 <= y - pt <= 30) or (y < pt - 3 and not re.search(r"[.;:»)]$", P[-1][2])))
                and not (b and re.match(r"Art", s))
            )
            if segue:
                P[-1][2] = P[-1][2] + " " + s
            else:
                P.append([b, i, s])
            pt = y
    A = collections.OrderedDict()
    N = []
    k = None
    att = 1
    nota = False
    intest = []
    piatto = not any(b and re.match(r"Art", s) for b, _, s in P)
    for b, i, s in P:
        b = b or (
            piatto
            and bool(
                re.match(
                    r"Art(?:\.|icolo)\s*(?:\d+|unico)(?:\s*(?:bis|ter|quater))?\W*$|(?:TITOLO|CAPO|Capo|Titolo) [IVXL]+\b",
                    s,
                )
            )
        )
        m = (
            re.match(
                r"Art(?:\.|icolo)\s*(\d+\s*(?:[-.]?\s*(?:bis|ter|quater|quinquies|sexies|septies|octies|novies|decies))?(?:\.\d+)?|unico)\b\W*(.*)$",
                s,
                re.I,
            )
            if b
            else None
        )
        if b:
            nota = False
        if m:
            k = c = re.sub(r"[\s.-]+", " ", m[1]).strip().lower() if not re.fullmatch(r"\d+\.\d+", m[1]) else m[1]
            z = 2
            while k in A:
                k = f"{c}#{z}"
                z += 1
            A[k] = [m[2]] if m[2] else []
            continue
        n = re.match(r"\((\d+)\)\s*(.+)$", s, re.S)
        if n and not b and (int(n[1]) == att or (nota and int(n[1]) >= att and int(n[1]) <= att + 3)):
            N.append((k or "", n[2], n[1]))
            att = int(n[1]) + 1
            nota = True
            continue
        if nota:
            a, q, z = N[-1]
            N[-1] = (a, q + " " + s, z)
            continue
        if b and re.match(r"(?:Capo|Titolo|Sezione|Parte)\b", s, re.I):
            continue
        if b and k and re.match(r"(?:Tabell|Allegat)", s, re.I):
            k = "allegato"
            A.setdefault(k, [])
        (A[k] if k else intest).append(s)
    if not A and len(intest) > 2:
        A["testo"] = intest[2:]
    nn = {z for _, _, z in N}
    via = lambda s: sp(re.sub(r"\s*\((\d+)\)", lambda m: "" if m[1] in nn else m[0], s))
    return collections.OrderedDict((a, "\n".join(y for y in map(via, L) if y)) for a, L in A.items()), [
        (a, q) for a, q, _ in N if not re.match(r"Pubblicat[ao]", q)
    ]


def con_urn(A):
    """aggiunge a ogni voce dell'elenco data, numero e urn"""
    L = []
    for a in A:
        a["d"] = "%04d-%02d-%02d" % tuple(a["date"])
        a["L"] = a["actType"] in TIPO
        a["n"] = int(re.match(r"\d+", a["number"] or "0")[0]) if re.match(r"\d+", a["number"] or "") else 0
        a["u"] = (
            f"urn:nir:regione.sardegna:{TIPO.get(a['actType'],a['actType'].lower().replace('_','.'))}:{a['d']};{a['number']}"
        )
        L.append(a)
    dup = collections.Counter(a["u"] for a in L)
    visti = collections.Counter()
    for a in L:
        if dup[a["u"]] > 1:
            visti[a["u"]] += 1
            a["u"] += f"~{visti[a['u']]}" if visti[a["u"]] > 1 else ""
    return L


def main(cart, db):
    A = []
    for f in sorted(glob.glob(cart + "/elenco/*.json")):
        A += json.load(open(f))["content"]
    R = Archivio(db, "sardegna")
    R.c.executescript("create table note(urn,articolo,azione,da,decorrenza,testo_precedente,nota)")
    K = R.k
    L = con_urn(A)
    K["urn doppie"] = sum("~" in a["u"] for a in L)
    R.indice(
        [
            (a["u"], a["L"], int(a["d"][:4]), a["n"], a["d"], None)
            for a in L
            if a["actType"] in ("LEGGE_REGIONALE", "REGOLAMENTO_REGIONALE") or a["L"]
        ]
    )
    for a in L:
        vf = f"{cart}/vigenze/{a['id']}.json"
        if not os.path.exists(vf):
            K["atti non ancora scaricati"] += 1
            continue
        W = []
        for x in json.load(open(vf)):
            c = [r["id"] for r in x["revisions"] if r["current"]] or [x["id"]]
            W.append((giorno(x["validFrom"]), not x["validityApproximated"], c[0]))
        W.sort(key=lambda x: x[0] or "")
        V = []
        link = set()
        visto = set()
        for d, ok, i in W or [(None, False, a["id"])]:
            p = f"{cart}/testi/{i}.html"
            pf = f"{cart}/pdf/{i}.pdf"
            if os.path.exists(p):
                ar, nt = articoli(open(p, encoding="utf8").read())
            elif os.path.exists(pf):
                ar, nt = articoli_pdf(pf)
                K["testi letti dal pdf"] += 1
            else:
                K["testi mancanti"] += 1
                ar, nt = {}, []
            K["atti senza articoli letti"] += not ar
            le = set()
            for art, n in nt:
                s = rinvii.subiti(n)
                K["note"] += 1
                m = DEC.search(n)
                dec = f"{m[3]}-{MESI[m[2].lower()]:02d}-{int(m[1]):02d}" if m else None
                pr = PREC.search(n)
                for az, (leg, an), num, dt in s:
                    q = R.urn(leg, an, num, dt)
                    link.add((q, a["u"], az, "nota"))
                    if dec and d and dec == d:
                        le.add(q)
                if (art, n) not in visto:
                    visto.add((art, n))
                    K["note con legge"] += bool(s)
                    K["note con decorrenza"] += bool(dec)
                    K["note con testo precedente"] += bool(pr)
                    for az, (leg, an), num, dt in s[:1] or [(None, (1, 0), 0, None)]:
                        R.c.execute(
                            "insert into note values(?,?,?,?,?,?,?)",
                            (
                                a["u"],
                                art,
                                az,
                                R.urn(leg, an, num, dt) if num else None,
                                dec,
                                sp(pr[1]) if pr else None,
                                n,
                            ),
                        )
            V.append(
                dict(
                    data=d or a["d"], certa=ok, arts=ar, leggi=le, fonte="testo di vigenza" if d else "testo pubblicato"
                )
            )
        R.atto(
            a["u"],
            TIPO.get(a["actType"], a["actType"].lower().replace("_", " ")),
            a["d"],
            a["number"],
            a["title"],
            None,
            a["abrogated"],
            V,
            link,
        )
    R.fine()


if __name__ == "__main__":
    main(*sys.argv[1:3])
