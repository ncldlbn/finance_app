"""I numeri mostrati dall'app, confrontati con valori calcolati a mano.

    python -m unittest discover -s tests

Ogni prova parte da un database temporaneo vuoto con due categorie: Casa (necessità) e Hobby (extra).
"""
import io
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_TMP = tempfile.TemporaryDirectory()
os.environ.update(FINANCE_LOCAL='1', LOG_DIR=os.path.join(_TMP.name, 'logs'), FINANCE_DB=os.path.join(_TMP.name, 'avvio.db'), LOG_LEVEL='ERROR')
for name in ('DATABASE_URL', 'DATABASE_OWNER_URL', 'SMTP_HOST', 'APP_PASSWORD_HASH'):
    os.environ.pop(name, None)

import helpers  # noqa: E402
import importer  # noqa: E402
import migrations  # noqa: E402
import recurring  # noqa: E402
import wealth  # noqa: E402
from app import create_app  # noqa: E402
from blueprints import auth  # noqa: E402
from blueprints import dashboard as dash  # noqa: E402
from config import Config  # noqa: E402
from db import finance_db  # noqa: E402
from validators import ValidationError, parse_amount  # noqa: E402

OGGI = datetime(2026, 4, 15)


class Base(unittest.TestCase):
    n = 0

    def setUp(self):
        Base.n += 1
        Config.FINANCE_DB = os.path.join(_TMP.name, f'{Base.n}.db')
        migrations.migrate(Config.FINANCE_DB, log=lambda *_: None)
        self.ctx = finance_db(user_id=1)
        self.conn = self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__, None, None, None)
        self.conn.execute('DELETE FROM category')
        for typ, name in (('essential', 'Casa'), ('extra', 'Hobby')):
            self.conn.execute('INSERT INTO category (user_id, type, category, position) VALUES (1,?,?,1)', (typ, name))
        self.conn.commit()

    def spesa(self, day, euro, cat='Casa', desc=''):
        self.conn.execute('INSERT INTO expenses (date, user_id, euro, description, category, type) VALUES (?,1,?,?,?,?)',
                          (day, euro, desc, cat, 'essential' if cat == 'Casa' else 'extra'))
        self.conn.commit()

    def entrata(self, day, euro):
        self.conn.execute("INSERT INTO incomes (date, user_id, euro, description) VALUES (?,1,?,'')", (day, euro))
        self.conn.commit()

    def budget(self, kind, value, period='annuale', year=2026):
        self.conn.execute('INSERT INTO budgets (user_id, year, kind, value, period) VALUES (1,?,?,?,?)', (year, kind, value, period))
        self.conn.commit()

    def spese(self):
        return [tuple(r) for r in self.conn.execute('SELECT date, euro, description FROM expenses ORDER BY date, id')]


class Importi(unittest.TestCase):
    def test_formato_unico(self):
        for raw, value in (('1234,56', 1234.56), ('1234.56', 1234.56), ('1500', 1500), ('7,5', 7.5), ('-12,30', -12.3), ('€ 5', 5), (' 5 ', 5)):
            self.assertEqual(parse_amount(raw), value, raw)

    def test_niente_migliaia_ne_ambiguita(self):
        for raw in ('1.500', '1,500', '1.234,56', '1,234.56', '1 500', "1'500", '1500,', ',5', '1e3', 'nan', 'inf', '', 'abc', '١٢'):
            with self.assertRaises(ValidationError, msg=raw):
                parse_amount(raw)


class Periodi(Base):
    def test_mesi_trascorsi_e_ritmo(self):
        self.assertAlmostEqual(helpers.months_elapsed(datetime(2026, 4, 15)), 3.5)
        self.assertAlmostEqual(helpers.window_rate({1: 100, 100: 250, 200: 999}, 105, 3.5), 100)
        self.assertEqual(helpers.window_rate({1: 80}, 5, 0.2), 80)          # mai meno di un mese

    def test_budget_mensile_per_12_ed_ereditato(self):
        self.budget('extra', 100, 'mensile', 2024)
        self.assertEqual(helpers.budget_for(self.conn, 2026, 'extra'), 1200)
        self.assertEqual(helpers.budget_for(self.conn, 2023, 'extra'), 0)

    def test_limiti_del_periodo(self):
        self.spesa('2025-11-03', 1)
        p = dash._period(self.conn, {'vista': 'mese', 'mese': '2020-01'}, OGGI)
        self.assertEqual((p['value'], p['prev'], p['next']), ('2025-11', None, '2025-12'))
        p = dash._period(self.conn, {'vista': 'mese', 'mese': '2030-01'}, OGGI)
        self.assertEqual((p['value'], p['next']), ('2026-04', None))


