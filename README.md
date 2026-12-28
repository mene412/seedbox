# SEEDBOX — V1.0

Applicazione personale self-hosted per raccogliere libri e articoli da leggere, conservarne il contesto di scoperta e gestire Inbox, To Read, Libreria e Scartati in un unico archivio.

⚠️ **Disclaimer:** Seedbox è un progetto personale, realizzato per divertimento con l'aiuto dell'AI. È fornito così com'è: non è garantito che venga mantenuto o aggiornato in futuro. Sentiti libero di farne un fork, adattarlo o usarlo.

## Licenza

Seedbox è distribuito secondo i termini della [licenza MIT](LICENSE). Puoi usarlo, modificarlo e distribuirlo, anche a fini commerciali, mantenendo l'avviso di copyright e il testo della licenza.

## Requisiti

- Linux
- Docker Engine
- Docker Compose plugin (`docker compose`)
- Una porta libera sul server (default `8088`)

## Installazione con il codice sul server

1. Copia la cartella `seedbox` sul server.
2. Entra nella cartella:
   ```bash
   cd seedbox
   ```
3. Crea la configurazione:
   ```bash
   cp .env.example .env
   ```
4. Modifica `.env` e imposta:
   - `ADMIN_USERNAME`
   - `ADMIN_PASSWORD` (almeno 12 caratteri, scegli una password robusta)
   - `APP_SECRET` (stringa casuale lunga almeno 32 caratteri)
   - `SEEDBOX_PORT` se vuoi una porta diversa da 8088.
   - `SEEDBOX_BIND` se il tunnel o reverse proxy non gira sullo stesso server: di default la porta risponde solo su `127.0.0.1`.
5. Avvia:
   ```bash
   docker compose up -d --build
   ```
6. Apri il sito tramite il tuo tunnel/reverse proxy HTTPS, oppure `http://localhost:8088` dal server stesso, e accedi con username e password scelti.

Per generare un segreto casuale:
```bash
openssl rand -hex 32
```

## Server senza copiare il sorgente

Per aggiornare l'app senza copiare il repository, costruisci una nuova immagine sul computer di sviluppo e trasferisci al server il suo archivio `.tar`. Al primo deploy trasferisci anche `docker-compose.server.yml`; sul server mantieni `.env` e `data/` nella cartella di deploy. Non sostituire `.env` o `data/` durante gli aggiornamenti.

Sul computer di sviluppo, dalla cartella del progetto, costruisci l'immagine con il tag stabile `latest` e crea l'archivio:
```bash
docker build -t seedbox:latest .
docker save seedbox:latest > seedbox-image.tar
```

Trasferisci i file via SSH. Al primo deploy crea la cartella remota e includi il Compose; per i successivi aggiornamenti usa la cartella di deploy esistente e trasferisci solo il nuovo archivio. Se sul server ci sono già dati, non usare una nuova cartella: Compose monta `./data` relativa alla cartella in cui si trova.
```bash
ssh UTENTE@HOST 'mkdir -p ~/seedbox-deploy'
# Primo deploy
scp docker-compose.server.yml seedbox-image.tar UTENTE@HOST:~/seedbox-deploy/
# Aggiornamenti successivi
scp seedbox-image.tar UTENTE@HOST:~/seedbox-deploy/
```

Sul server entra nella cartella che contiene `docker-compose.server.yml`, `.env` e `data/`. Al primo deploy crea `.env` usando `.env.example` come traccia e inserisci i segreti direttamente sul server. Se `.env` esiste già, conserva le sue impostazioni. Aggiungi questa riga una sola volta:
```env
SEEDBOX_IMAGE=seedbox:latest
```

Poi importa l'immagine e avvia o aggiorna i container:
```bash
docker load -i seedbox-image.tar
docker compose -f docker-compose.server.yml up -d --force-recreate
docker compose -f docker-compose.server.yml ps
```

Il server non ha bisogno del Dockerfile, delle dipendenze Python o della cartella `app/`. Il database resta nella cartella `data/` del server e non viene sostituito dall'immagine. Per gli aggiornamenti riusa gli stessi comandi e nomi: ricostruisci `seedbox:latest`, sovrascrivi `seedbox-image.tar`, trasferiscilo, poi esegui `docker load` e `docker compose ... up -d --force-recreate`. Non serve modificare `.env`. `UTENTE@HOST` è un segnaposto: sostituiscilo con il tuo accesso SSH, senza inserirlo nei file condivisi.


## Dati e backup

- Database: `./data/seedbox.sqlite3` (nel container `/data/seedbox.sqlite3`)
- Backup automatici giornalieri: `./data/backups/`
- I container non girano come root: all'avvio la cartella `data/` viene assegnata all'utente interno `10001`, quindi sul server potrebbe servire `sudo` per leggerla o copiarla.
- Un secondo container esegue un backup giornaliero e conserva gli ultimi 30 backup.
- Dalla UI puoi scaricare un backup SQLite manuale e un'esportazione JSON.

**Importante:** il volume `./data` contiene tutti i dati. Non cancellarlo durante gli aggiornamenti. Includilo nei backup del server.

Per un backup manuale a container fermo:
```bash
docker compose down
tar -czf seedbox-data-$(date +%F).tar.gz data
docker compose up -d
```

## Note sulla prima versione

- Il primo avvio crea l'utente amministratore usando le variabili `.env`.
- La registrazione di nuovi account è disattivata. Per aprirla imposta `ALLOW_REGISTRATION=true` nel `.env`, anche solo per il tempo necessario; gli account esistenti continuano a funzionare in ogni caso.
- Libri e articoli condividono le quattro sezioni; ogni scheda mostra un'etichetta che indica il tipo. Gli articoli includono link e sito/blog.
- Se il database esiste già, modificare `ADMIN_PASSWORD` nel `.env` non cambia la password già salvata.
- Per cambiare la password in questa V1, occorre una procedura amministrativa sul database oppure una futura schermata dedicata. Conserva con cura la password iniziale.
- La ricerca bibliografica facoltativa interroga Open Library. Se il catalogo non è raggiungibile, puoi inserire tutti i dati manualmente. Le copertine recuperate sono URL esterni.
- L'importazione JSON aggiunge libri e categorie; non sovrascrive i dati esistenti.
- Il sito è responsive. Il manifest PWA è incluso; per una PWA installabile completa aggiungeremo service worker e icone in una prossima revisione.
- La V1 usa un'interfaccia web statica servita da FastAPI, senza dipendenze CDN necessarie per il funzionamento. I font esterni sono un miglioramento estetico e, se non disponibili, verranno usati i font di sistema.
