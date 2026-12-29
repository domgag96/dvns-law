"""Client minimo dell'API Open Data di Normattiva: novita, catalogo, esportazione multivigente di un atto.

Una richiesta alla volta, con una pausa. Se Normattiva blocca o limita una richiesta si solleva Blocked e non si
insiste: chi chiama deve fermarsi e riprovare al giro dopo.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import re
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

BASE = "https://api.normattiva.it/t/normattiva.api/bff-opendata/v1/api/v1"
USER_AGENT = "aggiornamento-leggi/1.0"
PAGE_SIZE = 5000
NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError)
_TOKEN_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_FILE_RE = re.compile(
    r"([^/]+)_(\d{4})(\d\d)(\d\d)_[^/]+/(\d{4}-\d\d-\d\d)_([^_/]+)_(ORIGINALE|VIGENZA_\d{4}-\d\d-\d\d)_V(\d+)\.xml$")
_WORK_RE = re.compile(r'<FRBRWork>.*?<FRBRuri value="([^"]*)"', re.DOTALL)
_ALIAS_RE = re.compile(r'<FRBRalias\b[^>]*>')
_TITLE_RE = re.compile(r"<docTitle[^>]*>(.*?)</docTitle>", re.DOTALL)


class ApiError(RuntimeError):
    """Risposta inattesa: l'atto o l'elenco non e disponibile in questo giro."""


class Blocked(ApiError):
    """La fonte ha bloccato o limitato le richieste: fermarsi."""


@dataclass(frozen=True, slots=True)
class ActRef:
    codice: str
    gu_date: str
    tipo: str = ""
    data: str = ""
    modified: str = ""  # data dell'ultima modifica dichiarata dalla fonte

    @property
    def key(self) -> tuple[str, str]:
        return self.codice, self.gu_date

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any) -> None:
        return None


def _http(method: str, url: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, bytes]:
    request = urllib.request.Request(url, body, headers, method=method)
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=120) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read()


def _ref(row: dict[str, Any]) -> ActRef:
    try:
        data = date(*(int(row[k]) for k in ("annoProvvedimento", "meseProvvedimento", "giornoProvvedimento"))).isoformat()
    except (KeyError, TypeError, ValueError):
        data = ""
    codice, gu_date = str(row.get("codiceRedazionale") or ""), str(row.get("dataGU") or "")[:10]
    try:
        date.fromisoformat(gu_date)
    except ValueError:
        gu_date = ""
    if not codice or not gu_date:
        raise ApiError(f"riga senza codice o data di Gazzetta: {json.dumps(row, ensure_ascii=False)[:200]}")
    return ActRef(codice, gu_date, str(row.get("denominazioneAtto") or "").strip(), data,
                  str(row.get("dataUltimaModifica") or ""))


class Client:
    def __init__(self, *, pause: float = 2.0, poll: float = 10.0, max_wait: float = 900.0,
                 http: Callable[..., tuple[int, bytes]] = _http, sleep: Callable[[float], None] = time.sleep) -> None:
        self.pause, self.poll, self.max_wait = pause, poll, max_wait
        self._http, self._sleep = http, sleep

    def _call(self, method: str, path: str, body: Any = None) -> tuple[int, bytes]:
        headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
        if body is not None:
            # Content-Type solo con un corpo: su una GET Normattiva rifiuta la richiesta come anomala
            headers["Content-Type"] = "application/json"
        raw = json.dumps(body).encode() if body is not None else None
        for attempt in range(3):
            self._sleep(self.pause * (1 + 4 * attempt))
            try:
                code, data = self._http(method, BASE + path, raw, headers)
            except NETWORK_ERRORS as exc:
                if attempt == 2:
                    raise ApiError(f"{path}: rete non disponibile ({exc})") from exc
                continue
            if code in (401, 403, 429) or b"bloccata dai sistemi" in data[:2000]:
                raise Blocked(f"{path}: richiesta bloccata dalla fonte (HTTP {code})")
            if code >= 500 and attempt < 2:
                continue
            return code, data
        raise AssertionError("irraggiungibile")

    def _search(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        code, data = self._call("POST", path, body)
        try:
            found = json.loads(data)
        except ValueError:
            found = None
        # Un elenco mancante non e un elenco vuoto: scambiarli farebbe perdere novita senza accorgersene
        if code != 200 or not isinstance(found, dict) or not isinstance(found.get("listaAtti"), list):
            raise ApiError(f"{path}: risposta inattesa (HTTP {code}): {data[:200]!r}")
        return found

    def updated(self, start: date, end: date) -> list[ActRef]:
        """Atti che la fonte dichiara modificati fra le due date, comprese."""
        out: dict[tuple[str, str], ActRef] = {}
        while start <= end:
            stop = min(end, start + timedelta(days=29))
            found = self._search("/ricerca/aggiornati", {
                "dataInizioAggiornamento": f"{start}T00:00:00.000Z", "dataFineAggiornamento": f"{stop}T23:59:59.000Z"})
            total = found.get("numeroAttiTrovati")
            if isinstance(total, int) and total != len(found["listaAtti"]):
                raise ApiError(f"elenco degli aggiornati incompleto: {len(found['listaAtti'])} righe su {total}")
            for ref in map(_ref, found["listaAtti"]):
                if ref.key not in out or ref.modified > out[ref.key].modified:
                    out[ref.key] = ref
            start = stop + timedelta(days=1)
        return list(out.values())

    def catalog(self, first_year: int, last_year: int) -> list[ActRef]:
        """Tutti gli atti emanati negli anni indicati, con la data dell'ultima modifica."""
        out: dict[tuple[str, str], ActRef] = {}
        for year in range(first_year, last_year + 1):
            page = fetched = 0
            while True:
                page += 1
                found = self._search("/ricerca/avanzata", {
                    "annoProvvedimento": str(year),
                    "paginazione": {"paginaCorrente": page, "numeroElementiPerPagina": PAGE_SIZE}})
                total = found.get("numeroAttiTrovati")
                if not isinstance(total, int):
                    raise ApiError(f"catalogo {year}: totale mancante")
                fetched += len(found["listaAtti"])
                out.update({r.key: r for r in map(_ref, found["listaAtti"])})
                if fetched >= total:
                    break
                if not found["listaAtti"]:
                    raise ApiError(f"catalogo {year} incompleto: {fetched} righe su {total}")
        return list(out.values())

    def total(self) -> int | None:
        """Atti che la fonte dichiara di avere."""
        found = self._search("/ricerca/avanzata", {"paginazione": {"paginaCorrente": 1, "numeroElementiPerPagina": 1}})
        n = found.get("numeroAttiTrovati")
        return n if isinstance(n, int) else None

    def export(self, ref: ActRef) -> bytes:
        """ZIP con tutte le versioni degli atti dello stesso tipo e giorno: chi chiama sceglie per codice."""
        if not ref.data:
            raise ApiError(f"{ref.codice}: la fonte non indica la data dell'atto")
        params = {"orderType": "vecchio", "dataInizioEmanazione": ref.data, "dataFineEmanazione": ref.data}
        if ref.tipo:
            params["denominazioneAtto"] = ref.tipo
        code, data = self._call("POST", "/ricerca-asincrona/nuova-ricerca", {
            "formato": "AKN", "tipoRicerca": "A", "modalita": "C", "richiestaExport": "M", "parametriRicerca": params})
        m = _TOKEN_RE.search(data.decode(errors="replace"))
        if code not in (200, 202) or not m:
            raise ApiError(f"{ref.codice}: esportazione rifiutata (HTTP {code}): {data[:200]!r}")
        token = m.group(0)
        code, data = self._call("PUT", "/ricerca-asincrona/conferma-ricerca", {"token": token})
        if code != 200:
            raise ApiError(f"{ref.codice}: conferma rifiutata (HTTP {code}): {data[:200]!r}")
        waited = 0.0
        while True:
            self._sleep(self.poll)
            waited += self.poll
            code, data = self._call("GET", f"/ricerca-asincrona/check-status/{token}")
            state = re.search(rb'"stato"\s*:\s*(\d+)', data)
            if code == 303 or (state and state.group(1) == b"3"):
                break
            if code != 200 or not state or state.group(1) not in (b"1", b"2"):
                raise ApiError(f"{ref.codice}: esportazione non riuscita (HTTP {code}): {data[:200]!r}")
            if waited >= self.max_wait:
                raise ApiError(f"{ref.codice}: esportazione non pronta dopo {waited:.0f} secondi")
        code, data = self._call("GET", f"/collections/download/collection-asincrona/{token}")
        if code != 200 or data[:2] != b"PK":
            raise ApiError(f"{ref.codice}: ZIP non scaricato (HTTP {code})")
        return data


