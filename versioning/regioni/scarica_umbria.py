import html
import json
import re
import sys

from versioning.regioni.rete import Sito

s = Sito(sys.argv[1])
B = "https://leggi.alumbria.it/"
atti = []
for a in range(1971, 2027):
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
json.dump(atti, open(sys.argv[1] + "/atti.json", "w"), ensure_ascii=False, indent=0)
print("elenco", len(atti), flush=True)
manca = []
for i, x in enumerate(atti):
    p = "lr" if x["tipo"] == "legge" else "rr"
    nomi = [x["file"]] if x["file"] else [f"{p}{x['anno']}-{x['n']:02d}.xml"]
    ok = any(((s.get("xml/" + n, B + "xml/" + n) or b"").lstrip()[:5] == b"<?xml") for n in nomi)
    if not ok:
        manca.append(x)
    if i % 200 == 0:
        print(i, flush=True)
json.dump(manca, open(sys.argv[1] + "/mancanti.json", "w"), ensure_ascii=False, indent=0)
print("FINE mancanti", len(manca), flush=True)
