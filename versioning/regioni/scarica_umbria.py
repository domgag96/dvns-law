"""Umbria: elenco di leggi e regolamenti anno per anno, poi il file XML di ogni atto."""

import datetime
import html
import json
import re
import sys

from versioning.regioni.rete import Sito

B = "https://leggi.alumbria.it/"


def elenco_anno(s, a):
    atti = []
    b = s.get(f"elenchi/lr{a}.html", B + "leggi_02.php", {"anno": a, "nLegge": "", "materia": "0"}) or b""
    for r in re.findall(r"<tr>(.*?)</tr>", b.decode("utf8", "replace"), re.S):
        td = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
        if len(td) >= 3 and re.match(r"\s*\d+", td[0]):
            h = re.findall(r'href=["\']?([^ >"\']+)', r)
            n = int(re.match(r"\s*(\d+)", td[0]).group(1))
            m = [x for x in h if ".xml" in x]
            atti.append(
                {
                    "tipo": "legge",
                    "n": n,
                    "data": td[1].strip(),
                    "titolo": html.unescape(re.sub(r"<[^>]+>|Visualizza", "", td[2])).strip(),
                    "anno": a,
                    "file": re.search(r"([^/=]+\.xml)", m[0]).group(1) if m else None,
                }
            )
    b = s.get(f"elenchi/rr{a}.html", B + "reg_02.php", {"anno": a}) or b""
    for f, n in re.findall(r'file=([^"\'>&]+\.xml)["\']?>\s*Regolamento\s+(\d+)/', b.decode("utf8", "replace")):
        atti.append({"tipo": "regolamento", "n": int(n), "anno": a, "file": f})
    return atti


def scarica_atto(s, x):
    n = x["file"] or f"{'lr' if x['tipo'] == 'legge' else 'rr'}{x['anno']}-{x['n']:02d}.xml"
    return (s.get("xml/" + n, B + "xml/" + n) or b"").lstrip()[:5] == b"<?xml"


def main(cart):
    s = Sito(cart)
    atti = [x for a in range(1971, datetime.date.today().year + 1) for x in elenco_anno(s, a)]
    json.dump(atti, open(cart + "/atti.json", "w"), ensure_ascii=False, indent=0)
    print("elenco", len(atti), flush=True)
    manca = []
    for i, x in enumerate(atti):
        if not scarica_atto(s, x):
            manca.append(x)
        if i % 200 == 0:
            print(i, flush=True)
    json.dump(manca, open(cart + "/mancanti.json", "w"), ensure_ascii=False, indent=0)
    print("FINE mancanti", len(manca), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
