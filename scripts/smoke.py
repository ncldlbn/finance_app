"""Prova di fumo: l'app regge pagine, endpoint e input sbagliati?

    python scripts/smoke.py

Crea un database di esempio temporaneo (mai quello vero), avvia l'app in modalità locale e controlla che:
  1. ogni pagina e ogni endpoint JSON risponda senza errori del server (5xx), con dati e a database vuoto;
  2. input malformati (date inesistenti, importi infiniti, parametri non numerici, id inesistenti…) NON
     provochino errori 500 e NON sporchino il database;
  3. le migrazioni portino un database vuoto all'ultima versione;
  4. ISOLAMENTO TRA UTENTI: con due utenti e un account demo, nessuno vede né modifica dati altrui (pagine,
     endpoint JSON, esportazione, modifica/eliminazione per id), l'account demo è in sola lettura, l'accesso è
     obbligatorio, le richieste da altri siti sono rifiutate e il login ha un limite di tentativi.
Esce con codice 1 se qualcosa non va (è quello che esegue la CI). Non sostituisce una suite di test dei
calcoli: controlla solo che niente si rompa.
"""
import os
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print('  FALLITO:', msg)


def make_app(db_path):
    os.environ.update(FINANCE_DB=db_path, FINANCE_LOCAL='1', LOG_DIR=os.path.join(os.path.dirname(db_path), 'logs'),
                      REGISTRATION_OPEN='1')
    for mod in [m for m in sys.modules if m in ('app', 'db', 'config', 'migrations') or m.startswith('blueprints')]:
        del sys.modules[mod]                       # ricarica con il nuovo FINANCE_DB
    from app import create_app
    app = create_app()
    app.config['TESTING'] = False                  # le eccezioni devono passare dai gestori d'errore (500), non propagarsi
    return app


PAGES = ['/', '/?vista=anno', '/?vista=mese&mese=2025-07', '/?vista=anno&anno=2025', '/?vista=mese&mese=1990-01',
         '/?vista=mese&mese=2999-12', '/?vista=mese&mese=abc', '/?vista=anno&anno=xyz', '/input', '/input?tab=entrate', '/input?tab=patrimonio', '/input?tab=ricorrenti', '/elenco', '/elenco?tab=entrate',
         '/monitor', '/patrimonio', '/previste', '/previste?n=12', '/impostazioni', '/impostazioni?tab=budget', '/impostazioni?tab=patrimonio', '/impostazioni?tab=dati', '/impostazioni?tab=tema', '/impostazioni?tab=categorie',
         '/impostazioni?tab=account', '/impostazioni?tab=zzz', '/impostazioni/export/patrimonio.csv', '/guida', '/elenco/export.csv?tab=spese',
         '/elenco/export.csv?tab=entrate']

MALFORMED_GET = ['/elenco?page_s=abc', '/elenco?page_s=-5', '/elenco?page_s=99999999', '/elenco?anno=abc&mese=zz', '/patrimonio?page=abc',
                 '/previste?start=2026-13', '/previste?n=99', '/impostazioni?anno=abc',
                 '/elenco/export.csv?tab=entrate&anno_e=abc', '/non-esiste', '/grafici', '/grafici/dati/andamento']
