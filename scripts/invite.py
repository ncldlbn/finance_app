"""Crea un invito per registrarsi (con REGISTRATION_OPEN=invite, il valore predefinito).

    python scripts/invite.py Marco            un invito, valido 14 giorni; «Marco» è solo un promemoria per te
    python scripts/invite.py Marco --days 3
    python scripts/invite.py --list           inviti in sospeso e usati

Ogni invito vale per UNA registrazione. Il link si vede solo adesso: nel database resta la sua impronta.
"""
import argparse
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import accounts
import mailer
from db import finance_db


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('note', nargs='?', default='', help='promemoria: a chi è destinato')
    ap.add_argument('--days', type=int, default=accounts.INVITE_DAYS, help='giorni di validità')
    ap.add_argument('--list', action='store_true', help='mostra gli inviti')
    args = ap.parse_args()
    if not 1 <= args.days <= 90:
        sys.exit('La validità va da 1 a 90 giorni.')
    with finance_db(user_id=0) as conn:
        if args.list:
            for note, expires, used in conn.execute('SELECT note, expires, used_by FROM invites ORDER BY created').fetchall():
                state = f'usato da {used}' if used else ('scaduto' if expires < datetime.now().timestamp() else 'in sospeso')
                print(f'{note or "—":20} {datetime.fromtimestamp(expires):%d/%m/%Y}  {state}')
            return
        code = accounts.new_invite(conn, args.note.strip()[:80], args.days)
        conn.commit()
    print(f"{mailer.base_url() or 'http://localhost:5000'}/registrati?invito={code}")
    print(f'Vale una registrazione, per {args.days} giorni.')


if __name__ == '__main__':
    main()
