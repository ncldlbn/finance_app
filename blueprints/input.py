from flask import Blueprint, render_template, request, flash, redirect, url_for
from datetime import datetime
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from db import finance_db
import recurring
import wealth
from helpers import category_info
from validators import (ValidationError, parse_amount, parse_date, parse_int, parse_text, parse_id,
                        parse_year_month)

input_bp = Blueprint('input', __name__)

_MESI_IT = [
    '', 'Gennaio', 'Febbraio', 'Marzo', 'Aprile', 'Maggio', 'Giugno',
    'Luglio', 'Agosto', 'Settembre', 'Ottobre', 'Novembre', 'Dicembre',
]


def get_categories_by_type(cat_type):
    with finance_db() as conn:
        rows = conn.execute(
            "SELECT category FROM category WHERE user_id=current_uid() AND type=? ORDER BY position, id", (cat_type,)
        ).fetchall()
    return [row[0] for row in rows]


def _flash_inserted(what, twin):
    """Una riga identica si inserisce comunque (due caffè uguali sono due spese): lo si fa solo notare."""
    if twin:
        flash(f"{what}. Ce n'era già una identica: se è un doppione, eliminala da Elenco.", 'warning')
    else:
        flash(f'{what} correttamente!', 'success')


def _flash_auto(inserted):
    if inserted:
        flash(f'Inserite automaticamente: {recurring.summary(inserted)}.', 'info')


def _parse_end_date(raw):
    """Data di termine facoltativa di una regola ricorrente: '' = nessun termine."""
    return parse_date(raw, 'end_date', 'Data di termine') if (raw or '').strip() else ''


