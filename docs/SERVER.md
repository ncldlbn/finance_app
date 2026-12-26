# Mettere l'app su un server (netcup o simili)

Dal server vuoto all'app raggiungibile in HTTPS, con backup cifrati altrove. Serve un VPS con Debian o Ubuntu,
un dominio e un servizio che spedisca email. Si usa il branch `postgres`.

## 1. Prima di cominciare

| Che cosa | A che serve |
| --- | --- |
| Dominio, es. `conti.esempio.it` | record DNS `A` verso l'IPv4 del server (e `AAAA` verso l'IPv6, se il server lo ha configurato) |
| Servizio SMTP (Brevo, Postmark, Mailgun, Amazon SES…) | conferma dell'email e recupero della password. Senza, registrazione e recupero restano spenti |
| Archivio S3, **presso un fornitore diverso da netcup** | copia dei backup: se perdi il server o l'account netcup, i dati restano |
| Gestore di password | per il file `.env`: senza `RESTIC_PASSWORD` le copie esterne **non si aprono più** |

Per le email configura nel DNS i record **SPF, DKIM e DMARC** indicati dal servizio, altrimenti finiscono nello spam.

## 2. Il server

Entra come `root` e crea il tuo utente (qui `tuonome`), con accesso solo tramite chiave SSH:

```bash
adduser tuonome && usermod -aG sudo tuonome
install -d -m 700 -o tuonome -g tuonome /home/tuonome/.ssh
nano /home/tuonome/.ssh/authorized_keys          # incolla la tua chiave PUBBLICA (sul tuo PC: cat ~/.ssh/id_ed25519.pub)
chown tuonome: /home/tuonome/.ssh/authorized_keys && chmod 600 /home/tuonome/.ssh/authorized_keys
```

**Da un altro terminale** prova `ssh tuonome@server` e `sudo -v`. Solo se funzionano, chiudi l'accesso con password:

```bash
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/00-chiavi.conf
sudo sshd -t && sudo systemctl reload ssh
sudo sshd -T | grep -E 'passwordauth|permitroot'     # devono risultare entrambi «no»
```

Firewall e aggiornamenti di sicurezza automatici:

```bash
sudo apt update && sudo apt full-upgrade -y && sudo apt install -y ufw git unattended-upgrades
sudo ufw allow OpenSSH && sudo ufw allow 80/tcp && sudo ufw allow 443 && sudo ufw enable
sudo dpkg-reconfigure -plow unattended-upgrades
```

Installa Docker seguendo <https://docs.docker.com/engine/install/> (pacchetti ufficiali, con il plugin compose).
I comandi `docker` qui sotto vanno dati con `sudo`: chi sta nel gruppo `docker` è di fatto amministratore.

> Docker scavalca `ufw` per le porte che pubblica. Qui non succede: l'app ascolta solo su `127.0.0.1`, il database non ha
> porte e Caddy usa direttamente la rete del server. Non aggiungere `ports:` senza `127.0.0.1:` davanti.

## 3. L'app

```bash
git clone -b postgres https://github.com/ncldlbn/finance_app.git ~/finance_app
cd ~/finance_app
cp .env.example .env && chmod 600 .env
openssl rand -hex 24       # ripetilo per ogni password e chiave
nano .env
```

Se il repository è privato, sul server crea una chiave (`ssh-keygen -t ed25519`), aggiungila su GitHub in *Settings › Deploy
keys* in sola lettura e clona con l'indirizzo `git@github.com:…`.

Nel file `.env`:

- `COMPOSE_PROFILES=prod,offsite` (solo `prod` finché non hai l'archivio esterno) e `DOMAIN=conti.esempio.it`
- `POSTGRES_PASSWORD`, `APP_DB_PASSWORD`, `SECRET_KEY`, `RESTIC_PASSWORD`: valori casuali, tutti diversi
- `SMTP_*`, `MAIL_FROM`, `APP_BASE_URL=https://conti.esempio.it`
- `RESTIC_REPOSITORY`, `OFFSITE_KEY_ID`, `OFFSITE_KEY_SECRET`: il bucket e la sua chiave (che possa accedere solo a quello)
- `PRIVACY_OWNER`, `PRIVACY_EMAIL`, `PRIVACY_MAIL_PROVIDER`: compaiono nell'informativa. In `PRIVACY_HOSTING` indica anche chi
  ospita le copie esterne

**Salva una copia di `.env` nel gestore di password.** Poi:

```bash
sudo docker compose up -d --build
sudo docker compose run --rm app python scripts/add_user.py tuonome --email tu@esempio.it
sudo docker compose restart app
sudo docker compose ps          # app e db «healthy»; prima del primo utente l'app si riavvia di continuo: è voluto
```

Apri `https://conti.esempio.it`. Se il certificato non arriva: `sudo docker compose logs caddy` (di solito il DNS non punta
ancora al server o la porta 80 è chiusa).

### Portare i dati che hai già (SQLite)

Al posto di `add_user.py`, copia il file sul server nella cartella `data/` e:

```bash
sudo docker compose run --rm -u root --cap-add DAC_OVERRIDE -v "$PWD/data:/data" migrate python scripts/sqlite_to_postgres.py /data/finance.db
sudo docker compose restart app
rm data/finance.db              # solo dopo aver controllato i numeri nell'app, e se ne hai una copia altrove
```

Copia utenti, password e dati, e confronta righe e totali. Se il database ha già un utente serve `--replace`, che lo **svuota**.

## 4. Invitare gli amici

```bash
sudo docker compose exec app python scripts/invite.py Marco      # stampa il link: una registrazione, 14 giorni
sudo docker compose exec app python scripts/invite.py --list
```

Prima di spedire il primo invito leggi `/privacy`: dice che cosa fa davvero l'app e chi sei, e deve essere vera. Con netcup, con
il servizio di posta e con chi ospita le copie va accettato l'**accordo sul trattamento dei dati** (DPA, in tedesco AVV): di solito
si trova nel pannello clienti.

## 5. Backup

- **Sul server**: ogni giorno in `backups/`, le ultime 14 copie.
- **Fuori**: ogni giorno l'ultima, cifrata prima di partire; restano 14 giornaliere e 7 settimanali. Se cambi questi numeri
  cambia anche `PRIVACY_BACKUP_DAYS`.
- **Avviso se smette**: crea un controllo giornaliero su un servizio tipo healthchecks.io e metti il suo indirizzo in
  `OFFSITE_PING_URL`: ti scrive quando la copia *non* arriva.

Controllo e **prova di ripristino** (subito, poi ogni tre mesi; usa un database temporaneo, non tocca quello vero):

```bash
sudo docker compose logs --tail 5 offsite
sudo sh scripts/restore_test.sh               # l'ultimo backup locale
sudo sh scripts/restore_test.sh --offsite     # l'ultima copia esterna
```

### Ripristinare davvero

Su un server nuovo ripeti il passo 2, clona il progetto e rimetti il **vecchio** `.env`. **Non avviare tutto subito**: il servizio
esterno caricherebbe un database vuoto come ultima copia. Sul server che c'è già salta il primo comando.

```bash
sudo docker compose up -d --build db migrate            # solo database e schema

# il backup: dalla copia esterna, oppure un file di backups/
sudo docker compose run --rm -T --no-deps --entrypoint restic offsite dump latest /bilancio.dump > ripristino.dump

sudo docker compose stop app recurring backup offsite
sudo docker compose exec -T db pg_restore -U bilancio -d bilancio --clean --if-exists --no-owner < ripristino.dump
sudo docker compose run --rm migrate                    # permessi dell'utente dell'app
sudo docker compose up -d
rm ripristino.dump
```

Un ripristino riporta in vita anche gli account cancellati dopo quel backup: eliminali di nuovo.

## 6. Aggiornare

L'app, quando c'è una versione nuova:

```bash
cd ~/finance_app
sudo docker compose exec backup sh /backup_pg.sh once
git pull && sudo docker compose up -d --build
```

Una volta al mese anche le immagini di base, che contengono correzioni di sicurezza (PostgreSQL resta alla versione 16):

```bash
sudo docker compose pull --ignore-buildable && sudo docker compose build --pull && sudo docker compose up -d
sudo docker image prune -f
```

Le librerie Python sono fissate in `requirements.lock`. GitHub controlla ogni settimana se hanno vulnerabilità note; per
aggiornarle si cambiano le versioni nei due `requirements*.txt` e si rigenera il file:

```bash
docker run --rm -v "$PWD":/w -w /w python:3.12-slim sh -c "pip install -q pip-tools && pip-compile -q --generate-hashes \
  --strip-extras --no-emit-index-url -o requirements.lock requirements.txt requirements-docker.txt"
```

## 7. Tenerla d'occhio

- Un controllo esterno (UptimeRobot, Uptime Kuma su un'altra macchina…) su `https://conti.esempio.it/salute`: risponde `ok` se
  funzionano l'app e il database.
- `sudo docker compose logs --tail 50 app` per gli errori: il codice mostrato all'utente nella pagina d'errore è anche lì.
- `df -h` ogni tanto: un disco pieno ferma il database.

## 8. Se qualcosa va storto

- **Password dimenticata, senza email**: `sudo docker compose exec app python scripts/add_user.py nome --reset`
- **Sospetto di accesso altrui**: cambia `SECRET_KEY` e riavvia con `sudo docker compose up -d`: tutti devono rifare l'accesso.
- **Qualcuno ha letto i dati dal server**: se c'è un rischio per le persone, il GDPR chiede di avvisare il Garante entro 72 ore, e
  gli interessati se il rischio è elevato.
