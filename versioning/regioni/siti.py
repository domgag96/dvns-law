"""Per ogni Regione: come si trovano le leggi recenti sul suo sito, come si riscarica una legge, come si rilegge."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from versioning.regioni import (
    albero,
    elenco_testo_unico,
    scarica_campania,
    scarica_liguria,
    scarica_piemonte,
    scarica_sardegna,
    scarica_toscana,
    scarica_toscana_storici,
    scarica_umbria,
)
from versioning.regioni.archivio_sardegna import con_urn
from versioning.regioni.rete import Sito

QUI = Path(__file__).parent


class ElencoIllegibile(Exception):
    """Senza un elenco affidabile non si sa che cosa manca: il giro si ferma."""


@dataclass(slots=True)
class Atto:
    """Una riga di law_regional.acts."""

    urn: str
    tipo: str
    data: str | None
    numero: str
    titolo: str
    pubblicata: str | None
    abrogato: bool
    ha_testo: bool

    @property
    def anno(self) -> int:
        return int(re.search(r":(\d{4})[^:]*$", self.urn)[1])


def chiave(urn: str) -> tuple[str, int, str]:
    """(tipo, anno, numero): riconosce la stessa legge anche se il sito ne scrive male la data."""
    m = re.match(r"urn:nir:[^:]+:([^:]+):(\d{4})[^;]*;(.*)$", urn)
    return m[1], int(m[2]), m[3]


class Fonte:
    regione = ""
    pausa = 1.0
    # Il sito pubblica solo il testo in vigore: quando cambia, il testo di prima lo conserviamo noi
    solo_attuale = False
    a_turno = True
    urn_certi = True  # la data e il numero dell'elenco sono quelli della legge
    segnala = False  # recenti() indica anche leggi gia note che il sito ha toccato

    def __init__(self, cart: Path, noti: dict[str, Atto], oggi: date, sito: type[Sito] = Sito):
        self.cart, self.noti, self.oggi = cart, noti, oggi
        self.sito = sito(str(cart), self.pausa)
        self.avvisi: list[str] = []
        # Leggi a cui manca il file di una versione passata: alcuni sul sito non ci sono mai stati
        self.parziali: dict[str, str] = {}

    @property
    def anni(self) -> tuple[int, int]:
        return self.oggi.year - 1, self.oggi.year

    def recenti(self) -> set[str]:
        """urn delle leggi dell'anno in corso e del precedente elencate dal sito"""
        raise NotImplementedError

    def scarica(self, urn: str) -> str:
        """Scarica la legge. Ritorna che cosa manca, o una stringa vuota."""
        raise NotImplementedError

    def mancano(self, urn: str, persi: list[str], passata: Callable[[str], bool]) -> str:
        if persi and all(map(passata, persi)):
            self.parziali[urn] = f"non arrivati: {'; '.join(persi)[:200]}"
            return ""
        return f"non arrivati: {'; '.join(persi)[:200]}" if persi else ""

    def numero(self, a: Atto) -> int | str:
        """Il numero come lo cerca chi rilegge i file"""
        m = re.match(r"\d+", a.numero)
        return int(m[0]) if m else a.numero

    def prepara(self, urns: list[str]) -> None:
        """Scrive l'elenco che serve a chi rilegge i file."""

    def comando(self, db: Path) -> tuple[list[str], dict[str, str]]:
        return [f"archivio_{self.regione}", str(self.cart), str(db)], {}

    def rileggi(self, urns: list[str], noti: Path, db: Path) -> None:
        self.prepara(urns)
        (modulo, *args), env = self.comando(db)
        percorsi = os.pathsep.join(filter(None, [str(QUI.parent.parent), os.environ.get("PYTHONPATH")]))
        r = subprocess.run([sys.executable, "-m", f"versioning.regioni.{modulo}", *args], capture_output=True, text=True,
                           env=os.environ | env | {"ATTI_NOTI": str(noti), "PYTHONPATH": percorsi})
        if r.returncode:
            raise RuntimeError(f"{modulo}: {r.stderr.strip()[-600:]}")


class Umbria(Fonte):
    regione = "umbria"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.voci: dict[str, dict] = {}

    def recenti(self) -> set[str]:
        for anno in self.anni:
            voci = scarica_umbria.elenco_anno(self.sito, anno)
            if not voci and anno != self.oggi.year:
                raise ElencoIllegibile(f"nessuna legge nell'elenco del {anno}")
            for x in voci:
                g = "-".join(reversed(x["data"].split("/"))) if x.get("data") else str(anno)
                self.voci[f"urn:nir:regione.umbria:{x['tipo']}:{g};{x['n']}"] = x
        return set(self.voci)

    def voce(self, urn: str) -> dict:
        if urn not in self.voci:
            a, (tipo, anno, n) = self.noti[urn], chiave(urn)
            self.voci[urn] = {
                "tipo": tipo, "n": int(n), "anno": anno, "titolo": a.titolo,
                "data": "/".join(reversed(a.data.split("-"))) if a.data else None,
                "file": f"lr{anno}-{int(n):02d}.xml" if tipo == "legge" else f"reg{anno}-{int(n):03d}.xml",
            }
        return self.voci[urn]

    def scarica(self, urn: str) -> str:
        return "" if scarica_umbria.scarica_atto(self.sito, self.voce(urn)) else "file della legge non arrivato"

    def prepara(self, urns: list[str]) -> None:
        (self.cart / "atti.json").write_text(json.dumps([self.voce(u) for u in urns]), encoding="utf8")


