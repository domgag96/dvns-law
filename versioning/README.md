# Versioning e diff normativo

Pipeline locale per costruire una cronologia di commit stile GitHub, diff parola per parola e indice inverso degli atti modificanti a partire dagli XML Akoma Ntoso 3.0 di Normattiva, pronta per il caricamento su Postgres/Supabase.

Le leggi regionali hanno programmi e schema propri: vedi [`regioni/README.md`](regioni/README.md).

## Architettura

La cartella contiene tre blocchi modulari:

1. **Estrazione Akoma Ntoso (`extract_akn.py`)**:
   - Legge i file `.xml` e `.xml.gz` (inclusi eventuali XML codificati in base64 dentro archivi gzip).
   - Estrae la gerarchia normativa (`division` per Parti, Titoli e Capi, `article`, `paragraph`, `point`) dal `<body>`. Le strutture citate (`quotedStructure`, `mod`, `quotedText`, `embeddedStructure`) restano nel testo del nodo che le contiene, senza diventare nodi.
   - Supporta gli allegati codicistici (`<attachments><attachment><doc>`), indispensabili per i codici approvati come allegato (es. Codice Penale e Codice Civile), separando le note editoriali `AGGIORNAMENTO (N)` dal testo normativo.
   - Estrae i metadati di ciclo di vita (`<lifecycle>/<eventRef>`), i riferimenti passivi (`<passiveRef>`) e le modifiche testuali (`<passiveModifications>/<textualMod>`), risolvendo gli identificativi in URN canoniche, etichette leggibili e codici redazionali.
   - Deduplica le versioni dell'indice `nm/versioni.jsonl` per percorso e per `sha256` uguale alla versione precedente (un ritorno a un testo gia visto resta), ordinandole in senso cronologico (`ORIGINALE` seguito dalle `VIGENZA_YYYY-MM-DD`) in un singolo passaggio O(N).

2. **Motore commit, diff e indice inverso (`diff_engine.py`)**:
   - Archiviazione **content-addressed**: ogni nodo e identificato da `sha256(node_type|num|heading|text)`, cosi i nodi invariati tra centinaia di versioni occupano una sola riga in `law_nodes`.
   - Diff strutturale (`added`, `modified`, `removed`) tra versioni consecutive e **diff parola per parola** deterministico in formato compatto `[["eq"|"del"|"ins", "..."]]`.
   - Collegamento dei commit agli atti modificanti (`law_commit_sources`) tramite delta degli `<eventRef>`, incrocio con la data di vigenza e `<textualMod>`, con generazione automatica dell'**indice inverso** ("cosa ha modificato l'atto X").

3. **Migrazione SQL Postgres (`migrations/0001_law_versioning.sql`) e pipeline parallela (`pipeline.py`)**:
   - Schema dedicato `law_versioning` idempotente compatibile con Postgres 15+ e Supabase con 7 tabelle: `law_acts`, `law_versions`, `law_nodes`, `law_current_nodes`, `law_commits`, `law_node_diffs` e `law_commit_sources`.
   - `law_current_nodes` salva solo l'albero della versione piu recente (corrente) di ciascun atto: le vigenze storiche restano ricostruibili dai diff, tagliando oltre il 90% dello spazio su database.
   - Esecuzione parallela multi-core (`--workers`) con singolo writer SQLite in modalita WAL, transazioni atomiche per atto, checkpoint/resume automatico (`pipeline_progress`), log strutturato degli errori (`pipeline_errors`) e salvaguardia spazio disco (`--min-free-gb`).
   - Suite di verifica integrita integrata (`--verify`) che controlla `integrity_check`, `foreign_key_check`, copertura atti, integrita delle catene `parent_commit_id`, coerenza di `law_current_nodes`, assenza di diff `modified` no-op e assenza di `law_nodes` orfani.

## Marcatori editoriali ((...))

Normattiva racchiude tra doppie parentesi `((...))` i brani aggiornati nella vigenza corrente e le sposta a ogni modifica successiva. Non fanno parte del testo di legge: `strip_editorial_markers` in `extract_akn.py` le rimuove dal testo e dalla rubrica di ogni nodo in fase di estrazione (anche se spaiate ai margini di un nodo spezzato) e normalizza gli spazi residui. Le parentesi singole come `(a)`, `(1)` o `(omissis)` restano invariate. Cosi `node_hash`, `law_node_diffs` e `word_diff` sono calcolati sul testo pulito: un semplice spostamento dei marcatori non genera diff, e una vigenza senza altri cambiamenti diventa un commit `metadata_only`.

## Correzioni dopo l'audit del 22/12/2026