class Bilancio(Base):
    def panel(self, **args):
        p = dash._period(self.conn, args, OGGI)
        return p, dash._panel_bilancio(self.conn, p)

    def focus(self, i, **args):
        f = self.panel(**args)[1]['focus'][i]
        return f, {k: v for k, v, _ in f['rows']}

    def setUp(self):
        super().setUp()
        self.entrata('2026-01-10', 2000)
        self.entrata('2026-04-10', 2000)
        self.spesa('2026-01-05', 700)
        self.spesa('2026-02-05', 300, 'Hobby')
        self.spesa('2026-04-05', 500)
        self.spesa('2026-04-06', 90, 'Hobby')

    def test_totali_e_percentuali(self):
        rows = {r['key']: r for r in self.panel(vista='mese')[1]['rows']}
        self.assertEqual([rows[k]['value'] for k in ('inc', 'out', 'nec', 'ext', 'sav')], ['€ 2.000', '€ 590', '€ 500', '€ 90', '+€ 1.410'])
        self.assertEqual([rows[k]['pct'] for k in ('out', 'nec', 'ext', 'sav')], ['30%', '25%', '4%', '70%'])

    def test_risparmio_negativo(self):
        rows = {r['key']: r for r in self.panel(vista='mese', mese='2026-02')[1]['rows']}
        self.assertEqual((rows['sav']['value'], rows['sav']['w'], rows['sav']['negative']), ('−€ 300', 0, True))

    def test_budget_extra_del_mese(self):
        self.budget('extra', 1200)                       # (1200 − 300 già spesi) / 9 mesi = 100
        f, r = self.focus(0, vista='mese')
        self.assertEqual((r['Budget del mese'], r['Restano'], r['Disponibili al giorno'], f['pct']), ('€ 100', '€ 10', '€ 1', 90))
        f, r = self.focus(0, vista='mese', mese='2026-02')   # calcolo fatto allora: 1200 / 11 = 109,09
        self.assertEqual((r['Budget del mese'], r['Oltre il budget']), ('€ 109', '€ 191'))

    def test_budget_extra_esaurito(self):
        self.budget('extra', 250)
        f, r = self.focus(0, vista='mese')
        self.assertEqual((f['caption'], f['over'], r['Budget del mese']), ("budget dell'anno esaurito", True, '€ 0'))

    def test_obiettivo_di_risparmio_del_mese(self):
        self.budget('savings', 10000)                    # gen–mar: 2000 − 1000 = 1000; (10000 − 1000) / 9 = 1000
        f, r = self.focus(1, vista='mese')
        self.assertEqual((r['Obiettivo del mese'], r["Oltre l'obiettivo"], f['pct']), ('€ 1.000', '€ 410', 141))

    def test_un_deficit_alza_l_obiettivo(self):
        self.spesa('2026-03-01', 1900)                   # gen–mar: −900; (10000 + 900) / 9 = 1211,11
        self.budget('savings', 10000)
        self.assertEqual(self.focus(1, vista='mese')[1]['Obiettivo del mese'], '€ 1.211')

    def test_obiettivo_gia_raggiunto(self):
        self.budget('savings', 800)
        self.assertEqual(self.focus(1, vista='mese')[0]['caption'], "obiettivo dell'anno già raggiunto")

    def test_ritmo_dell_anno(self):
        self.budget('extra', 3650)                       # 10 € al giorno; il 15 aprile è il giorno 105
        r = self.focus(0, vista='anno')[1]
        self.assertEqual((r['Speso'], r['Atteso a oggi'], r['Rispetto al ritmo'], r['Media mensile']), ('€ 390', '€ 1.050', '−€ 660', '€ 111'))
        self.assertEqual(r['Disponibili al mese fino a dicembre'], '€ 384')      # 3260 / 8,5


