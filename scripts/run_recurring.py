"""Lavoro giornaliero: inserisce le spese ricorrenti automatiche dovute di tutti gli utenti e fa pulizia
(account mai verificati, sessioni e codici scaduti: vedi accounts.cleanup).

    python scripts/run_recurring.py

Da programmare UNA VOLTA AL GIORNO, subito dopo mezzanotte: così ogni spesa entra nel giorno indicato anche se nessuno
apre l'app. Esempi: crontab `5 0 * * * cd /percorso/finance_app && python scripts/run_recurring.py`, oppure
PythonAnywhere › Tasks. Si può ripetere quante volte si vuole: ogni regola vale una volta al mese, e i giorni saltati
si recuperano con la data giusta. Esce con codice 1 se per qualche utente non è riuscito.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import accounts
import recurring
from db import finance_db


def main():
    for name in accounts.cleanup():
        print(f'{name}: account eliminato, email mai confermata')
    with finance_db(user_id=0) as conn:                     # `users` non è una tabella personale
        users = conn.execute('SELECT id, username FROM users WHERE is_demo=0 ORDER BY id').fetchall()
    failed = 0
    for uid, name in users:
        try:
            with finance_db(user_id=uid) as conn:
                inserted = recurring.run_due(conn)
        except Exception as e:                              # un utente con problemi non ferma gli altri
            failed += 1
            print(f'{name}: ERRORE {type(e).__name__}: {e}', file=sys.stderr)
            continue
        if inserted:
            print(f'{name}: {recurring.summary(inserted)}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