Le correzioni cambiano hash e diff: il DB va **rigenerato da zero** (`--reset` o nuovo file). Un DB con lo schema precedente viene rifiutato all'avvio.

- **Normalizzazione sempre applicata** (anche ai testi senza `((...))`) a numero, rubrica e testo; l'hash del nodo ignora gli spazi, quindi le differenze di sola spaziatura non generano diff.
- **Note escluse dal testo**: `authorialNote`, `noteRef`, rimandi a nota in coda al nodo (`civico. ((24))`, `moglie. 355`), blocchi `AGGIORNAMENTO (N)` su piu paragrafi negli allegati, "Note all'art. N:".
- **Testo non piu perso**: lettere figlie dirette dell'articolo, atti senza `<article>` (nodo `body_text`), paragrafi annidati e strutture citate negli allegati.
- **XML**: parser rigoroso prima, `recover` solo come fallback segnalato (`law_versions.recovered`, warning in `pipeline_errors`); pagine HTML e radici non Akoma Ntoso sono errori, non atti vuoti.
- **Stato dell'atto** in `law_acts.parse_status`: `ok`, `partial`, `stale_current` (ultima versione illeggibile: il testo corrente NON e quello vigente), `unparsed` (atto mantenuto con i soli metadati).
- **Diff**: variazioni di num/rubrica in `meta_diff`; confronto che ignora gli spazi; pulizia semantica; abrogazioni integrali come blocco unico con `change_type = 'repealed'` e `commit_type = 'repeal'`.
- **Date**: le date degli eventi Normattiva sono la pubblicazione in Gazzetta, non l'entrata in vigore. `effective_date` e quindi la vigenza della versione; solo per le fotografie alla data del download (`_V0`) si usa la Gazzetta. `date_precision` dice alla UI cosa scrivere: `vigenza` = "in vigore dal", `gazzetta` = "pubblicata il", `snapshot` = "entro il".
- **Abrogazioni parziali**: "PERIODO ABROGATO DAL ..." in fondo a un comma e una modifica, non l'abrogazione del comma.
- **Codici riusati**: lo stesso codice redazionale puo indicare due atti (`071U0323`: R.D. del 1871 e D.P.R. del 1971; `043U0001`: due R.D. del 1943). Righe con date di Gazzetta diverse restano insieme solo se data e numero dell'atto coincidono. L'atto piu recente tiene il codice, l'altro diventa `071U0323~1871`, o `043U0001~1943-01-22` se l'anno non basta. `--verify` conta in `wrong_act_in_file` i file che contengono un atto diverso da quello dell'indice.
- **Atti abrogati**: `law_acts.repealed_by` vale `testo` se lo dice l'ultima versione, `elenco` se lo dice l'elenco passato con `--repealed-list` (JSONL con `codice` e `gu_date`). Nel secondo caso il testo salvato puo essere quello di prima dell'abrogazione.
- **Versioni future**: Normattiva pubblica anche vigenze non ancora iniziate, e `law_current_nodes` contiene l'ultima. `--verify` le conta in `acts_with_future_latest_version`.
- **Copertura del testo**: `python3 -m versioning.check_text_coverage --corpus-dir CORPUS --sample 5000 --workers 6 --out coverage.json` confronta l'XML con i nodi e separa il testo perso (`lost`) dalle note tolte apposta. `--verify` non puo vedere testo perso dal parser, perche confronta il DB con se stesso.
- **Fonti**: colonna `confidence` (`high`/`medium`/`low`); `lifecycle_date` solo nella finestra (vigenza precedente, vigenza corrente]; `textualMod` solo se nuove rispetto alla versione precedente e con `#rpN` risolto; circolari a bassa confidenza.
- **Ricostruzione storica**: `old_position`, `new_position`, `prev_key` nei diff e `tree_digest` per versione; `--verify` ricostruisce ogni versione a ritroso e la confronta con l'impronta dell'XML.
- **Riordini**: un nodo presente in due versioni che cambia posizione relativa produce una riga `change_type = 'moved'` (i nodi spostati sono il minimo necessario, calcolato con la sottosequenza crescente piu lunga). Senza queste righe 492 atti del corpus non si ricostruivano.
- **Note AGGIORNAMENTO nel corpo dell'atto**: tolte anche da commi e lettere (non solo dagli allegati), in coda al testo dopo la riga di trattini e con numeri tipo `(113a)`; un comma fatto solo di note non diventa un nodo. Le sequenze di rimandi in coda (`comma 6. (65) 91`) sono tolte; un numero singolo dopo un'abbreviazione (`art. 3`, `n. 5`) resta.
- **Diff di sola punteggiatura**: contano 0 parole ma sono modifiche reali; `--verify` considera vuoto un diff solo se non ha righe `del`/`ins` e nessuna variazione in `meta_diff` (che ora registra anche il cambio di `node_type`).
- **`--verify`**: i controlli che passavano per costruzione sono stati sostituiti (diff senza cambiamenti visibili, contatori dei commit, vigenze monotone, URN locali non risolti, round trip, copertura con `--expected-acts`), piu una sezione `data_quality_warnings` che non blocca.
- **Schema**: `unique` su `version_id`, `parent_commit_id` e `(act_codice, version_seq)`; FK composite atto/versione; indice `(act_codice, node_key, commit_id)` per la storia di un articolo; `pg_trgm` sui titoli; RLS con sola lettura per `anon`/`authenticated`.

