"""Versioni datate di un atto umbro dal file NIR 2.2 multivigente (prova locale)."""

import re
import xml.etree.ElementTree as ET


def loc(e):
    return e.tag.rsplit("}", 1)[-1]


XL = "{http://www.w3.org/1999/xlink}href"


def leggi(path):
    r = ET.parse(path).getroot()
    ev = {e.get("id"): e for e in r.iter() if loc(e) == "evento"}
    rel = {e.get("id"): (loc(e), e.get(XL)) for e in r.iter() if loc(e) in ("originale", "passiva", "attiva")}
    data = lambda i: ev[i].get("data") if i in ev else None

    def vivo(e, g):
        a, b = e.get("iniziovigore"), e.get("finevigore")
        return not ((a and data(a) and data(a) > g) or (b and data(b) and data(b) <= g))

    def testo(e, g, st):
        if loc(e) in ("meta", "ndr"):
            return ""
        if not vivo(e, g):
            return ""
        out = e.text or ""
        for c in e:
            out += testo(c, g, st) + (c.tail or "")
        return out + (" " if loc(e) in ("num", "corpo", "comma", "el", "rubrica", "p", "alinea") else "")

    usate = [e.get(k) for e in r.iter() for k in ("iniziovigore", "finevigore") if e.get(k)]
    mancanti = sorted({u for u in usate if u not in ev})
    base = min(
        [e.get("data") for e in ev.values() if e.get("data")]
        or [
            re.sub("-", "", e.get("norm")) for e in r.iter() if loc(e) in ("pubblicazione", "dataDoc") and e.get("norm")
        ]
        or ["00000000"]
    )
    date = sorted({data(u) for u in usate if data(u)} | {base})
    vers = []
    padri = {c: p for p in r.iter() for c in p}

    def vivi_sopra(e, g):
        e = padri.get(e)
        while e is not None:
            if not vivo(e, g):
                return False
            e = padri.get(e)
        return True

    for g in date:
        arts = {}
        for a in r.iter():
            if loc(a) == "articolo" and vivi_sopra(a, g):
                t = re.sub(r"\s+", " ", testo(a, g, None)).strip()
                if t:
                    arts[a.get("id")] = t
        fonti = [(e.get("tipo"),) + rel.get(e.get("fonte"), ("?", None)) for e in ev.values() if e.get("data") == g]
        vers.append((g, arts, fonti))
    return vers, mancanti, len(ev)


def testata(path):
    r = ET.parse(path).getroot()
    T = lambda n: next((re.sub(r"\s+", " ", "".join(e.itertext())).strip() for e in r.iter() if loc(e) == n), None)
    o = next((e.get(XL) for e in r.iter() if loc(e) == "originale"), None) or next(
        (e.get("valore") for e in r.iter() if loc(e) == "urn" and e.get("valore")), None
    )
    m = re.search(r":(legge|regolamento)[^:]*:(\d{4}-\d\d-\d\d);(\d+)", o or "")
    note = [re.sub(r"\s+", " ", "".join(e.itertext())).strip() for e in r.iter() if loc(e) == "nota"]
    senza = not any(loc(e) == "evento" for e in r.iter())
    return {
        "senza_eventi": senza,
        "note": note,
        "urn": o,
        "tipo": m and m.group(1),
        "data": m and m.group(2),
        "numero": m and m.group(3),
        "titolo": T("titoloDoc"),
    }
