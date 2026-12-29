"""Estrae da una nota editoriale chi ha modificato cosa: (azione, anno, numero, data)."""

import re

MESI = {
    m: i + 1
    for i, m in enumerate(
        "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split()
    )
}
AZ = re.compile(
    r"\b(abrogat|sostituit|modificat|inserit|aggiunt|soppress|corrett|introdott|integrat|sostitui)\w*", re.I
)
TIPO = r"(?:l\.?\s*r\.?|legge\s+regionale|leggi\s+regionali|reg(?:olamento|\.)?\s*(?:reg(?:ionale|\.)?)?|r\.?\s*r\.?)"
LUNGA = re.compile(
    TIPO + r"\s*(?:del\s+)?(\d{1,2})[°º]?\s+(" + "|".join(MESI) + r")\s+(\d{4})\s*,?\s*n\.?\s*(\d+)", re.I
)
CORTA = re.compile(TIPO + r"\s*(?:n\.?\s*)?(\d+)\s*/\s*(\d{4})", re.I)


def estrai(n):
    n = re.sub(r"\s+", " ", n)
    a = AZ.search(n)
    if not a or re.match(r"\W*(\(\d+\)|\d+\.)?\s*(vedi|cfr)", n, re.I):
        return []
    # solo la prima frase con l'azione: dopo 'testo originario' c'e' il testo citato
    c = re.split(r"testo origin|\bera cos[iì]|il testo prec", n, flags=re.I)[0]
    out = []
    for m in LUNGA.finditer(c):
        out.append(
            (
                a.group(1).lower(),
                int(m.group(3)),
                int(m.group(4)),
                f"{m.group(3)}-{MESI[m.group(2).lower()]:02d}-{int(m.group(1)):02d}",
            )
        )
    for m in CORTA.finditer(c):
        if not any(x[1:3] == (int(m.group(2)), int(m.group(1))) for x in out):
            out.append((a.group(1).lower(), int(m.group(2)), int(m.group(1)), None))
    return out