def _attr(tag: str, name: str) -> str:
    m = re.search(rf'\b{name}="([^"]*)"', tag)
    return html.unescape(m.group(1)) if m else ""


def unpack(data: bytes, ref: ActRef, corpus: Path) -> list[dict[str, str]]:
    """Scrive in corpus/store le versioni dell'atto e ritorna le righe d'indice, nel formato di nm/versioni.jsonl."""
    store = corpus / "store"
    store.mkdir(parents=True, exist_ok=True)
    rows = []
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        for info in archive.infolist():
            m = _FILE_RE.search("/" + info.filename)
            if not m or (m.group(6), m.group(5)) != ref.key:
                continue
            kind, number = m.group(7), m.group(8)
            raw = archive.read(info)
            text = raw.decode("utf-8", errors="replace")
            work, title = _WORK_RE.search(text), _TITLE_RE.search(text)
            alias = {_attr(t, "name"): _attr(t, "value") for t in reversed(_ALIAS_RE.findall(text))}
            tag = f"{kind}_V{number}"
            path = f"{ref.codice}_{ref.gu_date}_{tag}.xml"
            if not re.fullmatch(r"[\w.\-]+", path):
                raise ApiError(f"nome di file inatteso: {info.filename!r}")
            (store / path).write_bytes(raw)
            rows.append({
                "codice": ref.codice, "tag": tag, "storage_path": path, "sha256": hashlib.sha256(raw).hexdigest(),
                "urn": alias.get("urn:nir", ""), "eli": alias.get("eli", ""), "frbr": work.group(1) if work else "",
                "titolo": html.unescape(re.sub(r"<[^>]+>", "", title.group(1))) if title else "",
                "tipo": ref.tipo or m.group(1).replace("_", " "), "data": "-".join(m.group(2, 3, 4)),
                "gu_date": ref.gu_date,
            })
    except zipfile.BadZipFile as exc:
        raise ApiError(f"{ref.codice}: ZIP danneggiato") from exc
    if not rows:
        raise ApiError(f"{ref.codice}: l'esportazione non contiene l'atto")
    return rows
