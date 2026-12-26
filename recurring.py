"""Spese ricorrenti: quando una regola è dovuta e il registro di ciò che è già stato fatto.

Per ogni regola e per ogni mese c'è al massimo una riga in `recurring_runs`: è QUELLA a dire se il mese è a posto,
non la presenza di una spesa simile. Quindi:
  - due regole con lo stesso importo e la stessa categoria sono indipendenti;
  - correggere o eliminare una spesa già inserita non la fa ricomparire;
  - due processi insieme non la inseriscono due volte (la chiave primaria lo impedisce).

`start_month` ('AAAA-MM') è il primo mese di cui la regola risponde: quello in cui è stata creata, modificata o
riattivata. Da lì in poi le regole automatiche recuperano anche i mesi in cui nessuno ha aperto l'app, ogni spesa
con la data giusta. Le regole «Chiedi conferma» propongono solo il mese in corso.

L'inserimento avviene in due modi, che possono convivere: `scripts/run_recurring.py`, da programmare ogni giorno, e
il recupero alla prima pagina aperta ogni giorno (vedi auth.require_login).
"""
from datetime import datetime

COLS = ('id', 'day_of_month', 'euro', 'type', 'category', 'description', 'auto_insert', 'active', 'end_date', 'start_month')


def month_of(day):
    return f'{day.year}-{day.month:02d}'


def rules(conn):
    rows = conn.execute(f"SELECT {', '.join(COLS)} FROM recurring_expenses WHERE user_id=current_uid() "
                        "ORDER BY day_of_month, category, id").fetchall()
    return [dict(zip(COLS, r)) for r in rows]


def occurrence(rule, month):
    """Data (ISO) in cui la regola cade nel mese 'AAAA-MM'."""
    return f"{month}-{rule['day_of_month']:02d}"


def is_due(rule, month, today):
    """La regola è attiva, il suo giorno in quel mese è arrivato e non è oltre la data di termine."""
    day = occurrence(rule, month)
    return bool(rule['active']) and day <= today.strftime('%Y-%m-%d') and (not rule['end_date'] or day <= rule['end_date'])


def due_months(rule, today):
    """Mesi dovuti, dal primo di cui la regola risponde a quello in corso."""
    last = month_of(today)
    y, m = map(int, (rule['start_month'] or last).split('-'))
    out = []
    while f'{y}-{m:02d}' <= last:
        if is_due(rule, f'{y}-{m:02d}', today):
            out.append(f'{y}-{m:02d}')
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _done(conn):
    return {(r[0], r[1]) for r in conn.execute('SELECT rule_id, month FROM recurring_runs WHERE user_id=current_uid()')}


def _claim(conn, rule, month, expense_id=None):
    """Segna il mese come fatto; False se lo era già."""
    return conn.execute('INSERT INTO recurring_runs (user_id, rule_id, month, expense_id) VALUES (current_uid(),?,?,?) '
                        'ON CONFLICT DO NOTHING', (rule['id'], month, expense_id)).rowcount == 1


def insert(conn, rule, month):
    """Inserisce la spesa della regola per quel mese, una volta sola. False se era già stata fatta."""
    if not _claim(conn, rule, month):
        return False
    conn.execute('INSERT INTO expenses (date, euro, category, description, user_id, type) VALUES (?,?,?,?,current_uid(),?)',
                 (occurrence(rule, month), rule['euro'], rule['category'], rule['description'], rule['type']))
    conn.execute('UPDATE recurring_runs SET expense_id=(SELECT MAX(id) FROM expenses WHERE user_id=current_uid()) '
                 'WHERE user_id=current_uid() AND rule_id=? AND month=?', (rule['id'], month))
    return True


def _by_hand(conn, rule, month):
    """Id di una spesa di quel mese che sembra proprio quella della regola ma è stata scritta a mano (nessuna regola
    l'ha inserita): stesso importo e categoria, e stessa descrizione se ce l'hanno entrambe. None se non c'è."""
    mine = (rule['description'] or '').strip().lower()
    for eid, desc in conn.execute(
            "SELECT id, description FROM expenses WHERE user_id=current_uid() AND strftime('%Y-%m', date)=? AND euro=? "
            'AND category=? AND id NOT IN (SELECT expense_id FROM recurring_runs WHERE user_id=current_uid() '
            'AND expense_id IS NOT NULL) ORDER BY date, id', (month, rule['euro'], rule['category'])).fetchall():
        other = (desc or '').strip().lower()
        if not mine or not other or mine == other:
            return eid
    return None


def adopt(conn, rule, today):
    """Regola appena creata: se la spesa di questo mese l'hai già scritta a mano, il mese è a posto."""
    found = _by_hand(conn, rule, month_of(today))
    if found is not None:
        _claim(conn, rule, month_of(today), found)


def run_due(conn, today=None):
    """Inserisce tutte le spese automatiche dovute dell'utente della connessione e fa commit.
    Ritorna [(descrizione o categoria, data)]."""
    today = today or datetime.today()
    auto = [r for r in rules(conn) if r['auto_insert'] and r['active']]
    if not auto:
        return []
    done, out = _done(conn), []
    for rule in auto:
        for month in due_months(rule, today):
            if (rule['id'], month) not in done and insert(conn, rule, month):
                out.append((rule['description'] or rule['category'], occurrence(rule, month)))
    if out:
        conn.commit()
    return out


def pending(conn, today):
    """Regole «Chiedi conferma» da confermare questo mese."""
    done, month = _done(conn), month_of(today)
    return [r for r in rules(conn) if not r['auto_insert'] and is_due(r, month, today)
            and (r['id'], month) not in done and _by_hand(conn, r, month) is None]


def summary(inserted):
    """Testo per l'utente: «Affitto (05/12), Netflix (10/12)»."""
    return ', '.join(f'{name} ({day[8:10]}/{day[5:7]})' for name, day in inserted)
