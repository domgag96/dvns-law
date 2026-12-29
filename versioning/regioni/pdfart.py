"""Articoli e note da un PDF di Toscana o Liguria (pdftotext -raw)."""

import re
import subprocess

ART = re.compile(
    r"^\s*Art(?:\.|icolo)\s*0*(\d+)\s*((?:bis|ter|quater|quinquies|sexies|septies|octies|novies|decies|undecies|duodecies)?(?:\s*\.?\s*\d+(?=\s*$))?)\b[ .]*(.*)$",
    re.I,
)
UNI = re.compile(r"^\s*A(?:rt|RT)(?:\.|icolo|ICOLO)\s*(?:unico|UNICO|Unico)\b[ .]*(.*)$")
SEG = re.compile(r"\s*\(\s*\d+\s*\)\s*")
CAP = re.compile(r"^\s*(?:Capo|Titolo|Sezione|Parte)\s+(?:[IVXLC]+|unic[oa]|\d+)\b", re.I)
CONTI = re.compile(
    r"\b(?:Cap|Rubr)\.\s*[\dN]|\bcapitolo\s+\d|\bomette\b|\blire\s+\d|\beuro\s+\d|(?-i:(?<![.\w])L\.\s*\d)|€|bilancio di previsione",
    re.I,
)
TITOLETTO = re.compile(
    r"^\s*[CTSP]\w+\s+(?:[IVXLC]+|[uU][nN][iI][cC][oOaA]|\d+)(?:\s*(?:bis|ter|quater))?\s*(?:$|[-–.:]?\s*(?:[-–]\s*)?[A-ZÀ-Ù(])"
)  # non 'capo II del presente titolo' ne' 'Titolo 2 “Spese in conto capitale”'
SOSPESO = re.compile(
    r"(?:[,:“]|\b(?:al|alla|allo|del|della|dello|nel|nella|dal|dalla|di|e|o|il|la|lo|ai|nei|dei))\s*$", re.I
)  # frase non finita: quello che segue e' testo


def senza_capo(L):
    """toglie dalla fine di un articolo l'intestazione del capo che segue"""
    for i, x in enumerate(L):
        if (
            i
            and CAP.match(x)
            and TITOLETTO.match(x)
            and not CONTI.search(" ".join(L[i:]))
            and not SOSPESO.search(L[i - 1])
            and sum(len(re.sub(r"\s", "", y)) for y in L[i:]) < 450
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
        if (
            i
            and L
            and (
                re.search(r"l\.?\s?r\.?\s*\d+\s*/\s*\d", L[0])
                or re.search(r"(?:d\.\s?p\.\s?g\.\s?r\.|regol[a-z ]*)\s*\d[\d ]*(?:/\s?R)?\s*/\s*\d[\d ]*$", L[0])
            )
        ):
            L = L[1:]
        r += [x for x in L if not re.match(r"\s*Raccolta Normativa della Reg", x)]
    m = re.search(r"Testo aggiornato al\s*([\d/ ]{8,14})", t)
    agg = re.sub(" ", "", m.group(1)) if m else None
    k = max([i for i, x in enumerate(r) if re.match(r"\s*(?:Note|NOTE)\s*$", x)], default=len(r))
    corpo, nn = r[:k], r[k + 1 :]
    if any(re.match(r"\s*INDICE", x) for x in corpo[:12]):  # salta l'indice: "Art. 01 - Oggetto"
        u = [i for i, x in enumerate(corpo) if re.match(r"\s*Art(?:\.|icolo) *0*1\b(?! *(?:bis|ter))", x)]
        if len(u) > 1:
            corpo = corpo[u[1] :]
        else:  # indice che parte da un altro articolo: il testo comincia dove la numerazione torna indietro
            mx = 0
            for i, x in enumerate(corpo):
                m = None if re.match(r"\s*art", x) else ART.match(x)
                if m and int(m.group(1)) < mx:
                    corpo = corpo[i:]
                    break
                if m:
                    mx = int(m.group(1))
    arts = {}
    cur = None
    for x in corpo:
        if not arts and (z := UNI.match(x)) and (not z.group(1) or z.group(1)[0] in "-(–" or z.group(1)[0].isupper()):
            cur = "unico"
            arts[cur] = [z.group(1)]
            continue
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
    ultimo = next(reversed(arts), None)
    arts = {
        a: re.sub(r"\s+", " ", SEG.sub(" ", " ".join(senza_capo(v) if capi and a != ultimo else v))).strip()
        for a, v in arts.items()
    }
    note = [re.sub(r"\s+", " ", y).strip() for y in re.split(r"\n(?=\(?\d+[.)] )", "\n" + "\n".join(nn)) if y.strip()]
    return agg, arts, note


norma = lambda x: re.sub(r"[\W_]+", "", x.lower())