class Liguria(Fonte):
    regione = "liguria"
    base = scarica_liguria.B

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.titoli = {u: x.titolo for u, x in self.noti.items()}

    def recenti(self) -> set[str]:
        extra = scarica_liguria.biscotti(self.sito, self.base)
        trovate: dict[str, str] = {}
        try:
            for anno in self.anni:
                L, chiusi = albero.elenco_anno(self.sito, self.base, anno, extra)
                self.avvisi += [f"ramo dell'elenco non leggibile: {x}" for x in chiusi if f"non leggibile: {x}" not in
                                " ".join(self.avvisi)]
                if not L and anno != self.oggi.year:
                    raise ElencoIllegibile(f"nessuna legge nell'elenco del {anno}")
                trovate |= L
        except ValueError as e:
            raise ElencoIllegibile(str(e)) from e
        self.titoli = trovate | self.titoli
        return set(trovate)

    def scarica(self, urn: str) -> str:
        return self.mancano(urn, scarica_liguria.scarica_atto(self.sito, urn), lambda x: x.startswith("versione "))

    def prepara(self, urns: list[str]) -> None:
        (self.cart / "atti.json").write_text(json.dumps({u: {"titolo": self.titoli[u]} for u in urns}), encoding="utf8")

    def comando(self, db: Path) -> tuple[list[str], dict[str, str]]:
        return ["archivio_liguria", str(db)], {"LIGURIA_DIR": str(self.cart)}


class Toscana(Liguria):
    regione = "toscana"
    pausa = 2.0
    base = scarica_toscana.B

    def numero(self, a: Atto) -> int | str:
        return int(a.numero) if a.numero.isdigit() else a.numero  # 61/R e un regolamento della Giunta

    def scarica(self, urn: str) -> str:
        _, _, persi = scarica_toscana.scarica_atto(self.sito, urn)
        persi += [f for f, h in scarica_toscana_storici.da_avere(str(self.cart), urn) if not self.sito.get(f, self.base + h)]
        return self.mancano(urn, persi, lambda x: ".pdf" in x)

    def comando(self, db: Path) -> tuple[list[str], dict[str, str]]:
        return ["archivio_toscana", str(self.cart), str(self.cart / "atti.json"), str(db)], {}


class Piemonte(Fonte):
    regione = "piemonte"
    pausa = 4.0

    def recenti(self) -> set[str]:
        out: set[str] = set()
        for anno in self.anni:
            L = scarica_piemonte.elenco(self.sito, anno)
            if not L and anno != self.oggi.year:
                raise ElencoIllegibile(f"nessuna legge nell'elenco del {anno}")
            out |= {u.split("@")[0] for u in L}
        return out

    def scarica(self, urn: str) -> str:
        # Il sito indica le leggi con il solo anno: urn:nir:regione.piemonte:legge:2026;1
        versioni, persi = scarica_piemonte.scarica_atto(self.sito, re.sub(r":(\d{4})-\d\d-\d\d;", r":\1;", urn))
        return f"non arrivati: {'; '.join(persi)[:200]}" if persi else "" if versioni else "scheda senza versioni"


class Sardegna(Fonte):
    regione = "sardegna"
    segnala = True
    pausa = 0.6

    def recenti(self) -> set[str]:
        try:
            self.voci = {x["u"]: x for x in con_urn(scarica_sardegna.elenco(self.sito))}
        except (AssertionError, TypeError, ValueError, KeyError) as e:
            raise ElencoIllegibile(f"elenco incompleto: {e}") from e
        # L'elenco e completo: si vede subito quali leggi sono state abrogate o hanno cambiato titolo
        return {u for u, x in self.voci.items()
                if u not in self.noti or bool(x["abrogated"]) != self.noti[u].abrogato or x["title"] != self.noti[u].titolo}

    def scarica(self, urn: str) -> str:
        if urn not in self.voci:
            return "la legge non e piu nell'elenco del sito"
        _, persi = scarica_sardegna.scarica_atto(self.sito, self.voci[urn])
        return f"non arrivati: {'; '.join(persi)[:200]}" if persi else ""