@input_bp.route('/input', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        action = request.form.get('action')
        today  = datetime.today()

        if action == 'add_expense':
            date_val    = parse_date(request.form.get('date'))
            euro_f      = parse_amount(request.form.get('euro'), allow_zero=False)
            description = parse_text(request.form.get('description'))
            with finance_db() as conn:
                category, tipo = category_info(conn, request.form.get('category'))
                twin = conn.execute(
                    "SELECT 1 FROM expenses WHERE date=? AND euro=? AND category=? AND COALESCE(description, '')=? AND user_id=current_uid()",
                    (date_val, euro_f, category, description)).fetchone()
                conn.execute(
                    "INSERT INTO expenses (date, euro, category, description, user_id, type) VALUES (?,?,?,?,current_uid(),?)",
                    (date_val, euro_f, category, description, tipo))
                conn.commit()
            _flash_inserted('Spesa inserita', twin)
            return redirect(url_for('input.index', tab='spese'))

        elif action == 'add_income':
            date_val    = parse_date(request.form.get('date'))
            euro_f      = parse_amount(request.form.get('euro'), allow_zero=False)
            description = parse_text(request.form.get('description'))
            with finance_db() as conn:
                twin = conn.execute(
                    "SELECT 1 FROM incomes WHERE date=? AND euro=? AND COALESCE(description, '')=? AND user_id=current_uid()",
                    (date_val, euro_f, description)).fetchone()
                conn.execute("INSERT INTO incomes (date, euro, description, user_id) VALUES (?,?,?,current_uid())",
                             (date_val, euro_f, description))
                conn.commit()
            _flash_inserted('Entrata inserita', twin)
            return redirect(url_for('input.index', tab='entrate'))

        elif action == 'add_patrimonio':
            anno, mese = parse_year_month(request.form.get('anno'), request.form.get('mese'))
            with finance_db() as conn:
                cfg = wealth.config(conn)
                values = {}
                for code, slot in cfg['slots'].items():
                    if not slot['visible']:
                        continue
                    raw = (request.form.get(code) or '').strip()
                    if raw != '':                                    # vuoto = non inserito (diverso da zero)
                        values[code] = parse_amount(raw, code, slot['label'])
                if not values:
                    raise ValidationError('Inserisci almeno un importo.', None)
                if conn.execute('SELECT 1 FROM wealth_values WHERE user_id=current_uid() AND anno=? AND mese=?', (anno, mese)).fetchone():
                    flash(f'Esiste già un record per {mese}/{anno}. Modificalo dalla pagina Patrimonio.', 'error:mese')
                    return redirect(url_for('input.index', tab='patrimonio'))
                for code, value in values.items():
                    conn.execute('INSERT INTO wealth_values (user_id, anno, mese, slot, value) VALUES (current_uid(),?,?,?,?)',
                                 (anno, mese, code, value))
                conn.commit()
            flash('Mese aggiunto!', 'success')
            return redirect(url_for('input.index', tab='patrimonio'))

        elif action == 'add_recurring':
            day         = parse_int(request.form.get('day_of_month'), 'day_of_month', 'Giorno del mese', 1, 28)
            euro        = parse_amount(request.form.get('euro'), positive=True, allow_zero=False)
            description = parse_text(request.form.get('description'))
            auto_insert = 1 if request.form.get('auto_insert') else 0
            end_date    = _parse_end_date(request.form.get('end_date'))
            with finance_db() as conn:
                category, tipo = category_info(conn, request.form.get('category'))
                conn.execute(
                    "INSERT INTO recurring_expenses (user_id, day_of_month, euro, type, category, description, auto_insert, active, end_date, start_month) "
                    "VALUES (current_uid(),?,?,?,?,?,?,1,?,?)",
                    (day, euro, tipo, category, description, auto_insert, end_date, recurring.month_of(today)))
                recurring.adopt(conn, max(recurring.rules(conn), key=lambda r: r['id']), today)
                conn.commit()
                inserted = recurring.run_due(conn, today)
            flash('Regola aggiunta!', 'success')
            _flash_auto(inserted)
            return redirect(url_for('input.index', tab='ricorrenti'))

        elif action == 'edit_recurring':
            rid         = parse_id(request.form.get('id'))
            day         = parse_int(request.form.get('day_of_month'), 'day_of_month', 'Giorno del mese', 1, 28)
            euro        = parse_amount(request.form.get('euro'), positive=True, allow_zero=False)
            description = parse_text(request.form.get('description'))
            auto_insert = 1 if request.form.get('auto_insert') else 0
            end_date    = _parse_end_date(request.form.get('end_date'))
            with finance_db() as conn:
                # Il tipo (necessità/extra) segue la categoria scelta.
                category, tipo = category_info(conn, request.form.get('category'))
                conn.execute(
                    "UPDATE recurring_expenses SET day_of_month=?, euro=?, type=?, category=?, "
                    "description=?, auto_insert=?, end_date=?, start_month=? WHERE id=? AND user_id=current_uid()",
                    (day, euro, tipo, category, description, auto_insert, end_date, recurring.month_of(today), rid))
                conn.commit()
                inserted = recurring.run_due(conn, today)
            flash('Regola aggiornata.', 'success')
            _flash_auto(inserted)
            return redirect(url_for('input.index', tab='ricorrenti'))

        elif action == 'delete_recurring':
            rid = parse_id(request.form.get('id'))
            with finance_db() as conn:
                conn.execute("DELETE FROM recurring_runs WHERE rule_id=? AND user_id=current_uid()", (rid,))
                conn.execute("DELETE FROM recurring_expenses WHERE id=? AND user_id=current_uid()", (rid,))
                conn.commit()
            flash('Regola eliminata.', 'success')
            return redirect(url_for('input.index', tab='ricorrenti'))

        elif action == 'toggle_recurring':
            rid    = parse_id(request.form.get('id'))
            active = parse_int(request.form.get('active'), 'active', 'Stato', 0, 1)
            with finance_db() as conn:
                # Riattivata: si riparte da questo mese, quelli della sospensione non si recuperano.
                conn.execute("UPDATE recurring_expenses SET active=?, start_month=? WHERE id=? AND user_id=current_uid()",
                             (active, recurring.month_of(today), rid))
                conn.commit()
                inserted = recurring.run_due(conn, today)
            _flash_auto(inserted)
            return redirect(url_for('input.index', tab='ricorrenti'))

        elif action == 'confirm_recurring':
            ids   = [parse_id(x, 'rule_ids') for x in request.form.getlist('rule_ids')]
            if not ids:
                return redirect(url_for('input.index', tab='spese'))
            with finance_db() as conn:
                month = recurring.month_of(today)
                count = sum(recurring.insert(conn, r, month) for r in recurring.rules(conn)
                            if r['id'] in ids and recurring.is_due(r, month, today))
                if count:
                    conn.commit()
            flash(f'{count} {"spesa inserita" if count == 1 else "spese inserite"}!', 'success')
            return redirect(url_for('input.index', tab='spese'))

        raise ValidationError('Azione non riconosciuta.')

    today          = datetime.today()
    today_str      = today.date().isoformat()
    essential_cats = get_categories_by_type('essential')
    extra_cats     = get_categories_by_type('extra')
    active_tab     = request.args.get('tab', 'spese')
    if active_tab not in ('spese', 'entrate', 'patrimonio', 'ricorrenti'):
        active_tab = 'spese'
    anni_range     = list(range(today.year - 5, today.year + 2))

    with finance_db() as conn:
        all_rules = recurring.rules(conn)
        pending   = recurring.pending(conn, today)

    wealth_groups = []
    if active_tab == 'patrimonio':
        with finance_db() as conn:
            cfg = wealth.config(conn)
        wealth_groups = [g for g in cfg['groups'] if any(s['visible'] for s in g['slots'])]

    return render_template('input.html',
        today=today_str,
        today_obj=today,
        essential_cats=essential_cats,
        extra_cats=extra_cats,
        active_tab=active_tab,
        anni_range=anni_range,
        mesi_it=_MESI_IT,
        wealth_groups=wealth_groups,
        all_rules=all_rules,
        pending=pending,
    )