MALFORMED_POST = [
    ('/input', {'action': 'add_expense', 'date': '', 'euro': '1', 'category': ''}),
    ('/input', {'action': 'add_expense', 'date': '2026-13-45', 'euro': '1', 'category': 'Cibo'}),
    ('/input', {'action': 'add_expense', 'date': '2026-01-01', 'euro': '1e999', 'category': 'Cibo'}),
    ('/input', {'action': 'add_expense', 'date': '2026-01-01', 'euro': 'nan', 'category': 'Cibo'}),
    ('/input', {'action': 'add_expense', 'date': '2026-01-01', 'euro': '5', 'category': 'NonEsiste'}),
    ('/input', {'action': 'add_income', 'date': 'oggi', 'euro': 'nan'}),
    ('/input', {'action': 'add_patrimonio', 'anno': 'abc', 'mese': '13'}),
    ('/input', {'action': 'add_patrimonio', 'anno': '2026', 'mese': '13'}),
    ('/input', {'action': 'edit_recurring', 'id': 'abc'}),
    ('/input', {'action': 'delete_recurring', 'id': '99999'}),
    ('/input', {'action': 'toggle_recurring', 'id': '1', 'active': 'x'}),
    ('/input', {'action': 'add_recurring', 'day_of_month': 'abc', 'euro': '1'}),
    ('/input', {'action': 'azione-sconosciuta'}),
    ('/impostazioni/budget', {'year': 'abc', 'essential_value': 'x', 'extra_value': '-5', 'savings_value': '1e999'}),
    ('/impostazioni/add_category', {'name': '', 'type': 'zzz'}),
    ('/previste/add', {'month': '2026-13', 'euro': 'abc', 'description': 'x'}),
    ('/previste/99999/convert', {}),
    ('/previste/99999/edit', {'month': '2026-11', 'euro': '5', 'description': 'x'}),
    ('/previste/1/edit', {'month': '2026-11', 'euro': '1.500', 'description': 'x'}),
    ('/input', {'action': 'add_expense', 'date': '2026-01-01', 'euro': '1.500', 'category': 'Cibo'}),
    ('/elenco/expense/99999/edit', {'date': 'x', 'euro': 'abc', 'category': 'x'}),
    ('/elenco/expense/1/edit', {'date': '2026-01-01', 'euro': 'abc', 'category': 'Cibo'}),
    ('/patrimonio/2026/13/edit', {'liq_1': '5'}),
    ('/patrimonio/2026/3/edit', {'liq_1': 'abc'}),
    ('/patrimonio/1/1/delete', {}),
    ('/impostazioni/patrimonio', {'label_liq_1': 'x' * 500, 'preset': 'boh'}),
]


HDR = {'Origin': 'http://localhost'}                  # il client di prova risponde come host "localhost"


def make_users(db):
    """Due utenti normali (anna, bruno) con dati contrassegnati da stringhe uniche, più un account demo."""
    import demo_data
    import migrations
    from werkzeug.security import generate_password_hash
    migrations.migrate(db, log=lambda *_: None)
    conn = sqlite3.connect(db)
    ids = {}
    for name, marker in (('anna', 'AAAA'), ('bruno', 'BBBB'), ('demo', None)):
        cur = conn.execute('INSERT INTO users (username, password_hash, is_demo) VALUES (?,?,?)',
                           (name, generate_password_hash(f'password-di-{name}'), int(name == 'demo')))
        uid = ids[name] = cur.lastrowid
        if name == 'demo':
            demo_data.populate(conn, uid)
            conn.execute('UPDATE users SET data_date=? WHERE id=?', (__import__('datetime').date.today().isoformat(), uid))
            continue
        demo_data.seed_categories(conn, uid)
        conn.execute('INSERT INTO category (user_id, type, category) VALUES (?, "extra", ?)', (uid, f'Cat{marker}'))
        conn.execute('INSERT INTO expenses (date, user_id, euro, description, category, type) VALUES (?,?,?,?,?,?)',
                     ('2026-03-05', uid, 11.11, f'Spesa{marker}', f'Cat{marker}', 'extra'))
        conn.execute('INSERT INTO incomes (date, user_id, euro, description) VALUES (?,?,?,?)', ('2026-03-01', uid, 2222.0, f'Entrata{marker}'))
        conn.execute('INSERT INTO wealth_values (user_id, anno, mese, slot, value) VALUES (?,?,?,?,?)', (uid, 2026, 3, 'liq_1', 33333.0 if marker == 'AAAA' else 44444.0))
        conn.execute('INSERT INTO wealth_slots (user_id, slot, label, visible) VALUES (?,?,?,1)', (uid, 'liq_1', f'Conto{marker}'))
        conn.execute('INSERT INTO recurring_expenses (user_id, day_of_month, euro, type, category, description) VALUES (?,?,?,?,?,?)',
                     (uid, 7, 9.0, 'extra', f'Cat{marker}', f'Ricorrente{marker}'))
        conn.execute('INSERT INTO planned_expenses (user_id, month, euro, description, category, due_date) VALUES (?,?,?,?,?,?)',
                     (uid, '2026-11', 55.0, f'Prevista{marker}', f'Cat{marker}', ''))
        conn.execute('INSERT INTO budgets (user_id, year, kind, value, period) VALUES (?,?,?,?,?)', (uid, 2026, 'extra', 12345.0 if marker == 'AAAA' else 54321.0, 'annuale'))
    conn.commit()
    conn.close()
    return ids