class TestoUnico(Fonte):
    solo_attuale = True

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.codici: dict[tuple[str, str, str], int] = {}
        for c, x in json.loads((QUI / f"elenco_{self.regione}.json").read_text(encoding="utf8")).items():
            self.registra(tuple(x), int(c))

    def registra(self, atto: tuple, codice: int) -> str:
        self.codici[atto] = codice
        tipo, data, numero = atto
        return f"urn:nir:regione.{self.regione}:{tipo}:{data};{numero}"

    def indirizzo(self, urn: str) -> str | None:
        m = re.match(r"urn:nir:[^:]+:([^:]+):([^;]+);(.*)$", urn)
        c = self.codici.get(m.groups())
        return self.pagina.format(c) if c is not None else None

    def scarica(self, urn: str) -> str:
        w = self.indirizzo(urn)
        if not w:
            return "indirizzo sul sito sconosciuto"
        k = re.sub(r"\W+", "_", re.sub(r"^https?://[^/?]+/?", "", w))[-90:]
        return "" if self.sito.get(f"leggi/{k}.html", re.sub(r"(\.it)\?", r"\1/?", w)) else "pagina non arrivata"

    def prepara(self, urns: list[str]) -> None:
        voci = {}
        for u in urns:
            m = re.match(r"urn:nir:[^:]+:([^:]+):([^;]+);(.*)$", u)
            voci[self.indirizzo(u)] = elenco_testo_unico.voce(self.regione, *m.groups())
        (self.cart / "elenco.json").write_text(json.dumps(voci), encoding="utf8")

    def comando(self, db: Path) -> tuple[list[str], dict[str, str]]:
        return ["archivio_testo_unico", self.regione, str(self.cart), str(self.cart / "elenco.json"), str(db)], {}


class Basilicata(TestoUnico):
    regione = "basilicata"
    segnala = True
    pagina = elenco_testo_unico.BASILICATA + "?codice={}"

    def recenti(self) -> set[str]:
        try:
            _, nuovi, problemi = elenco_testo_unico.basilicata(self.sito)
        except ValueError as e:
            raise ElencoIllegibile(str(e)) from e
        self.avvisi += problemi
        # Una legge aggiornata viene ripubblicata con un codice nuovo: vale come legge da ricontrollare
        # La testata a volte sbaglia il giorno: se anno e numero sono di una legge nota, vale la data che abbiamo
        note = {chiave(u): u for u in self.noti}
        out = set()
        for c, x in sorted(nuovi.items()):
            nota = note.get((x[0], int(x[1][:4]), x[2]))
            out.add(self.registra((x[0], self.noti[nota].data, x[2]) if nota else x, c))
        return out


class Lazio(TestoUnico):
    regione = "lazio"
    pagina = "https://www.consiglio.regione.lazio.it?vw=leggiregionalidettaglio&id={}&sv=vigente"

    def recenti(self) -> set[str]:
        out = set()
        for anno in self.anni:
            try:
                L = elenco_testo_unico.lazio_anno(self.sito, anno)
            except (ValueError, KeyError) as e:
                raise ElencoIllegibile(str(e)) from e
            if not L and anno != self.oggi.year:
                raise ElencoIllegibile(f"nessuna legge nell'elenco del {anno}")
            out |= {self.registra(x, c) for c, x in L.items()}
        return out


class Campania(Fonte):
    """Il sito ha solo i testi originali: si guardano le leggi nuove, le vecchie non cambiano piu."""

    regione = "campania"
    pausa = 10.0
    solo_attuale = True
    a_turno = False
    urn_certi = False  # l'elenco a volte porta la data del Bollettino: vale quella scritta nel testo
    giorni = 120

    def __init__(self, cart: Path, *a, **k):
        super().__init__(cart / "sito", *a, **k)
        self.voci: dict[str, tuple] = {}

    def recenti(self) -> set[str]:
        dal = self.oggi - timedelta(days=self.giorni)
        for p in range(12):
            b = self.sito.get(f"elenco/{p}.html", f"{scarica_campania.E}?page={p}" if p else scarica_campania.E)
            V = scarica_campania.voci(b.decode("utf8", "replace")) if b else []
            if not V:
                raise ElencoIllegibile(f"pagina {p} dell'elenco vuota")
            giorni = [datetime.strptime(v[1], "%d/%m/%Y").date() for v in V]
            for v, g in zip(V, giorni):
                errata = re.match(r"\W*(?:errata corrige|rettifica della giunta|avviso di rettifica)", v[3], re.I)
                n = re.search(r"\d+", v[2]) or re.search(r"n\.\s*(\d+)", v[3])
                if g >= dal and n and not errata:
                    tipo = "regolamento" if re.match(r"\W*regolament[oi]\b", v[3], re.I) else "legge"
                    self.voci[f"urn:nir:regione.campania:{tipo}:{g};{int(re.search(r'\d+', n[0])[0])}"] = v
            if max(giorni) < dal:
                break
        return set(self.voci)

    def scarica(self, urn: str) -> str:
        if urn not in self.voci:
            return "la legge non e fra le recenti del sito"
        return "" if scarica_campania.scarica_atto(self.sito, self.voci[urn][0]) else "documento non arrivato"

    def prepara(self, urns: list[str]) -> None:
        (self.cart / "elenco.json").write_text(json.dumps([self.voci[u] for u in urns]), encoding="utf8")

    def comando(self, db: Path) -> tuple[list[str], dict[str, str]]:
        return ["archivio_campania", str(self.cart.parent), str(db)], {}


FONTI = {f.regione: f for f in (Umbria, Liguria, Toscana, Piemonte, Sardegna, Basilicata, Lazio, Campania)}