class Pannelli(Base):
    def periodo(self, **args):
        return dash._period(self.conn, args, OGGI)

    def test_mese_per_mese(self):
        self.entrata('2026-02-01', 1000)
        self.spesa('2026-02-02', 400)
        self.spesa('2026-02-03', 700, 'Hobby')
        m = dash._panel_mesi(self.conn, self.periodo(vista='anno'))
        self.assertEqual((m['inc'][1], m['nec'][1], m['ext'][1], m['sav'][1], sum(m['inc'])), (1000, 400, 700, -100, 1000))

    def test_categorie_contro_la_media(self):
        for day, euro in (('2026-01-05', 100), ('2026-03-05', 200), ('2026-04-05', 160)):
            self.spesa(day, euro)
        row = dash._panel_categorie(self.conn, self.periodo(vista='mese'))['every'][0]
        self.assertEqual((row['amount'], row['ref_value'], row['diff']), ('€ 160', '€ 100', 60))   # 300 / 3 mesi, febbraio compreso

    def test_categorie_contro_l_anno_prima_stesso_periodo(self):
        for day, euro in (('2025-04-15', 100), ('2025-04-16', 999), ('2026-04-15', 130)):
            self.spesa(day, euro)
        row = dash._panel_categorie(self.conn, self.periodo(vista='anno'))['every'][0]
        self.assertEqual((row['ref_value'], row['diff']), ('€ 100', 30))

    def test_cumulata_del_mese(self):
        self.spesa('2026-02-28', 50)
        self.spesa('2026-03-31', 70)
        self.spesa('2026-04-02', 10)
        self.spesa('2026-04-14', 5, 'Hobby')
        v = dash._panel_cumulata(self.conn, self.periodo(vista='mese'))['views']['tot']
        self.assertEqual((len(v['cur']), v['cur'][0], v['cur'][1], v['cur'][-1]), (15, 0, 10, 15))
        self.assertEqual((v['avg'][26], v['avg'][27], v['avg'][29]), (0, 25, 25))     # febbraio resta 50 dopo il 28

    def test_cumulata_dell_anno_e_budget(self):
        self.budget('essential', 100, 'mensile')
        self.budget('extra', 600)
        self.entrata('2026-01-01', 1000)
        self.spesa('2026-01-02', 300)
        v = dash._panel_cumulata(self.conn, self.periodo(vista='anno'))['views']
        self.assertEqual((v['sav']['series'][1]['x'], v['sav']['series'][1]['y']), ([1, 2], [1000, 700]))
        self.assertEqual((v['tot']['target'], v['ess']['target']), (1800, 1200))

    def test_patrimonio(self):
        for mese, slot, value in ((3, 'liq_1', 1000), (3, 'pens_1', 500), (4, 'liq_1', 1200), (4, 'lungo_1', 300), (4, 'pass_1', 400)):
            self.conn.execute('INSERT INTO wealth_values (user_id, anno, mese, slot, value) VALUES (1,2026,?,?,?)', (mese, slot, value))
        w = dash._panel_patrimonio(self.conn, self.periodo(vista='mese'))
        self.assertEqual((w['value'], w['delta']), (1500, 500))                       # pensione e passività non contano
        netto = dict.fromkeys(wealth.GROUP, True)
        self.assertEqual(wealth.total(wealth.group_sums({'liq_1': 1200, 'lungo_1': 300, 'pass_1': 400}), netto), 1100)


class Ricorrenti(Base):
    def regola(self, euro=10.0, desc='Netflix', day=5, auto=1, start='2026-04', end='', active=1):
        self.conn.execute('INSERT INTO recurring_expenses (user_id, day_of_month, euro, type, category, description, auto_insert, '
                          "active, end_date, start_month) VALUES (1,?,?,'extra','Hobby',?,?,?,?,?)", (day, euro, desc, auto, active, end, start))
        self.conn.commit()

    def test_regole_uguali_sono_indipendenti(self):
        self.regola()
        self.regola(desc='Spotify')
        recurring.run_due(self.conn, OGGI)
        self.assertEqual(self.spese(), [('2026-04-05', 10, 'Netflix'), ('2026-04-05', 10, 'Spotify')])

    def test_corretta_o_eliminata_non_ricompare(self):
        self.regola()
        recurring.run_due(self.conn, OGGI)
        self.conn.execute('UPDATE expenses SET euro=11')
        self.assertEqual(recurring.run_due(self.conn, OGGI), [])
        self.conn.execute('DELETE FROM expenses')
        self.assertEqual(recurring.run_due(self.conn, OGGI), [])

    def test_mesi_saltati_con_la_data_giusta(self):
        self.regola(start='2025-12')
        recurring.run_due(self.conn, OGGI)
        self.assertEqual([s[0] for s in self.spese()], ['2025-12-05', '2026-01-05', '2026-02-05', '2026-03-05', '2026-04-05'])

    def test_giorno_termine_e_sospensione(self):
        self.regola(day=16)                              # domani
        self.regola(start='2026-01', end='2026-02-05')   # il termine è compreso
        self.regola(start='2026-01', active=0)
        recurring.run_due(self.conn, OGGI)
        self.assertEqual([s[0] for s in self.spese()], ['2026-01-05', '2026-02-05'])

    def test_da_confermare(self):
        self.regola(auto=0, start='2026-01')
        self.assertEqual(recurring.run_due(self.conn, OGGI), [])
        self.assertEqual(len(recurring.pending(self.conn, OGGI)), 1)
        self.spesa('2026-04-04', 10, 'Hobby', 'netflix')             # scritta a mano: niente da confermare
        self.assertEqual(recurring.pending(self.conn, OGGI), [])

    def test_regola_nuova_con_spesa_gia_a_mano(self):
        self.spesa('2026-04-04', 10, 'Hobby', 'Netflix')
        self.regola()
        self.regola(desc='Spotify')
        for r in recurring.rules(self.conn):
            recurring.adopt(self.conn, r, OGGI)
        self.assertEqual([n for n, _ in recurring.run_due(self.conn, OGGI)], ['Spotify'])

    def test_migrazione_non_duplica_il_mese_in_corso(self):
        old, oggi = os.path.join(_TMP.name, 'v8.db'), date.today()
        migrations.migrate(old, log=lambda *_: None, up_to=8)
        with sqlite3.connect(old) as c:
            for desc in ('Netflix', 'Spotify'):
                c.execute('INSERT INTO recurring_expenses (user_id, day_of_month, euro, type, category, description, auto_insert) '
                          "VALUES (1,1,10,'extra','Hobby',?,1)", (desc,))
            c.execute("INSERT INTO expenses (date, user_id, euro, description, category, type) VALUES (?,1,10,'Netflix','Hobby','extra')",
                      (f'{oggi:%Y-%m}-01',))
        migrations.migrate(old, log=lambda *_: None)
        Config.FINANCE_DB = old
        with finance_db(user_id=1) as conn:
            self.assertEqual([n for n, _ in recurring.run_due(conn)], ['Spotify'])


