#!/bin/sh
# Copia cifrata dell'ultimo backup fuori dal server, per il servizio «offsite» di docker-compose.yml (restic).
#   sh /offsite.sh          una copia subito e poi ogni 24 ore (dopo un errore riprova ogni 30 minuti)
#   sh /offsite.sh once     una sola copia; esce con errore se non riesce
# Si copia solo il dump più recente: gli altri sono già nelle copie dei giorni prima. Restano 14 copie giornaliere e
# 7 settimanali (meno di 60 giorni: è ciò che promette l'informativa privacy, vedi PRIVACY_BACKUP_DAYS).
set -u
log() { echo "$(date '+%F %T') $*"; }

copy() {
    latest=$(ls -1t /backups/bilancio-*.dump 2>/dev/null | head -n 1)
    [ -n "$latest" ] || { log "ERRORE: nessun backup in /backups"; return 1; }
    age=$(( ($(date +%s) - $(stat -c %Y "$latest")) / 3600 ))
    [ "$age" -le 36 ] || { log "ERRORE: l'ultimo backup ha $age ore: il servizio «backup» funziona?"; return 1; }
    # Primo uso: crea l'archivio. Se esiste già ma la password è sbagliata, «init» fallisce e non tocca nulla.
    restic cat config >/dev/null 2>&1 || restic init || return 1
    restic backup --quiet --host bilancio --stdin --stdin-filename bilancio.dump < "$latest" || return 1
    restic forget --quiet --host bilancio --group-by host --keep-daily 14 --keep-weekly 7 --prune || return 1
    if [ "$(date +%u)" = 7 ]; then
        restic check --quiet --read-data-subset=20% || return 1
    fi
    log "copia esterna riuscita: $(basename "$latest")"
    if [ -n "${OFFSITE_PING_URL:-}" ]; then
        wget -q -T 20 -O /dev/null "$OFFSITE_PING_URL" || log "avviso: OFFSITE_PING_URL non risponde"
    fi
}

[ "${1:-}" = once ] && { copy; exit $?; }
[ "${1:-}" ] || sleep "${OFFSITE_DELAY:-120}"          # all'avvio lascia finire il primo backup
while true; do
    if copy; then sleep 86400; else log "ERRORE: copia esterna non riuscita, riprovo tra 30 minuti"; sleep 1800; fi
done