## Correzioni dopo il ricontrollo del 27/12/2026

Cambiano nodi, diff e fonti: anche qui il DB va **rigenerato da zero**.

- **Commi persi**: un paragrafo con il solo marcatore `((` o `))` era scambiato per una nota e il comma senza numero che lo seguiva spariva (es. Codice della strada, art. 93-bis, comma 2).
- **Rimandi a nota**: un paragrafo con il solo rimando (`((171))`) non diventa piu un nodo.
- **Fonti**: due metodi nuovi, usati solo quando i metadati non indicano la fonte e solo per atti gia presenti fra gli eventi di Normattiva. `repeal_text` legge la formula nel testo ("COMMA ABROGATO DAL D.L. 27 DICEMBRE 2000, N. 392"). `vacatio_legis` accetta un atto pubblicato esattamente 15 giorni prima della vigenza, esclusi i decreti-legge che entrano in vigore subito.
- **Rimandi alle note nel testo**: `((11))` a fine comma, quando in calce c'e "AGGIORNAMENTO (11)", non e legge. Restava nel testo e ogni nota nuova sembrava una modifica. Ora si toglie solo un numero che ha la sua nota nello stesso articolo, a fine frase; "entro ((30)) giorni" resta.
- **Rimandi, casi limite**: in coda al testo vale anche una nota che sta altrove nel file. "N. 546 (99)" conserva il numero della legge, che prima si perdeva. Un paragrafo con il solo punto non e un comma e non prende piu la chiave di quello vero.
- **Abrogazioni di atti interi**: Normattiva toglie anche la rubrica dell'articolo, e la versione risultava `modification`. Ora e `repeal`, anche quando un atto gia abrogato viene abrogato di nuovo da un altro atto.
- **Controllo di copertura**: `check_text_coverage` non si blocca piu sulle tabelle con lunghe serie di numeri fra parentesi.
- **Fonti nelle note**: `editorial_note` legge la prima frase delle note nuove, solo se manca ogni altra fonte. Riconosce sentenze della Corte costituzionale (`nota:corte_costituzionale:sentenza:2002:524`), decreti ministeriali senza numero (`nota:decreto:2017-07-10:gu:2017-08-16`) e atti gia fra gli eventi. I riferimenti `nota:` sono nostri, non URN ufficiali. Una sentenza puo accompagnare un commit `metadata_only`: il testo non cambia, la norma si.
- **Dati della pagina pubblica**: `export_studio.py` produce i numeri del sito. Le due versioni del Codice appalti contate come solo formato sono indicate per atto e data, non per id del commit, che cambia a ogni ricostruzione.

## Esecuzione locale

Serve Python 3.11 o successivo. Dalla root del repository:

```bash
pip install -r versioning/requirements.txt
```

```bash
# Blocco MVP (11 atti principali)
python3 -m versioning.pipeline \
  --corpus-dir <PERCORSO_CORPUS> \
  --mvp-11 \
  --workers 6 \
  --sqlite-out /tmp/law_versioning_mvp.sqlite \
  --report-out versioning/mvp_report.json \
  --samples-out versioning/mvp_samples.json

# Benchmark su campione deterministico di N atti
python3 -m versioning.pipeline \
  --corpus-dir <PERCORSO_CORPUS> \
  --sample 1000 --seed 42 --workers 6 \
  --sqlite-out /tmp/law_versioning_sample.sqlite

# Corpus completo con checkpoint e resume automatico
python3 -m versioning.pipeline \
  --corpus-dir <PERCORSO_CORPUS> \
  --all --workers 6 \
  --sqlite-out /tmp/law_versioning_full.sqlite

# Verifica integrita completa sul DB SQLite generato
python3 -m versioning.pipeline \
  --verify /tmp/law_versioning_full.sqlite \
  --expected-acts 205125 \
  --verify-report-out /tmp/verify_report.json
```

Numeri della pagina pubblica, dal DB verificato:

```bash
python3 -m versioning.export_studio --db /tmp/law_versioning_full.sqlite --as-of 2026-12-23 --out-dir /tmp/studio
```

## Test automatici

```bash
python3 -m unittest discover -s versioning/tests -v
```

## Risultati sull'intero archivio

Dati al 23 dicembre 2026, database verificato con `--verify` e con il controllo di copertura del testo.

| | |
| --- | ---: |
| Atti | 205.125 |
| Righe nell'indice di Normattiva | 702.288 |
| Versioni uniche, una per commit | 351.421 |
| Commit iniziali | 205.125 |
| Commit di modifica al testo | 37.229 |
| Commit di abrogazione | 90.042 |
| Commit di soli metadati | 19.025 |
| Nodi in tutte le versioni | 24.643.356 |
| Nodi distinti salvati | 1.988.549 |
| Diff di nodo | 1.055.690 |
| Commit non iniziali con almeno una fonte | 96,1% |
| Collegamenti agli atti modificanti | 172.149 |
| Dimensione del DB SQLite | 4,2 GB |
| Tempo con 6 worker | circa 23 minuti |

- `--verify` ricostruisce tutte le 351.421 versioni dai diff, senza errori.
- Il controllo di copertura segnala lo 0,0012% dei caratteri come possibile testo perso, in 10 atti. I casi guardati sono in gran parte falsi allarmi.
- Senza fonte restano 3.872 modifiche al testo e 150 abrogazioni.
- Errori noti: `088U5353` e abrogato ma risulta `modification`; in `89229X01` manca un "(2)" che fa parte del testo.

`mvp_report.json` e `mvp_samples.json` vengono dalla prima prova su 11 atti: sono esempi del formato, i loro numeri sono superati.

## Caricamento su Postgres/Supabase

`load_postgres.py` copia il DB SQLite con COPY tramite `psql`, senza altre dipendenze. Non cancella e non sovrascrive mai righe: se si interrompe basta rilanciarlo, e se trova dati di un altro caricamento si ferma prima di scrivere.

```bash
python3 -m versioning.load_postgres --sqlite db.sqlite --check
```

```bash
DATABASE_URL='postgresql://...' python3 -m versioning.load_postgres --sqlite db.sqlite --apply-migration --report-out report_caricamento.json
```

Alla fine confronta il numero di righe di ogni tabella e, per 300 atti a campione, tutte le righe una per una; il report contiene anche lo spazio occupato. Su Supabase serve la connessione diretta o il session pooler, non il transaction pooler.

## Aggiornamento quotidiano

`aggiorna.py` tiene aggiornato l'archivio dello Stato senza riscaricarlo. **È spento**: il workflow `aggiorna.yml` parte solo a mano.

1. Chiede all'API di Normattiva gli atti modificati dall'ultimo giro riuscito e cerca nel catalogo gli atti nuovi, che non sempre compaiono fra i modificati. Ogni giro ricontrolla anche i 30 giorni precedenti.
2. Scarica tutte le versioni dei soli atti interessati, uno alla volta e con una pausa fra le richieste. Se Normattiva blocca una richiesta si ferma e riprova al giro dopo.
3. Ricostruisce quegli atti con lo stesso codice dell'archivio completo e li confronta con il database: se versioni, testo e collegamenti sono uguali non tocca nulla.
4. Pubblica i cambiamenti in una sola transazione: se qualcosa va storto il database resta com'era.

Un atto non si pubblica, e si riprova al giro dopo, se il testo è illeggibile, se il file contiene un altro atto, se mancano versioni già in archivio o se la ricostruzione non torna. Se gli atti da aggiornare sono più di 300 il giro si ferma e aspetta un controllo.

Ogni giro lascia una riga in `law_sync_runs` e una per atto in `law_sync_acts`, leggibili da tutti: servono a mostrare a che data sono aggiornate le leggi e che cosa è cambiato. I testi che nessun atto usa più restano in `law_nodes`: occupano un po' di spazio ma non sono errori.

```bash
DATABASE_URL='postgresql://...' python3 -m versioning.aggiorna --dal 2026-12-23
```

È una prova: scarica, confronta e mostra che cosa cambierebbe. `--dal` serve solo al primo giro, con la data dell'archivio caricato. Per scrivere si aggiunge `--scrivi`; con `--completo` si confronta l'intero catalogo di Normattiva, previsto una volta a settimana per trovare eventuali atti mancanti.

Per accenderlo: caricare l'archivio, creare il secret `DATABASE_URL` nel repository, fare un giro di prova e uno di scrittura a mano, poi togliere il commento a `schedule` nel workflow.
