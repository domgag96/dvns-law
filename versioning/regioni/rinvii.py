"""Leggi regionali nominate nelle note: azione, tipo, anno (anche a due cifre), numero, data."""

import re

from versioning.regioni.note import MESI

AZ = re.compile(r"\b(abrogat|sostituit|modificat|inserit|aggiunt|soppress|corrett|introdott|integrat)[oaie]\b", re.I)
ATT = re.compile(
    r"^\W*(?:reca[^.]*\.\s*)?(?:la presente legge |il presente regolamento )?(modifica|modificano|aggiunge|aggiungono|abroga|abrogano|sostituisce|sostituiscono|integra|integrano|inserisce|inseriscono)\b",
    re.I,
)
DE = r"(?:\s*(?:della\s+regione|regionale))?\s*(?:del\s+)?"
LEG = r"\b(?P<t>l\s?\.?\s*r\s?\.?|legg[ei](?:\s+(?:regional[ei]|statutari[ae]|costituzional[ei])\b\.?)*|r\s?\.?\s?r\s?\.?|reg(?:olament[oi]|\.)?(?:\s*reg(?:ional[ei]|i?\.)?)?)"
LU = re.compile(
    LEG + DE + r"(?P<g>\d{1,2})[°º]?\s+(?P<m>" + "|".join(MESI) + r")\s+(?P<a>\d{4})\s*,?\s*n\s?\.?\s*(?P<n>\d+)", re.I
)
CO = re.compile(LEG + DE + r"(?:n\s?\.?\s*)?(?P<n>\d{1,3})\s*(?:[/-]|(?<=\s)del\s)\s*(?P<a>\d{4}|\d\d)(?![\d/])", re.I)


class Generica(int):
    """'legge n. 241 del 1990' senza la parola regionale: vale come legge della Regione solo se e' nel suo elenco, altrimenti e' dello Stato."""

    tipo = "legge"


def specie(c, m):
    """True legge regionale, False regolamento, Generica se non lo dice, None se e' un decreto-legge"""
    x = m["t"].lower()
    if x[0] != "l":
        return False
    if re.search(r"decret[oi][\s-]*$", c[: m.start()], re.I) or re.search(
        r"(?:\bd\s?\.\s?|\bd)$", c[: m.start()], re.I
    ):
        return None
    if (
        not x.startswith("legg")
        or "regional" in x
        or "statutari" in x
        or re.match(r"\W*(?:della\s+regione|regionale)", c[m.end("t") :], re.I)
    ):
        return True
    g = Generica(1)
    g.tipo = "legge.costituzionale" if "costituzional" in x else "legge"
    return g


def leggi_in(c):
    out = []
    for R, ha in ((LU, 1), (CO, 0)):
        for m in R.finditer(c):
            if not ha and len(m["a"]) == 2 and re.search(r"\sdel\s\s*\d\d$", m[0]):
                continue
            L = specie(c, m)
            if L is None:
                continue
            a = int(m["a"])
            a += (1900 if a >= 70 else 2000) if a < 100 else 0
            if ha:
                out.append((m.start(), L, a, int(m["n"]), f"{a}-{MESI[m['m'].lower()]:02d}-{int(m['g']):02d}"))
            elif not any(x[1:4] == (L, a, int(m["n"])) for x in out):
                out.append((m.start(), L, a, int(m["n"]), None))
    return sorted(out, key=lambda x: x[0])


TAGLIO = re.compile(
    r"testo origin|\bera cos[iì]|il testo prec|testo previg|in precedenza|,? vedi (?:anche )?| si veda |[“«]| cos[iì] (?:dispon|recit)|(?:che|quale) ha ",
    re.I,
)
ALTRA = re.compile(
    r"\W*(?:\d+\W+)?\s*(?:La|Il|L)\W+(?:presente\W+)?" + LEG.replace("?P<t>", "?:") + r"\W*(?:\d|del )", re.I
)


def subiti(n):
    """leggi che hanno modificato questo testo: serve 'azione ... da ... legge'; 'ha abrogato la legge X' non conta"""
    if re.match(r"\W*(\d+\W+)?\s*(vedi|cfr|si veda)", n, re.I) or ALTRA.match(n):
        return []
    c = TAGLIO.split(n)[0]
    A = [(m.start(), m.end(), m[1].lower()) for m in AZ.finditer(c)]
    out = []
    for p, L, a, num, d in leggi_in(c):
        q = [z for z in A if z[0] < p]
        if not q:
            continue
        prima = c[q[-1][1] : p]
        if re.search(r"\b(?:la|le|il|i|nella|nel|alla|al)\s*$", prima, re.I) or not re.search(
            r"\b(?:dal|dall|dalla|dalle|dallo|dai|dagli|da|dell(?=['’]\s*art)|con|ai sensi|per effetto|a seguito)\b",
            prima,
            re.I,
        ):
            continue
        out.append((q[-1][2], (L, a), num, d))
    return out


def fatti(n):
    m = ATT.match(n)
    return [(m[1].lower(), (L, a), num, d) for _, L, a, num, d in leggi_in(n[m.end() :])] if m else []
