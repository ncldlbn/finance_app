"""Accesso, sessioni, inviti, limiti e intestazioni: ciò che protegge l'app quando è esposta su Internet.

    python -m unittest discover -s tests
"""
import io
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_TMP = tempfile.TemporaryDirectory()
os.environ.update(FINANCE_LOCAL='1', LOG_DIR=os.path.join(_TMP.name, 'logs'), LOG_LEVEL='CRITICAL')
os.environ.setdefault('FINANCE_DB', os.path.join(_TMP.name, 'avvio.db'))
for name in ('DATABASE_URL', 'DATABASE_OWNER_URL', 'SMTP_HOST', 'APP_PASSWORD_HASH', 'REGISTRATION_OPEN', 'TRUSTED_PROXIES'):
    os.environ.pop(name, None)

from werkzeug.security import generate_password_hash  # noqa: E402

import accounts  # noqa: E402
import mailer  # noqa: E402
import migrations  # noqa: E402
from app import create_app  # noqa: E402
from config import Config  # noqa: E402
from db import finance_db  # noqa: E402

logging.getLogger(mailer.log.name).disabled = True
HDR = {'Origin': 'http://localhost'}
AJAX = {**HDR, 'X-Requested-With': 'XMLHttpRequest'}
HASH = generate_password_hash('password-anna')
XSS = '</script><script>alert(2)</script>'