def login(app, username, password):
    c = app.test_client()
    r = c.post('/login', data={'username': username, 'password': password}, headers=HDR)
    return c, r


def isolation_section():
    print('4. Utenti, accesso e isolamento')
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, 'multi.db')
    make_app(db)                                     # crea lo schema (modalità locale, nessun utente)
    ids = make_users(db)
    app = make_app(db)
    anon = app.test_client()

    # 4a. senza accesso non si vede nulla
    for u in PAGES:
        r = anon.get(u)
        check(r.status_code == 302 and '/login' in r.headers.get('Location', ''), f'senza accesso {u} dovrebbe rimandare al login ({r.status_code})')
    check(anon.post('/input', data={'action': 'add_income', 'date': '2026-01-01', 'euro': '1'}, headers=HDR).status_code == 302, 'POST senza accesso')

    # 4b. login: errori, limite di tentativi, accesso corretto
    c_anna, r = login(app, 'Anna', 'password-di-anna')                    # il nome utente non distingue le maiuscole
    check(r.status_code == 302 and c_anna.get('/').status_code == 200, 'login di anna')
    for _ in range(5):
        login(app, 'bruno', 'sbagliata')
    check(login(app, 'bruno', 'password-di-bruno')[1].status_code == 429, 'dopo 5 errori il login deve rispondere 429')
    with sqlite3.connect(db) as conn:
        conn.execute('DELETE FROM login_attempts')
    c_bruno, r = login(app, 'bruno', 'password-di-bruno')
    check(r.status_code == 302 and c_bruno.get('/').status_code == 200, 'login di bruno')
    check(login(app, 'nessuno', 'x')[1].status_code == 200, 'utente inesistente: errore, non 500')

    # 4c. ognuno vede solo i propri dati
    read_pages = ['/elenco', '/elenco?tab=entrate', '/elenco?desc=Spesa', '/elenco/export.csv?tab=spese', '/elenco/export.csv?tab=entrate',
                  '/patrimonio', '/previste', '/previste?start=2026-11', '/input', '/input?tab=ricorrenti', '/impostazioni?tab=budget&anno=2026',
                  '/monitor', '/', '/?vista=anno&anno=2026', '/?vista=mese&mese=2026-01']
    for me, other, mk_me, mk_other in ((c_anna, c_bruno, 'AAAA', 'BBBB'), (c_bruno, c_anna, 'BBBB', 'AAAA')):
        for u in read_pages:
            body = me.get(u).get_data(as_text=True)
            check(mk_other not in body, f'«{u}» mostra dati dell\'altro utente ({mk_other})')
    seen = c_anna.get('/elenco?desc=Spesa').get_data(as_text=True)
    check('SpesaAAAA' in seen, "anna non vede la propria spesa (il test non sarebbe significativo)")
    check('33333' in c_anna.get('/patrimonio').get_data(as_text=True) and '44444' not in c_anna.get('/patrimonio').get_data(as_text=True), 'patrimonio di anna')
    for me, mine, theirs, name in ((c_anna, '12345', '54321', 'anna'), (c_bruno, '54321', '12345', 'bruno')):
        page = me.get('/impostazioni?tab=budget&anno=2026').get_data(as_text=True)
        check(mine in page and theirs not in page, f'budget di {name} nelle Impostazioni')
        dash = me.get('/?vista=anno&anno=2026').get_data(as_text=True)      # budget extra nella finestra del Bilancio
        fmt = lambda v: f"{int(v):,}".replace(',', '.')
        check(fmt(mine) in dash and fmt(theirs) not in dash, f'budget extra di {name} nella Dashboard')

    # 4d. nessuna scrittura sui dati altrui, nemmeno indovinando gli id
    def rows(table, uid):
        with sqlite3.connect(db) as conn:
            return conn.execute(f'SELECT * FROM {table} WHERE user_id=? ORDER BY id', (uid,)).fetchall()
    tables = ['expenses', 'incomes', 'wealth_values', 'wealth_slots', 'recurring_expenses', 'planned_expenses', 'category', 'budgets']
    no_id = ('budgets', 'wealth_values', 'wealth_slots')

    def snapshot(uid):
        with sqlite3.connect(db) as conn:
            return {t: conn.execute(f'SELECT * FROM {t} WHERE user_id=?', (uid,)).fetchall() for t in tables}
    anna_before = snapshot(ids['anna'])
    with sqlite3.connect(db) as conn:
        a = {t: [r[0] for r in conn.execute(f'SELECT id FROM {t} WHERE user_id=?', (ids['anna'],)) ] for t in tables if t not in no_id}
    for eid in a['expenses']:
        c_bruno.post(f'/elenco/expense/{eid}/delete', headers=HDR)
        c_bruno.post(f'/elenco/expense/{eid}/edit', data={'date': '2026-01-01', 'euro': '1', 'category': 'Casa'}, headers=HDR)
    for iid in a['incomes']:
        c_bruno.post(f'/elenco/income/{iid}/delete', headers=HDR)
        c_bruno.post(f'/elenco/income/{iid}/edit', data={'date': '2026-01-01', 'euro': '1'}, headers=HDR)
    c_bruno.post('/patrimonio/2026/3/delete', headers=HDR)
    c_bruno.post('/patrimonio/2026/3/edit', data={'liq_1': '1'}, headers=HDR)
    c_bruno.post('/impostazioni/patrimonio', data={'label_liq_1': 'hack'}, headers=HDR)
    for rid in a['recurring_expenses']:
        c_bruno.post('/input', data={'action': 'delete_recurring', 'id': rid}, headers=HDR)
        c_bruno.post('/input', data={'action': 'toggle_recurring', 'id': rid, 'active': '0'}, headers=HDR)
        c_bruno.post('/input', data={'action': 'edit_recurring', 'id': rid, 'day_of_month': '1', 'euro': '1', 'category': 'Casa'}, headers=HDR)
        c_bruno.post('/input', data={'action': 'confirm_recurring', 'rule_ids': rid}, headers=HDR)
    for pid in a['planned_expenses']:
        c_bruno.post(f'/previste/{pid}/delete', headers=HDR)
        c_bruno.post(f'/previste/{pid}/convert', headers=HDR)
    for pid in a['planned_expenses']:
        c_bruno.post(f'/previste/{pid}/edit', data={'month': '2026-11', 'euro': '999', 'description': 'rubata'}, headers=HDR)
    check(anna_before == snapshot(ids['anna']), 'bruno è riuscito a modificare o eliminare dati di anna')
    # ... e le scritture proprie finiscono solo sul proprio utente
    bruno_exp = len(rows('expenses', ids['bruno']))
    c_bruno.post('/input', data={'action': 'add_expense', 'date': '2026-04-01', 'euro': '3', 'category': 'CatBBBB', 'description': 'nuova'}, headers=HDR)
    check(len(rows('expenses', ids['bruno'])) == bruno_exp + 1 and anna_before == snapshot(ids['anna']), 'una spesa di bruno deve finire solo a bruno')
    c_bruno.post('/impostazioni/budget', data={'year': '2026', 'essential_value': '1', 'extra_value': '7', 'savings_value': '1'}, headers=HDR)
    check(anna_before == snapshot(ids['anna']), 'il budget di bruno ha cambiato quello di anna')
    c_bruno.post('/impostazioni/add_category', data={'name': 'CatBRUNO2', 'type': 'extra'}, headers=HDR)
    check('CatBRUNO2' not in c_anna.get('/input').get_data(as_text=True), 'la categoria di bruno compare ad anna')
    # una spesa di anna non può usare una categoria di bruno (le categorie sono per utente)
    check(anna_before == snapshot(ids['anna']) and c_anna.post('/input', data={'action': 'add_expense', 'date': '2026-04-01', 'euro': '3', 'category': 'CatBBBB'}, headers=HDR).status_code == 302
          and not any(r[5] == 'CatBBBB' for r in rows('expenses', ids['anna'])), "anna ha usato una categoria di bruno")

    # 4e. richieste da altri siti
    before = snapshot(ids['anna'])
    r = c_anna.post('/input', data={'action': 'add_income', 'date': '2026-05-05', 'euro': '77'}, headers={'Origin': 'http://sito-malevolo.example'})
    check(r.status_code == 400 and snapshot(ids['anna']) == before, 'una richiesta con Origin estraneo deve essere rifiutata')

    # 4f. account demo: dati propri, sola lettura
    c_demo, r = login(app, 'demo', 'password-di-demo')
    check(r.status_code == 302, 'login demo')
    body = c_demo.get('/elenco').get_data(as_text=True)
    check('AAAA' not in body and 'BBBB' not in body and 'Affitto' in body, "l'account demo vede dati che non sono i suoi")
    demo_before = snapshot(ids['demo'])
    for u, d in (('/input', {'action': 'add_expense', 'date': '2026-04-01', 'euro': '3', 'category': 'Cibo'}),
                 ('/input', {'action': 'add_income', 'date': '2026-04-01', 'euro': '3'}),
                 ('/impostazioni/budget', {'year': '2026', 'essential_value': '1', 'extra_value': '1', 'savings_value': '1'}),
                 ('/impostazioni/add_category', {'name': 'NuovaDemo', 'type': 'extra'}),
                 ('/previste/add', {'month': '2026-12', 'euro': '5', 'description': 'x'})):
        r = c_demo.post(u, data=d, headers=HDR)
        check(r.status_code == 302, f'demo: POST {u} dovrebbe rimandare con un avviso')
    r = c_demo.post('/input', data={'action': 'add_income', 'date': '2026-04-01', 'euro': '3'}, headers={**HDR, 'X-Requested-With': 'XMLHttpRequest'})
    check(r.status_code == 403, 'demo: una richiesta XHR di scrittura deve dare 403')
    check(snapshot(ids['demo']) == demo_before, "l'account demo ha scritto dati")
    # i dati demo si rinnovano ogni giorno: con una data vecchia vengono rigenerati al login
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE users SET data_date='2000-01-01' WHERE id=?", (ids['demo'],))
        conn.execute('DELETE FROM expenses WHERE user_id=?', (ids['demo'],))
    login(app, 'demo', 'password-di-demo')
    check(len(rows('expenses', ids['demo'])) > 100, 'i dati demo non sono stati rigenerati al login')
    check(snapshot(ids['anna']) == before, "il rinnovo dei dati demo ha toccato altri utenti")

    # 4g. cambiare la password invalida le sessioni di quell'utente
    from werkzeug.security import generate_password_hash
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE users SET password_hash=? WHERE id=?', (generate_password_hash('nuova-password-1'), ids['bruno']))
    r = c_bruno.get('/elenco')
    check(r.status_code == 302 and '/login' in r.headers['Location'], 'la sessione di bruno doveva decadere dopo il cambio password')