class Pagine(Base):
    """Le stesse regole passando dall'app."""
    def setUp(self):
        super().setUp()
        self.client = create_app().test_client()
        auth._caught_up.clear()

    def test_due_spese_identiche(self):
        for _ in range(2):
            self.client.post('/input', data=dict(action='add_expense', date='2026-01-02', euro='1,20', category='Hobby', description='caffè'))
        self.assertEqual(len(self.spese()), 2)

    def test_recupero_da_qualunque_pagina(self):
        self.conn.execute('INSERT INTO recurring_expenses (user_id, day_of_month, euro, type, category, description, auto_insert, start_month) '
                          "VALUES (1,1,700,'essential','Casa','Affitto',1,'2026-01')")
        self.conn.commit()
        self.client.get('/elenco')
        n = len(self.spese())
        self.assertGreaterEqual(n, 12)
        auth._caught_up.clear()
        self.client.get('/elenco')
        self.assertEqual(len(self.spese()), n)

    def test_import_conta_le_righe_uguali(self):
        self.spesa('2026-01-02', 1.2, 'Hobby', 'caffè')
        text = 'data;categoria;importo;descrizione\n' + '2026-01-02;Hobby;1,20;caffè\n' * 2 + '2026-01-02;Hobby;1,20;tè\n'
        for _ in range(2):                               # la seconda volta non aggiunge nulla
            self.client.post('/impostazioni/importa', data=dict(tipo='spese', file=(io.BytesIO(text.encode()), 'a.csv')))
            self.assertEqual(sorted(s[2] for s in self.spese()), ['caffè', 'caffè', 'tè'])

    def test_esporta_svuota_importa(self):
        self.spesa('2026-01-02', 1234.56, 'Hobby', '-sconto')
        self.spesa('2026-01-02', -5, 'Casa', 'rimborso')
        before = self.spese()
        raw = self.client.get('/elenco/export.csv?tab=spese').data
        self.conn.execute('DELETE FROM expenses')
        self.conn.commit()
        self.client.post('/impostazioni/importa', data=dict(tipo='spese', file=(io.BytesIO(raw), 'a.csv')))
        self.assertEqual(sorted(self.spese()), sorted(before))

    def test_import_rifiuta_le_migliaia(self):
        _, errors = importer.parse_expenses(['data', 'categoria', 'importo'], [(2, ['2026-01-02', 'casa', '1.250,00'])], {'casa': ('Casa', 'essential')})
        self.assertRegex(errors[0], r'Riga 2: .*migliaia')

    def test_modifica_prevista(self):
        self.client.post('/previste/add', data=dict(month='2026-11', euro='50', description='Dentista'))
        pid = self.conn.execute('SELECT id FROM planned_expenses').fetchone()[0]
        self.client.post(f'/previste/{pid}/edit', data=dict(month='2026-12', euro='80,50', description='Dentista', category='casa', due_date='2026-12-10'))
        get = lambda: tuple(self.conn.execute('SELECT month, euro, category, due_date FROM planned_expenses').fetchone())
        self.assertEqual(get(), ('2026-12', 80.5, 'Casa', '2026-12-10'))
        self.client.post(f'/previste/{pid}/edit', data=dict(month='2026-11', euro='1', description='x', due_date='2026-12-10'))
        self.assertEqual(get()[1], 80.5)                 # scadenza fuori dal mese: rifiutata
        page = self.client.get('/previste?start=2026-12').get_data(as_text=True)
        self.assertTrue(re.search(r'js-edit-previsto.*?data-euro="80.50"', page, re.S))


if __name__ == '__main__':
    unittest.main()