class Sicurezza(unittest.TestCase):
    n = 0

    def setUp(self):
        Sicurezza.n += 1
        self.db = Config.FINANCE_DB = os.path.join(_TMP.name, f'{Sicurezza.n}.db')
        migrations.migrate(self.db, log=lambda *_: None)
        self.sql("INSERT INTO users (username, password_hash, email, email_verified) VALUES ('anna', ?, 'anna@example.com', 1)", HASH)
        patch = mock.patch('time.sleep')
        patch.start()
        self.addCleanup(patch.stop)
        self.app = self.make()

    def make(self, **env):
        with mock.patch.dict(os.environ, env):
            return create_app()

    def sql(self, q, *a):
        conn = sqlite3.connect(self.db)
        try:
            with conn:
                return conn.execute(q, a).fetchall()
        finally:
            conn.close()

    def login(self, app=None, user='anna', pw='password-anna', **hdr):
        c = (app or self.app).test_client()
        r = c.post('/login', data={'username': user, 'password': pw}, headers={**HDR, **hdr})
        return c, r.status_code

    def register(self, app=None, name='bruno', email='bruno@example.com', code='', **hdr):
        c = (app or self.app).test_client()
        r = c.post('/registrati', headers={**HDR, **hdr}, data={'username': name, 'email': email, 'invito': code,
                                                                'password': 'password1', 'password2': 'password1'})
        return c, r

    def invite(self, **kw):
        with finance_db(user_id=0) as conn:
            code = accounts.new_invite(conn, 'prova', **kw)
            conn.commit()
        return code

    # ── sessioni ──
    def test_logout_annulla_il_cookie_copiato(self):
        c, _ = self.login()
        cookie = c.get_cookie('session').value
        thief = self.app.test_client()
        thief.set_cookie('session', cookie)
        self.assertEqual(thief.get('/').status_code, 200)
        c.get('/logout')
        self.assertEqual(thief.get('/').status_code, 302)

    def test_cambio_password_chiude_gli_altri(self):
        a, _ = self.login()
        b, _ = self.login()
        r = a.post('/impostazioni/account/password', headers=HDR, data={
            'current_password': 'password-anna', 'new_password': 'nuova-password', 'new_password2': 'nuova-password'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual((a.get('/').status_code, b.get('/').status_code), (200, 302))
        self.assertEqual(self.sql('SELECT COUNT(*) FROM sessions'), [(1,)])

    def test_esci_dagli_altri_dispositivi(self):
        self.sql("INSERT INTO users (username, password_hash) VALUES ('bruno', ?)", HASH)
        a, _ = self.login()
        b, _ = self.login()
        other, _ = self.login(user='bruno')
        self.assertIn('Esci dagli altri dispositivi', a.get('/impostazioni?tab=account').get_data(as_text=True))
        a.post('/impostazioni/account/sessioni', headers=HDR)
        self.assertEqual([x.get('/').status_code for x in (a, b, other)], [200, 302, 200])

    def test_sessione_scade_senza_visite(self):
        c, _ = self.login()
        day = 86400
        self.sql('UPDATE sessions SET last_seen=?', time.time() - 29 * day)
        self.assertEqual(c.get('/').status_code, 200)                       # e la visita la rinnova
        self.assertGreater(self.sql('SELECT last_seen FROM sessions')[0][0], time.time() - 60)
        self.sql('UPDATE sessions SET last_seen=?', time.time() - 31 * day)
        self.assertEqual(c.get('/').status_code, 302)

    def test_nel_database_solo_impronte(self):
        c, _ = self.login()
        with c.session_transaction() as s:
            sid = s['sid']
        self.assertNotIn(sid, str(self.sql('SELECT * FROM sessions')))
        code = self.invite()
        self.assertNotIn(code, str(self.sql('SELECT * FROM invites')))

    # ── limiti ai tentativi ──
    def test_x_forwarded_for_falso(self):
        def attempts(app, header):
            return [self.login(app, f'u{i}', 'x', **{'X-Forwarded-For': header(i)})[1] for i in range(7)]
        # senza proxy fidati l'intestazione non conta nulla
        self.assertEqual(attempts(self.app, lambda i: f'9.9.9.{i}')[-1], 429)
        self.sql('DELETE FROM login_attempts')
        # con un proxy conta solo l'ultimo indirizzo, quello scritto dal proxy
        proxied = self.make(TRUSTED_PROXIES='1')
        self.assertEqual(attempts(proxied, lambda i: f'9.9.9.{i}, 5.5.5.5')[-1], 429)
        self.sql('DELETE FROM login_attempts')
        self.assertNotIn(429, attempts(proxied, lambda i: f'9.9.9.9, 5.5.5.{i}'))
        self.sql('DELETE FROM login_attempts')
        # IPv6: conta la rete /64
        self.assertEqual(attempts(proxied, lambda i: f'2001:db8:1:1::{i}')[-1], 429)

    def test_password_sbagliate_in_impostazioni(self):
        c, _ = self.login()
        data = {'current_password': 'no', 'new_password': 'abcdefgh1', 'new_password2': 'abcdefgh1'}
        msgs = [c.post('/impostazioni/account/password', data=data, headers=AJAX).get_data(as_text=True) for _ in range(7)]
        self.assertIn('Password errata', msgs[4])
        self.assertIn('Troppi tentativi', msgs[5])
        # bloccata anche quella giusta e anche le altre operazioni con la password
        r = c.post('/impostazioni/account/elimina', data={'password': 'password-anna', 'username': 'anna', 'confirm': '1'}, headers=AJAX)
        self.assertIn('Troppi tentativi', r.get_data(as_text=True))
        self.sql('UPDATE login_attempts SET ts = ts - 1000')
        data['current_password'] = 'password-anna'
        self.assertNotIn('Troppi', c.post('/impostazioni/account/password', data=data, headers=AJAX).get_data(as_text=True))
        self.assertEqual(self.login(pw='abcdefgh1')[1], 302)

    def test_richieste_troppo_grandi(self):
        c, _ = self.login()
        r = c.post('/impostazioni/importa', headers=HDR, data={'tipo': 'spese', 'file': (io.BytesIO(b'a' * 4_000_000), 'a.csv')})
        self.assertEqual(r.status_code, 413)

    # ── inviti e registrazione ──
    def test_registrazione_solo_con_invito(self):
        self.assertIn('invito non è valido', self.register()[1].get_data(as_text=True))
        # senza invito non si scopre quali email sono registrate
        self.assertNotIn('già usato', self.register(email='anna@example.com')[1].get_data(as_text=True).replace('o è già stato usato', ''))
        code = self.invite()
        page = self.app.test_client().get(f'/registrati?invito={code}').get_data(as_text=True)
        self.assertIn(code, page)
        self.assertEqual(self.register(code=code)[1].status_code, 302)
        self.assertIn('invito non è valido', self.register(name='carlo', email='c@example.com', code=code)[1].get_data(as_text=True))
        self.assertEqual(self.sql('SELECT used_by FROM invites'), [('bruno',)])

    def test_un_errore_nel_modulo_non_consuma_l_invito(self):
        code = self.invite()
        r = self.register(name='x', code=code)[1].get_data(as_text=True)
        self.assertIn('3-40 caratteri', r)
        self.assertIn(code, r)
        self.assertEqual(self.register(code=code)[1].status_code, 302)

    def test_invito_scaduto_e_modi(self):
        code = self.invite()
        self.sql('UPDATE invites SET expires=?', time.time() - 1)
        self.assertEqual(self.register(code=code)[1].status_code, 200)
        self.assertEqual(self.register(self.make(REGISTRATION_OPEN='1'))[1].status_code, 302)
        self.assertIn('/login', self.register(self.make(REGISTRATION_OPEN='0'), 'dario', 'd@example.com')[1].headers['Location'])

    # ── pulizia ──
    def test_pulizia(self):
        self.sql("INSERT INTO users (username, password_hash, email, email_verified, created_at) VALUES "
                 "('vecchio', 'x', 'v@example.com', 0, datetime('now', '-8 days')), ('nuovo', 'x', 'n@example.com', 0, datetime('now', '-6 days')),"
                 "('senza', 'x', '', 0, datetime('now', '-900 days'))")
        self.sql("UPDATE users SET created_at=datetime('now', '-900 days') WHERE username='anna'")
        uid = self.sql("SELECT id FROM users WHERE username='vecchio'")[0][0]
        self.sql("INSERT INTO category (user_id, type, category) VALUES (?, 'extra', 'Sua')", uid)
        self.assertEqual(accounts.cleanup(), ['vecchio'])
        self.assertEqual({u for u, in self.sql("SELECT username FROM users WHERE password_hash != ''")} - {'anna', 'nuovo', 'senza'}, set())
        self.assertEqual(self.sql('SELECT COUNT(*) FROM category WHERE user_id=?', uid), [(0,)])

    def test_cambiare_email_non_espone_alla_pulizia(self):
        self.sql("UPDATE users SET created_at=datetime('now', '-900 days')")
        c, _ = self.login()
        n = len(mailer.OUTBOX)
        r = c.post('/impostazioni/account/email', data={'email': 'altra@example.com', 'password': 'password-anna'}, headers=HDR)
        self.assertEqual((r.status_code, len(mailer.OUTBOX)), (302, n + 1))
        self.assertEqual(accounts.cleanup(), [])
        self.assertEqual(c.get('/').status_code, 200)

    def test_eliminare_l_account_non_lascia_nulla(self):
        code = self.invite()
        self.register(code=code)
        uid = self.sql("SELECT id FROM users WHERE username='bruno'")[0][0]
        accounts.delete_user(uid)
        for table, in self.sql("SELECT name FROM sqlite_master WHERE type='table'"):
            cols = [c[1] for c in self.sql(f'PRAGMA table_info({table})')]
            if 'user_id' in cols:
                self.assertIn(table, accounts.USER_TABLES)
                self.assertEqual(self.sql(f'SELECT COUNT(*) FROM {table} WHERE user_id=?', uid), [(0,)], table)
        self.assertNotIn('bruno', str(self.sql('SELECT * FROM invites')))

    # ── pagine ──
    def test_codice_iniettato_nella_tabella(self):
        c, _ = self.login()
        c.post('/impostazioni/add_category', data={'name': XSS[:40], 'type': 'extra'}, headers=HDR)
        c.post('/input', headers=HDR, data={'action': 'add_expense', 'date': '2026-12-01', 'euro': '5',
                                            'category': XSS[:40], 'description': XSS})
        self.assertEqual(self.sql('SELECT COUNT(*) FROM expenses'), [(1,)])
        for url in ('/', '/?vista=anno', '/elenco', '/monitor', '/input', '/previste', '/patrimonio', '/impostazioni'):
            self.assertNotIn('</script><script>alert', c.get(url).get_data(as_text=True), url)

    def test_intestazioni_e_nonce(self):
        c, _ = self.login()
        for client, url in ((c, '/'), (c, '/monitor'), (c, '/patrimonio'), (c, '/impostazioni?tab=account'), (c, '/previste'),
                            (c, '/input'), (c, '/elenco'), (c, '/guida'), (c, '/non-esiste'), (self.app.test_client(), '/login'),
                            (self.app.test_client(), '/privacy')):
            r = client.get(url)
            csp, html = r.headers['Content-Security-Policy'], r.get_data(as_text=True)
            nonce = re.search(r"script-src 'self' 'nonce-([^']+)'", csp).group(1)
            self.assertNotIn("script-src 'self' 'unsafe", csp)
            for tag in re.findall(r'<script\b[^>]*>', html):
                self.assertTrue(f'nonce="{nonce}"' in tag or 'src="/static/' in tag or 'application/json' in tag, (url, tag))
            self.assertIsNone(re.search(r'<[^>]*\son[a-z]+="|javascript:', html), url)
            self.assertNotRegex(html, r'(src|href)="https?://(fonts|cdn)')
            self.assertEqual((r.headers['X-Frame-Options'], r.headers['Cache-Control']), ('DENY', 'no-store'))
            self.assertNotIn('Strict-Transport-Security', r.headers)
        self.assertNotEqual(c.get('/').headers['Content-Security-Policy'], c.get('/').headers['Content-Security-Policy'])
        r = self.make(TRUSTED_PROXIES='1').test_client().get('/login', headers={'X-Forwarded-Proto': 'https'})
        self.assertIn('Strict-Transport-Security', r.headers)
        self.assertNotIn('no-store', self.app.test_client().get('/static/css/style.css').headers['Cache-Control'])

    def test_pagine_pubbliche(self):
        c = self.app.test_client()
        self.assertEqual(c.get('/salute').get_data(as_text=True), 'ok')
        with mock.patch.dict(os.environ, {'PRIVACY_OWNER': 'Tizio Caio', 'PRIVACY_EMAIL': 'privacy@example.com'}):
            page = c.get('/privacy').get_data(as_text=True)
        self.assertIn('Tizio Caio', page)
        self.assertIn('mailto:privacy@example.com', page)

    def test_script_invito(self):
        env = {**os.environ, 'FINANCE_DB': self.db, 'APP_BASE_URL': 'https://conti.example.com'}
        run = lambda *a: subprocess.run([sys.executable, 'scripts/invite.py', *a], cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout
        code = re.search(r'https://conti\.example\.com/registrati\?invito=(\S+)', run('Marco')).group(1)
        self.assertEqual(self.register(code=code)[1].status_code, 302)
        self.assertIn('usato da bruno', run('--list'))


if __name__ == '__main__':
    unittest.main()
