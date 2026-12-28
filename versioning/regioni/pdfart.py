"""Articoli e note da un PDF di Toscana o Liguria (pdftotext -raw)."""

import re
import subprocess

ART = re.compile(
    r"^\s*Art(?:\.|icolo)\s*0*(\d+)\s*((?:bis|ter|quater|quinquies|sexies|septies|octies|novies|decies|undecies|duodecies)?(?:\s*\.?\s*\d+(?=\s*$))?)\b[ .]*(.*)$",
    re.I,
)
SEG = re.compile(r"\s*\(\s*\d+\s*\)\s*")
CAP = re.compile(r"^\s*(?:Capo|Titolo|Sezione|Parte)\s+(?:[IVXLC]+|unic[oa]|\d+)\b", re.I)


def senza_capo(L):
    """toglie dalla fine di un articolo l'intestazione del capo che segue"""
    for i, x in enumerate(L):
        if (
            i
            and CAP.match(x)
            and sum(map(len, L[i:])) < 400
            and not any(re.match(r"\s*(?:\d+[.)]|[a-z]\))\s", y) for y in L[i:])
        ):
            return L[:i]
    return L


def leggi(f, capi=False):
    t = subprocess.run(
        ["pdftotext", "-enc", "UTF-8", "-raw", f, "-"], capture_output=True, encoding="utf8", errors="replace"
    ).stdout
    pag = t.split("\f")
    r = []
    for i, p in enumerate(pag):
        L = p.split("\n")
        if i and L and re.search(r"l\.?\s?r\.?\s*\d+\s*/\s*\d", L[0]):
            L = L[1:]
        r += [x for x in L if not re.match(r"\s*Raccolta Normativa della Reg", x)]
    m = re.search(r"Testo aggiornato al\s*([\d/ ]{8,14})", t)
    agg = re.sub(" ", "", m.group(1)) if m else None
    k = max([i for i, x in enumerate(r) if re.match(r"\s*Note\s*$", x)], default=len(r))
    corpo, nn = r[:k], r[k + 1 :]
    if any(re.match(r"\s*INDICE", x) for x in corpo[:12]):  # salta l'indice: "Art. 01 - Oggetto"
        u = [i for i, x in enumerate(corpo) if re.match(r"\s*Art(?:\.|icolo) *0*1\b(?! *(?:bis|ter))", x)]
        if len(u) > 1:
            corpo = corpo[u[1] :]
    arts = {}
    cur = None
    for x in corpo:
        m = (
            None if re.match(r"\s*art(?:\.|icolo)", x) else ART.match(x)
        )  # minuscolo a inizio riga = rinvio dentro una frase
        if m and (not m.group(3) or m.group(3)[0] in "-(–" or m.group(3)[0].isupper()):
            cur = (m.group(1) + " " + m.group(2).strip().lower()).strip()
            b = cur
            i = 2
            while cur in arts:
                cur = f"{b}#{i}"
                i += 1
            arts[cur] = [m.group(3)]
        elif cur:
            arts[cur].append(x)
    arts = {
        a: re.sub(r"\s+", " ", SEG.sub(" ", " ".join(senza_capo(v) if capi else v))).strip() for a, v in arts.items()
    }
    note = [re.sub(r"\s+", " ", y).strip() for y in re.split(r"\n(?=\(?\d+[.)] )", "\n" + "\n".join(nn)) if y.strip()]
    return agg, arts, note


norma = lambda x: re.sub(r"[\W_]+", "", x.lower())
