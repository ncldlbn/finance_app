"""Vita di un account oltre l'accesso: cancellazione completa, pulizia periodica, inviti.

La pulizia (`cleanup`) gira con lo script giornaliero scripts/run_recurring.py e a ogni registrazione.
"""
import hashlib
import secrets
import time
from datetime import datetime, timedelta, timezone

from db import finance_db

# Tabelle con dati di un utente: tutte hanno `user_id`. Se ne aggiungi una nuova, aggiungila anche qui.
USER_TABLES = ('expenses', 'incomes', 'category', 'recurring_runs', 'recurring_expenses', 'planned_expenses', 'budgets',
               'wealth_values', 'wealth_slots', 'wealth_group_settings', 'patrimonio', 'auth_tokens', 'sessions')
UNVERIFIED_DAYS = 7            # un account con l'email mai confermata si elimina dopo questi giorni
SESSION_DAYS = 30              # una sessione scade dopo questi giorni senza visite
ATTEMPTS_SECONDS = 15 * 60     # finestra dei limiti ai tentativi (indirizzi IP compresi): poi si cancellano
INVITE_DAYS = 14


def delete_user(uid):
    """Elimina l'utente e TUTTI i suoi dati, per sempre."""
    with finance_db(user_id=uid) as conn:
        for table in USER_TABLES:
            conn.execute(f'DELETE FROM {table} WHERE user_id=current_uid()')
        # Nell'elenco degli inviti non resta il suo nome.
        conn.execute("UPDATE invites SET used_by='(account eliminato)', note='' "
                     'WHERE used_by=(SELECT username FROM users WHERE id=current_uid())')
        conn.execute('DELETE FROM users WHERE id=current_uid()')
        conn.commit()


def cleanup():
    """Toglie ciò che non serve più: account mai verificati, sessioni e codici scaduti, tentativi vecchi.
    Ritorna i nomi degli account eliminati."""
    now = time.time()
    limit = (datetime.now(timezone.utc) - timedelta(days=UNVERIFIED_DAYS)).strftime('%Y-%m-%d %H:%M:%S')
    with finance_db(user_id=0) as conn:                     # tabelle di sistema: nessun dato personale
        stale = conn.execute("SELECT id, username FROM users WHERE email != '' AND email_verified=0 AND created_at < ?",
                             (limit,)).fetchall()
        conn.execute('DELETE FROM login_attempts WHERE ts < ?', (now - ATTEMPTS_SECONDS,))
        conn.execute('DELETE FROM sessions WHERE last_seen < ?', (now - SESSION_DAYS * 86400,))
        conn.execute('DELETE FROM auth_tokens WHERE expires < ?', (now - 7 * 86400,))
        conn.execute('DELETE FROM invites WHERE expires < ?', (now - 90 * 86400,))
        conn.commit()
    for uid, _ in stale:
        delete_user(uid)
    return [name for _, name in stale]


# ── Inviti: un codice vale una registrazione; il database ne conserva solo l'impronta ────────────

def _hash(code):
    return hashlib.sha256(code.encode()).hexdigest()


def new_invite(conn, note='', days=INVITE_DAYS):
    code, now = secrets.token_urlsafe(16), time.time()
    conn.execute("INSERT INTO invites (code_hash, note, created, expires) VALUES (?,?,?,?)",
                 (_hash(code), note, now, now + days * 86400))
    return code


def invite_valid(conn, code):
    return bool(code) and conn.execute("SELECT 1 FROM invites WHERE code_hash=? AND used_by='' AND expires > ?",
                                       (_hash(code), time.time())).fetchone() is not None


def use_invite(conn, code, username):
    """Consuma l'invito; False se nel frattempo è stato usato o è scaduto."""
    return conn.execute("UPDATE invites SET used_by=? WHERE code_hash=? AND used_by='' AND expires > ?",
                        (username, _hash(code), time.time())).rowcount == 1