def email_section():
    """Registrazione con email, verifica, login con email, recupero e cambio della password, cambio dell'email."""
    print('5. Email: registrazione, verifica, recupero della password')
    import re as _re
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, 'email.db')
    make_users(db)                                   # utenti con password: niente accesso automatico
    app = make_app(db)
    import mailer
    mailer.OUTBOX.clear()
    link_of = lambda mail: _re.search(r'https?://\S+', mail['text']).group(0)
    path_of = lambda url: '/' + url.split('/', 3)[3]

    c = app.test_client()
    r = c.post('/registrati', data={'username': 'carla', 'email': 'Carla@Example.com', 'password': 'password-carla',
                                    'password2': 'password-carla'}, headers=HDR)
    check(r.status_code == 302 and '/verifica-email' in r.headers['Location'], f'registrazione con email ({r.status_code})')
    check(len(mailer.OUTBOX) == 1 and mailer.OUTBOX[-1]['to'] == 'carla@example.com', 'email di verifica (indirizzo in minuscolo)')
    r = c.get('/elenco')
    check(r.status_code == 302 and '/verifica-email' in r.headers['Location'], 'prima della verifica si vede solo la pagina di verifica')
    check(c.post('/input', data={'action': 'add_income', 'date': '2026-01-01', 'euro': '5'}, headers=HDR).status_code == 302
          and sqlite3.connect(db).execute("SELECT COUNT(*) FROM incomes WHERE user_id=(SELECT id FROM users WHERE username='carla')").fetchone()[0] == 0,
          'prima della verifica non si scrive nulla')
    r = app.test_client().post('/registrati', data={'username': 'carla2', 'email': 'CARLA@example.com', 'password': 'xxxxxxxxxx',
                                                    'password2': 'xxxxxxxxxx'}, headers=HDR)
    check(r.status_code == 200 and 'già usato' in r.get_data(as_text=True), 'email già usata (maiuscole diverse)')
    r = app.test_client().post('/registrati', data={'username': 'dario', 'email': 'non-una-email', 'password': 'xxxxxxxxxx',
                                                    'password2': 'xxxxxxxxxx'}, headers=HDR)
    check(r.status_code == 200 and 'non valido' in r.get_data(as_text=True), 'email non valida rifiutata')
    verify = path_of(link_of(mailer.OUTBOX[-1]))
    check(app.test_client().get(verify).status_code == 302, 'link di verifica (anche senza sessione)')
    row = sqlite3.connect(db).execute("SELECT email, email_verified FROM users WHERE username='carla'").fetchone()
    check(row == ('carla@example.com', 1), f'email verificata: {row}')
    check(c.get('/elenco').status_code == 200, 'dopo la verifica l\'app si apre')
    app.test_client().get(verify)
    check(sqlite3.connect(db).execute("SELECT COUNT(*) FROM auth_tokens WHERE used=0").fetchone()[0] == 0, 'il link di verifica vale una volta')

    c2, r = login(app, 'CARLA@example.com', 'password-carla')
    check(r.status_code == 302 and c2.get('/elenco').status_code == 200, 'accesso con l\'email')

    # recupero della password
    n = len(mailer.OUTBOX)
    body_unknown = app.test_client().post('/password-dimenticata', data={'ident': 'nessuno@example.com'}, headers=HDR).get_data(as_text=True)
    body_known = app.test_client().post('/password-dimenticata', data={'ident': 'carla'}, headers=HDR).get_data(as_text=True)
    check(len(mailer.OUTBOX) == n + 1, 'email di recupero solo per l\'account esistente')
    strip = lambda b: _re.sub(r'nonce="[^"]*"', '', _re.sub(r'\s+', ' ', b))
    check(strip(body_unknown) == strip(body_known), 'la risposta non rivela se l\'account esiste')
    reset = path_of(link_of(mailer.OUTBOX[-1]))
    check(app.test_client().get(reset).status_code == 200, 'pagina della nuova password')
    r = app.test_client().post(reset, data={'password': 'nuova-pw-carla', 'password2': 'diversa-pw'}, headers=HDR)
    check(r.status_code == 200 and 'non coincidono' in r.get_data(as_text=True), 'password diverse rifiutate (il link resta valido)')
    r = app.test_client().post(reset, data={'password': 'nuova-pw-carla', 'password2': 'nuova-pw-carla'}, headers=HDR)
    check(r.status_code == 302, 'password reimpostata')
    check(c2.get('/elenco').status_code == 302, 'dopo il recupero le sessioni aperte decadono')
    check(login(app, 'carla', 'password-carla')[1].status_code == 200, 'la vecchia password non vale più')
    check(login(app, 'carla', 'nuova-pw-carla')[1].status_code == 302, 'la nuova password vale')
    r = app.test_client().post(reset, data={'password': 'altra-pw-carla', 'password2': 'altra-pw-carla'}, headers=HDR)
    check(r.status_code == 400, 'il link di recupero vale una volta')
    check(app.test_client().get('/password-nuova/codice-inventato').status_code == 400, 'link inventato rifiutato')
    app.test_client().post('/password-dimenticata', data={'ident': 'carla@example.com'}, headers=HDR)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE auth_tokens SET expires=1 WHERE kind='reset' AND used=0")
    check(app.test_client().get(path_of(link_of(mailer.OUTBOX[-1]))).status_code == 400, 'link scaduto rifiutato')
    # troppe richieste dallo stesso indirizzo
    codes = [app.test_client().post('/password-dimenticata', data={'ident': 'x'}, headers=HDR).status_code for _ in range(7)]
    check(429 in codes, f'limite alle richieste di recupero ({codes})')
    with sqlite3.connect(db) as conn:
        conn.execute('DELETE FROM login_attempts')

    # cambio dell'email dalle Impostazioni: l'indirizzo cambia solo dopo la conferma
    c3, _ = login(app, 'carla', 'nuova-pw-carla')
    r = c3.post('/impostazioni/account/email', data={'email': 'carla.nuova@example.com', 'password': 'nuova-pw-carla'}, headers=HDR)
    check(r.status_code == 302 and mailer.OUTBOX[-1]['to'] == 'carla.nuova@example.com', 'link al nuovo indirizzo')
    email_now = sqlite3.connect(db).execute("SELECT email FROM users WHERE username='carla'").fetchone()[0]
    check(email_now == 'carla@example.com', 'prima della conferma resta l\'indirizzo vecchio')
    c3.get(path_of(link_of(mailer.OUTBOX[-1])))
    email_now = sqlite3.connect(db).execute("SELECT email FROM users WHERE username='carla'").fetchone()[0]
    check(email_now == 'carla.nuova@example.com', f'dopo la conferma: {email_now}')
    r = c3.post('/impostazioni/account/email', data={'email': 'altro@example.com', 'password': 'sbagliata'}, headers=HDR)
    check(sqlite3.connect(db).execute("SELECT COUNT(*) FROM auth_tokens WHERE email='altro@example.com'").fetchone()[0] == 0,
          'senza la password giusta l\'email non cambia')
    # un utente senza email (vecchi account) non è bloccato e vede la pagina dell'account
    ca, r = login(app, 'anna', 'password-di-anna')
    check(ca.get('/').status_code == 200 and 'Nessun indirizzo email' in ca.get('/impostazioni?tab=account').get_data(as_text=True),
          'account senza email: nessun blocco, invito ad aggiungerla')


