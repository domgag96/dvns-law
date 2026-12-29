"""Toscana e Liguria: dalla scheda 'Multivigenza' alle versioni in PDF (campione)."""

import glob
import html
import re
import zipfile

R = {
    "toscana": ("https://raccoltanormativa.consiglio.regione.toscana.it/", "regione.toscana"),
    "liguria": ("https://lrv.regione.liguria.it/liguriass_prod/", "regione.liguria"),
}


def urn_da_zip(d, reg):
    u = set()
    for z in glob.glob(d + "/zip/*.zip"):
        if not zipfile.is_zipfile(z):
            continue
        with zipfile.ZipFile(z) as f:
            for n in f.namelist():
                t = f.read(n)[:6000].decode("utf8", "replace")
                m = re.search(r"urn:nir:" + re.escape(reg) + r":legge:\d{4}-\d\d-\d\d;\d+", t) or re.search(
                    r"/it/legge/" + re.escape(reg) + r"/(\d{4}-\d\d-\d\d)/(\d+)", t
                )
                if m:
                    u.add(
                        m.group(0) if m.group(0).startswith("urn") else f"urn:nir:{reg}:legge:{m.group(1)};{m.group(2)}"
                    )
    return sorted(u)


def link(t):
    """conteggio indipendente dei PDF elencati, per accorgersi di versioni non lette"""
    m = re.search(r"MULTIVIGENZA\s*-", t, re.I)
    return (
        set(html.unescape(x) for x in re.findall(r'href="([^"]*download_doc\.php\?[^"]*)"', t[m.start() :]))
        if m
        else set()
    )


def versioni(t):
    # si parte dal titolo della tabella: il link 'Multivigenza' nella pagina puo' mancare
    m = re.search(r"MULTIVIGENZA\s*-\s*ricostruzione", t)
    s = t[m.start() :] if m else ""
    j = s.find('id="footer')
    s = s[:j] if j > 0 else s
    out = []
    p = lambda x: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip()
    # una versione per riga della tabella (data, nota)
    for r in re.findall(r"<tr\b.*?</tr>", s, re.S):
        m = re.search(r'<a[^>]*href="([^"]*download_doc\.php\?[^"]*)"[^>]*>(.*?)</a>(.*)', r, re.S)
        if m:
            out.append((html.unescape(m.group(1)), p(m.group(2)), p(m.group(3))))
    return out
