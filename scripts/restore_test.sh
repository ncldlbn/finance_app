#!/bin/sh
# Prova di ripristino: carica un backup in un PostgreSQL temporaneo, isolato dalla rete, e conta che cosa c'è dentro.
# Non tocca il database vero. Da lanciare sul server, nella cartella del progetto:
#   sh scripts/restore_test.sh                      l'ultimo backup locale (cartella backups/)
#   sh scripts/restore_test.sh backups/xxx.dump     un backup preciso
#   sh scripts/restore_test.sh --offsite            l'ultima copia esterna, scaricata e decifrata
set -eu
name="bilancio-prova-$$"
tmp=$(mktemp)
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -f "$tmp"' EXIT INT TERM
case "${1:-}" in
    --offsite) echo "Scarico l'ultima copia esterna…"
               docker compose --profile offsite run --rm -T --no-deps --entrypoint restic offsite dump latest /bilancio.dump > "$tmp" ;;
    "") f=$(ls -1t backups/bilancio-*.dump | head -n 1); echo "Backup: $f"; cat "$f" > "$tmp" ;;
    *)  echo "Backup: $1"; cat "$1" > "$tmp" ;;
esac
docker run -d --name "$name" --network none -e POSTGRES_PASSWORD=prova postgres:16-alpine >/dev/null
n=0
until docker exec "$name" pg_isready -q -h 127.0.0.1 -U postgres; do
    n=$((n + 1)); [ "$n" -lt 60 ] || { echo "PostgreSQL di prova non parte" >&2; exit 1; }; sleep 1
done
docker exec -i "$name" pg_restore -U postgres -d postgres --no-owner --no-privileges --exit-on-error < "$tmp"
docker exec "$name" psql -U postgres -d postgres -c "SELECT
    (SELECT max(version) FROM schema_migrations) AS schema, (SELECT count(*) FROM users) AS utenti,
    (SELECT count(*) FROM expenses) AS spese, (SELECT count(*) FROM incomes) AS entrate,
    (SELECT max(date) FROM expenses) AS ultima_spesa"
echo "Ripristino riuscito: confronta i numeri con quelli che ti aspetti."