def main():
    from make_demo_db import main as make_demo
    tmp = tempfile.mkdtemp()
    demo = os.path.join(tmp, 'demo.db')
    make_demo(demo)

    print('1. Pagine ed endpoint con dati')
    c = make_app(demo).test_client()
    for u in PAGES:
        check(c.get(u).status_code < 500, f'GET {u}')

    print('2. Input malformati')
    before = sqlite3.connect(demo).execute('SELECT (SELECT COUNT(*) FROM expenses), (SELECT COUNT(*) FROM incomes), '
                                           '(SELECT COUNT(*) FROM wealth_values)').fetchone()
    for u in MALFORMED_GET:
        check(c.get(u).status_code < 500, f'GET {u}')
    for u, data in MALFORMED_POST:
        r = c.post(u, data=data)
        check(r.status_code < 500, f'POST {u} {data}')
    after = sqlite3.connect(demo).execute('SELECT (SELECT COUNT(*) FROM expenses), (SELECT COUNT(*) FROM incomes), '
                                          '(SELECT COUNT(*) FROM wealth_values)').fetchone()
    check(before == after, f'gli input non validi hanno modificato il database: {before} -> {after}')
    bad = sqlite3.connect(demo).execute("SELECT COUNT(*) FROM expenses WHERE euro > 1e9 OR date NOT GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]'").fetchone()[0]
    check(bad == 0, f'{bad} spese con data o importo assurdi nel database')

    print('3. Una spesa valida viene inserita (e il tipo segue la categoria)')
    r = c.post('/input', data={'action': 'add_expense', 'date': '2026-02-03', 'euro': '12,50', 'category': 'cibo', 'tipo': 'extra', 'description': 'prova'})
    row = sqlite3.connect(demo).execute("SELECT euro, category, type FROM expenses WHERE description='prova'").fetchone()
    check(r.status_code == 302 and row == (12.5, 'Cibo', 'essential'), f'inserimento valido: {row}')

    print('4. Database vuoto e migrazioni')
    empty = os.path.join(tmp, 'empty.db')
    c2 = make_app(empty).test_client()
    for u in PAGES:
        check(c2.get(u).status_code < 500, f'GET {u} (database vuoto)')
    import migrations
    check(sqlite3.connect(empty).execute('PRAGMA user_version').fetchone()[0] == migrations.LATEST, 'migrazioni non arrivate all\'ultima versione')

    print('4. Migrazione del patrimonio: i totali di ogni mese restano identici')
    old = os.path.join(tmp, 'old.db')
    migrations.migrate(old, lambda m: None, up_to=4)
    with sqlite3.connect(old) as conn:
        for i in range(12):
            conn.execute('INSERT INTO patrimonio (user_id, anno, mese, bcc, bbva, directa, deposito, obblig, etf_etc, fon_te, tfr) '
                         'VALUES (1,2025,?,?,?,?,?,?,?,?,?)', (i + 1, 100 + i, 200 + i, 300 + i, 400, 500, 600 + i * 7, 700, 800))
        expected = {(a, m): b + v + d + e + o + t for a, m, b, v, d, e, o, t in conn.execute(
            'SELECT anno, mese, bcc, bbva, directa, deposito, obblig, etf_etc FROM patrimonio')}
    migrations.migrate(old, lambda m: None)
    import wealth
    from config import Config
    from db import finance_db
    saved, Config.FINANCE_DB = Config.FINANCE_DB, old
    with finance_db(user_id=1) as conn:
        counts = wealth.config(conn)['counts']
        got = {(m['anno'], m['mese']): wealth.total(wealth.group_sums(m['values']), counts) for m in wealth.months(conn)}
    Config.FINANCE_DB = saved
    check(len(got) == 12 and all(abs(got[k] - expected[k]) < 0.005 for k in expected), 'totali del patrimonio cambiati dalla migrazione')

    isolation_section()
    email_section()

    print('\nTutto a posto.' if not failures else f'\n{len(failures)} problemi.')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
