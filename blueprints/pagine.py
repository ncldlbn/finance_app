"""Pagine pubbliche: informativa sulla privacy e controllo di salute (per il monitoraggio)."""
import os

from flask import Blueprint, render_template

import accounts
from db import finance_db

pagine_bp = Blueprint('pagine', __name__)


@pagine_bp.route('/privacy')
def privacy():
    env = lambda name, default='': os.environ.get(name, '').strip() or default
    return render_template('privacy.html', owner=env('PRIVACY_OWNER'), contact=env('PRIVACY_EMAIL'),
                           hosting=env('PRIVACY_HOSTING'), mail_provider=env('PRIVACY_MAIL_PROVIDER'),
                           backup_days=env('PRIVACY_BACKUP_DAYS', '60'), unverified_days=accounts.UNVERIFIED_DAYS,
                           session_days=accounts.SESSION_DAYS)


@pagine_bp.route('/salute')
def health():
    """200 se l'app risponde e il database anche; altrimenti 500."""
    with finance_db(user_id=0) as conn:
        conn.execute('SELECT 1').fetchone()
    return 'ok', 200, {'Content-Type': 'text/plain; charset=utf-8'}
