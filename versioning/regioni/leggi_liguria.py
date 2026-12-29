"""Liguria: testo attuale (Akoma Ntoso), versioni passate (PDF), note con le leggi che hanno modificato."""

import hashlib
import os
import re
import xml.etree.ElementTree as ET

from versioning.regioni.multivigenza import versioni

C = os.environ.get("LIGURIA_DIR", "raw/liguria")
N = "{http://www.akomantoso.org/2.0}"
idd = lambda h: hashlib.sha256(h.encode()).hexdigest()[:12]
sp = lambda x: re.sub(r"\s+", " ", x or "").strip()


def testo(e):
    if e.tag in (N + "noteRef", N + "note"):
        return ""
    r = e.text or ""
    for c in e:
        r += testo(c) + (c.tail or "")
    return r + (" " if e.tag in (N + "p", N + "num", N + "heading", N + "td", N + "content") else "")


def chiave(n):
    m = re.match(
        r"\s*\(?\s*Art(?:\.|icolo)?\s*0*(\d+)\s*\.?\s*((?:bis|ter|quater|quinquies|sexies|septies|octies|novies|decies|undecies|duodecies)?(?:\s*\.?\s*\d+)?)",
        n,
        re.I,
    )
    return (m.group(1) + " " + m.group(2).strip().lower()).strip() if m else sp(n) or "?"


def attuale(k):
    r = ET.parse(f"{C}/akn/{k}.xml").getroot()
    arts = {}
    pub = r.find(f".//{N}publication")
    ti = r.find(f".//{N}docTitle")
    for a in r.iter(N + "article"):
        num = a.find(N + "num")
        c = b = chiave(testo(num) if num is not None else "")
        i = 2
        while c in arts:
            c = f"{b}#{i}"
            i += 1
        arts[c] = sp(" ".join(testo(x) for x in a if x.tag != N + "num"))
    note = [sp("".join(n.itertext())) for n in r.iter(N + "note")]
    corpo = sp(" ".join(testo(b) for b in r.iter(N + "body")))
    return {
        "pubblicata": pub.get("date") if pub is not None else None,
        "titolo": sp(testo(ti)) if ti is not None else None,
        "arts": arts,
        "note": note,
        "corpo": corpo,
    }


def passate(k):
    t = open(f"{C}/atti/{k}.html", errors="replace").read()
    out = []
    for h, d, n in versioni(t):
        f = f"{C}/pdf/{k}__{idd(h)}.pdf"
        m = re.match(r"(\d\d)-(\d\d)-(\d{4})", d)
        out.append(
            {
                "data": f"{m[3]}-{m[2]}-{m[1]}" if m else None,
                "nota": n,
                "url": h,
                "file": f,
                "c_e": os.path.exists(f),
                "allegato": bool(re.match(r"\s*alleg", n, re.I)),
            }
        )
    return out
