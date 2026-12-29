"""Liguria e Toscana pubblicano l'elenco come albero: tipo di atto, anno, atto."""

import html
import re


def nodo(s, B, i=None, extra=()):
    """[(id, tipo, attributi, testo)] sotto un nodo, None se la pagina non e' arrivata"""
    f = re.sub(r"[^\w-]", "_", i) if i else "radice"
    t = (s.get(f"albero/{f}.xml", B + "ajaxtree/ajaxtree.php" + (f"?id={i}" if i else ""), extra=extra) or b"").decode(
        "utf8", "replace"
    )
    if "<block" not in t:
        return None
    return re.findall(r'<item id="([^"]*)"[^>]*type="(\w+)"[^>]*>\s*<a([^>]*)>(.*?)</a>', t, re.S)


def atto(at, tx):
    """(urn, titolo) se il nodo e' un atto"""
    m = re.search(r'urndoc=([^&"]+)', at)
    ti = re.search(r'title="([^"]*)"', at)
    return (html.unescape(m[1]).strip(), html.unescape(ti[1]) if ti else tx) if m else None


def elenco_anno(s, B, anno, extra=()):
    """({urn: titolo} degli atti di un anno, rami che il sito non ha aperto)"""
    out = {}
    chiusi = []
    pila = nodo(s, B, extra=extra)
    if not pila:
        raise ValueError("elenco non leggibile")
    while pila:
        i, _, at, tx = pila.pop()
        if x := atto(at, tx):
            if re.search(rf":{anno}-", x[0]):
                out[x[0]] = x[1]
        elif not re.fullmatch(r"\s*\d{4}\s*", tx) or int(tx) == anno:
            figli = nodo(s, B, i, extra)
            if figli is None:
                chiusi.append(html.unescape(tx).strip())
            pila += figli or []
    return out, chiusi
