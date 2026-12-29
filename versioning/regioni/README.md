# Leggi regionali

Questa cartella ricostruisce la storia delle leggi regionali come `versioning/` fa per quelle dello Stato: versioni, modifiche articolo per articolo e collegamenti con le leggi che le hanno introdotte. I testi non sono nel repository.

Ogni Regione pubblica le sue leggi in modo diverso, quindi ha un programma che scarica e uno che costruisce l'archivio. Il risultato ha sempre la stessa forma.

## Stato per Regione

| Regione | Cosa pubblica il sito | Atti | Versioni | Atti con più versioni | Abrogati | Collegamenti |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Umbria | versioni passate | 2.294 | 4.651 | 1.197 | 881 | 2.618 |
| Liguria | versioni passate | 2.198 | 2.735 | 437 | 912 | 3.251 |
| Sardegna | testo aggiornato e note; versioni passate solo per poche leggi | 2.631 | 2.691 | 11 | 99 | 2.937 |
| Basilicata | solo testo aggiornato | 2.318 | 2.318 | 0 | 439 | 2.482 |
| Lazio | solo testo aggiornato | 2.533 | 2.533 | 0 | 980 | 3.721 |
| Campania | solo testo originale | 1.856 | 1.856 | 0 | 147 | 1.712 |
| **Totale** | | **13.830** | **16.784** | **1.645** | **3.458** | **16.721** |

I collegamenti sono coppie distinte di leggi: una ha modificato o abrogato l'altra. Dati scaricati il 27, 28 e 29 dicembre 2026.

**Toscana e Piemonte**: il codice è pronto, i dati si aggiungono quando lo scaricamento è finito.

- **Versioni passate** vuol dire che il sito pubblica i testi com'erano prima di ogni modifica.
- **Solo testo originale** vuol dire che il sito pubblica la legge com'era quando è uscita, senza le modifiche arrivate dopo. I collegamenti si leggono negli articoli della legge che modifica.
- **Solo testo aggiornato** vuol dire che il sito pubblica un testo per legge. Lì si sa quali leggi l'hanno modificata, ma non com'era prima. Queste versioni hanno `valid_from` vuoto quando la data non si ricava dalla fonte.

### Regioni escluse

Restano fuori le Regioni il cui sito chiede un'autorizzazione o vieta la raccolta automatica, secondo le note legali lette il 28 dicembre 2026:

| Regione | Motivo |
| --- | --- |
| Emilia-Romagna | serve il consenso scritto |
| Puglia | serve l'autorizzazione del Consiglio regionale |
| Provincia di Trento | le note legali vietano la raccolta automatica e i link diretti |
| Lombardia, Molise, Veneto | il sito rifiuta gli accessi automatici |
| Sicilia | `robots.txt` vieta ai programmi la ricerca delle leggi |

Non ancora fatte:

- **Calabria**: licenza aperta (IODL), scaricamento in corso. `robots.txt` ammette una pagina ogni 30 secondi e solo dalle 6:00 alle 8:45 UTC.
- **Abruzzo, Friuli-Venezia Giulia, Marche, Valle d'Aosta**: il 28 dicembre 2026 il sito non era raggiungibile in modo sicuro.
- **Provincia di Bolzano**: il 28 dicembre 2026 il servizio era sospeso.

## Condizioni d'uso

Fonte e condizioni di ogni Regione sono in [`fonti.json`](fonti.json) e finiscono nella tabella `sources`. Chi pubblica i dati deve:

- citare la Regione come fonte;
- per Piemonte e Sardegna, escludere l'uso a scopo di profitto;
- per Liguria, mettere link solo alla pagina iniziale del sito.

## Scaricare

Gli scaricatori fanno una richiesta alla volta, con una pausa, e riprendono da dove si erano fermati. Se il sito risponde 401, 403 o 429 si fermano. Servono `curl` e, per i PDF, `pdftotext` e `pdftohtml` (pacchetto poppler).

```bash
python3 -m versioning.regioni.scarica_umbria raw/umbria
python3 -m versioning.regioni.scarica_liguria raw/liguria
python3 -m versioning.regioni.scarica_sardegna raw/sardegna
python3 -m versioning.regioni.scarica_campania raw/campania
python3 -m versioning.regioni.scarica_calabria raw/calabria raw/elenchi/calabria.json
python3 -m versioning.regioni.scarica_toscana raw/toscana
python3 -m versioning.regioni.scarica_piemonte raw/piemonte
python3 -m versioning.regioni.elenco_normattiva 2 4 8
python3 -m versioning.regioni.scarica_elenco basilicata
python3 -m versioning.regioni.scarica_elenco lazio
```

## Costruire

```bash
python3 -m versioning.regioni.archivio_umbria raw/umbria umbria.db
LIGURIA_DIR=raw/liguria python3 -m versioning.regioni.archivio_liguria liguria.db
python3 -m versioning.regioni.archivio_sardegna raw/sardegna sardegna.db
python3 -m versioning.regioni.archivio_testo_unico basilicata raw/basilicata raw/elenchi/basilicata.json basilicata.db
python3 -m versioning.regioni.archivio_testo_unico lazio raw/lazio raw/elenchi/lazio.json lazio.db
python3 -m versioning.regioni.archivio_campania raw/campania campania.db
python3 -m versioning.regioni.unisci --out regioni.sqlite \
  umbria=umbria.db liguria=liguria.db sardegna=sardegna.db basilicata=basilicata.db lazio=lazio.db campania=campania.db
```

`unisci` ricostruisce ogni versione e si ferma con un errore se il numero di articoli o i cambiamenti non tornano.

## Caricare su Postgres/Supabase

I dati vanno nello schema `law_regional`, separato da `law_versioning`: si caricano, si aggiornano e si tolgono senza toccare le leggi dello Stato.

```bash
python3 -m versioning.regioni.carica_postgres --sqlite regioni.sqlite --check
DATABASE_URL='postgresql://...' python3 -m versioning.regioni.carica_postgres --sqlite regioni.sqlite --apply-migration
```

Tutto avviene in una sola transazione. Se lo schema contiene già dati il programma si ferma; `--replace` li sostituisce. Alla fine confronta le righe e l'impronta di tutti i testi con il file di partenza.

Testo di una legge a una certa versione:

```sql
select * from law_regional.text_at('urn:nir:regione.liguria:legge:...', 0);
```

Le sei Regioni occupano 205,0 MB su Postgres.

## Limiti

- `links.doubtful` segna i collegamenti in cui la fonte indica una legge più vecchia di quella modificata. Di solito è un errore del sito.
- Le leggi citate possono mancare dall'archivio: `links` e `notes` conservano comunque il riferimento.
- Le leggi senza testo hanno `has_text = false`.
- Non sono testi ufficiali. Fa fede il Bollettino Ufficiale della Regione.
- **Campania**: `repealed` segna solo le leggi che un'altra legge dichiara abrogate per intero, perché il sito non pubblica l'elenco; comprende le abrogazioni con effetto rinviato. Mancano la n. 11 del 1998 e le n. 8, 9 e 10 del 1999, assenti dalla fonte. Le tabelle di bilancio oltre 300.000 caratteri non sono salvate.
- 1.597 atti su 13.830 non hanno il testo: il sito lo omette, lo dà solo in allegato oppure l'atto è abrogato.
- 269 collegamenti su 25.423 sono segnati come dubbi.
