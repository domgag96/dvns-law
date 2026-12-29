# Leggi regionali

Questa cartella ricostruisce la storia delle leggi regionali come `versioning/` fa per quelle dello Stato: versioni, modifiche articolo per articolo e collegamenti con le leggi che le hanno introdotte. I testi non sono nel repository.

Ogni Regione pubblica le sue leggi in modo diverso, quindi ha un programma che scarica e uno che costruisce l'archivio. Il risultato ha sempre la stessa forma.

## Stato per Regione

| Regione | Cosa pubblica il sito | Atti | Versioni | Atti con più versioni | Abrogati | Collegamenti |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Umbria | versioni passate | 2.294 | 4.651 | 1.197 | 881 | 2.618 |
| Liguria | versioni passate | 2.198 | 2.744 | 442 | 912 | 3.249 |
| Sardegna | testo aggiornato e note; versioni passate solo per poche leggi | 2.631 | 2.691 | 11 | 99 | 2.937 |
| Basilicata | solo testo aggiornato | 2.318 | 2.318 | 0 | 439 | 2.497 |
| Lazio | solo testo aggiornato | 2.533 | 2.533 | 0 | 980 | 3.721 |
| Campania | solo testo originale | 1.856 | 1.856 | 0 | 147 | 1.712 |
| Toscana | versioni passate | 4.377 | 9.671 | 3.263 | 2.459 | 5.691 |
| Piemonte | versioni passate, tutte con data | 2.521 | 6.602 | 1.954 | 1.535 | 3.990 |
| **Totale** | | **20.728** | **33.066** | **6.867** | **7.452** | **26.415** |

I collegamenti sono coppie distinte di leggi: una ha modificato o abrogato l'altra. Dati scaricati il 27, 28 e 29 dicembre 2026.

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

- **Calabria**: licenza aperta (IODL), scaricamento in corso; il programma che costruisce l'archivio è pronto. `robots.txt` ammette una pagina ogni 30 secondi e solo dalle 6:00 alle 8:45 UTC.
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
python3 -m versioning.regioni.scarica_toscana_storici raw/toscana   # secondo giro: testi storici in PDF
python3 -m versioning.regioni.scarica_piemonte raw/piemonte
python3 -m versioning.regioni.elenco_testo_unico basilicata lazio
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
python3 -m versioning.regioni.archivio_toscana raw/toscana versioning/regioni/elenco_toscana.json toscana.db
python3 -m versioning.regioni.archivio_piemonte raw/piemonte piemonte.db
python3 -m versioning.regioni.archivio_calabria raw/calabria raw/elenchi/calabria.json calabria.db
python3 -m versioning.regioni.unisci --out regioni.sqlite \
  umbria=umbria.db liguria=liguria.db sardegna=sardegna.db basilicata=basilicata.db lazio=lazio.db campania=campania.db \
  toscana=toscana.db piemonte=piemonte.db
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

Le otto Regioni occupano 356,9 MB su Postgres.

## Aggiornamento settimanale

`aggiorna.py` tiene aggiornate le Regioni senza riscaricarle da capo. **È spento**: il workflow `aggiorna-regioni.yml` parte solo a mano.

Quasi nessun sito dice quali leggi ha modificato. Per questo ogni giro riscarica:

- le leggi nuove, che trova negli elenchi del sito;
- le leggi che il sito segnala come cambiate (Sardegna e Basilicata);
- le leggi degli ultimi quattro mesi e quelle citate nei loro testi, perché di solito sono quelle che vengono modificate;
- le leggi rimandate al giro precedente;
- a turno, un tredicesimo dell'archivio: ogni legge viene così ricontrollata almeno ogni tre mesi.

Poi ricostruisce quelle leggi con gli stessi programmi dell'archivio completo e le confronta con il database. Se sono uguali non tocca nulla, altrimenti scrive i cambiamenti in una sola transazione.

- **Basilicata e Lazio** pubblicano solo il testo in vigore. Quando cambia, il testo precedente resta nell'archivio come versione. La data è quella di pubblicazione della legge che lo ha modificato, segnata come non certa.
- **Campania** pubblica solo il testo originale: si aggiungono le leggi nuove e le modifiche che dichiarano.
- Una legge non si pubblica, e si riprova al giro dopo, se la pagina non arriva, se il testo sparisce o se mancano versioni già in archivio.
- Se le leggi da ricontrollare sono più di 1.200, o se cambia più della metà di quelle controllate, il giro si ferma e aspetta una verifica: di solito vuol dire che il sito ha cambiato formato.
- Se il sito rifiuta la connessione (401, 403 o 429) il giro finisce lì.

Ogni giro lascia una riga in `sync_runs` e una per legge in `sync_acts`, leggibili da tutti.

```bash
DATABASE_URL='postgresql://...' python3 -m versioning.regioni.aggiorna umbria
```

È una prova: scarica, confronta e mostra che cosa cambierebbe. Per scrivere si aggiunge `--scrivi`; con `--solo URN` si controlla una sola legge. Oltre a `curl` e poppler serve `pandoc`.

Per accenderlo: caricare l'archivio, creare il secret `DATABASE_URL` nel repository, fare un giro di prova e uno di scrittura a mano, poi togliere il commento a `schedule` nel workflow.

## Limiti

- `links.doubtful` segna i collegamenti in cui la fonte indica una legge più vecchia di quella modificata. Di solito è un errore del sito.
- Le leggi citate possono mancare dall'archivio: `links` e `notes` conservano comunque il riferimento.
- Le leggi senza testo hanno `has_text = false`.
- Non sono testi ufficiali. Fa fede il Bollettino Ufficiale della Regione.
- **Campania**: `repealed` segna solo le leggi che un'altra legge dichiara abrogate per intero, perché il sito non pubblica l'elenco; comprende le abrogazioni con effetto rinviato. Mancano la n. 11 del 1998 e le n. 8, 9 e 10 del 1999, assenti dalla fonte. Le tabelle di bilancio oltre 300.000 caratteri non sono salvate.
- **Toscana**: `elenco_toscana.json` è l'indice del sito con alcune date e indirizzi corretti. 237 atti non hanno il testo: il sito ne pubblica solo il titolo. Due versioni, delle leggi 40/2009 e 68/2011, sono PDF vuoti anche sul sito.
- **Piemonte**: gli allegati che il sito offre solo come file separati compaiono con il titolo e senza contenuto.
- 1.829 atti su 20.728 non hanno il testo: il sito lo omette, lo dà solo in allegato oppure l'atto è abrogato.
- 312 collegamenti su 48.609 sono segnati come dubbi.
