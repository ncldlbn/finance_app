"""Migrazioni dello schema PostgreSQL.

Lo schema di partenza è schema_pg.sql (versione 0, uguale allo schema SQLite alla migrazione SQLITE_LEVEL);
qui sotto le modifiche successive, applicate in ordine una sola volta e registrate in `schema_migrations`.
Le esegue il PROPRIETARIO del database (DATABASE_OWNER_URL): l'app usa un utente senza privilegi, a cui si
applica la Row-Level Security, e non può cambiare lo schema.

Regola: ogni nuova migrazione SQLite (migrations.py) va portata anche qui, poi si aggiorna SQLITE_LEVEL. Se le
due versioni non coincidono l'app si ferma con un messaggio, invece di lavorare su uno schema sbagliato.
"""
import os

SQLITE_LEVEL = 10          # schema_pg.sql + le migrazioni qui sotto comprendono le migrazioni SQLite fino a questa
LOCK_ID = 727274          # pg_advisory_lock: più processi non applicano le migrazioni insieme

# Tabelle con dati personali dello schema di partenza: chiave esterna verso users e Row-Level Security (migrazioni 2 e 3).
# Quelle nate dopo (es. recurring_runs) hanno entrambe le cose nella propria migrazione: qui NON si aggiungono.
PERSONAL_TABLES = ('category', 'expenses', 'incomes', 'budgets', 'planned_expenses', 'recurring_expenses',
                   'wealth_slots', 'wealth_group_settings', 'wealth_values', 'patrimonio')

DATE_RE = r"'^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'"
MONTH_RE = r"'^[0-9]{4}-(0[1-9]|1[0-2])$'"

M1_TIPI = """
-- Date vere e importi esatti al centesimo. L'app riceve comunque le date come testo AAAA-MM-GG e gli
-- importi come numeri decimali normali (lo fa db.py), quindi il codice non cambia.
CREATE OR REPLACE FUNCTION strftime(fmt text, d date) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT to_char(d, replace(replace(replace(fmt, '%Y', 'YYYY'), '%m', 'MM'), '%d', 'DD'))
$$;
ALTER TABLE expenses
    ALTER COLUMN date TYPE date USING date::date,
    ALTER COLUMN euro TYPE numeric(12,2) USING round(euro::numeric, 2);
ALTER TABLE incomes
    ALTER COLUMN date TYPE date USING date::date,
    ALTER COLUMN euro TYPE numeric(12,2) USING round(euro::numeric, 2);
ALTER TABLE planned_expenses   ALTER COLUMN euro  TYPE numeric(12,2) USING round(euro::numeric, 2);
ALTER TABLE recurring_expenses ALTER COLUMN euro  TYPE numeric(12,2) USING round(euro::numeric, 2);
ALTER TABLE budgets            ALTER COLUMN value TYPE numeric(12,2) USING round(value::numeric, 2);
ALTER TABLE category           ALTER COLUMN budget TYPE numeric(12,2) USING round(budget::numeric, 2);
ALTER TABLE wealth_values      ALTER COLUMN value TYPE numeric(14,2) USING round(value::numeric, 2);
ALTER TABLE patrimonio
    ALTER COLUMN bcc TYPE numeric(14,2), ALTER COLUMN bbva TYPE numeric(14,2), ALTER COLUMN directa TYPE numeric(14,2),
    ALTER COLUMN deposito TYPE numeric(14,2), ALTER COLUMN obblig TYPE numeric(14,2), ALTER COLUMN etf_etc TYPE numeric(14,2),
    ALTER COLUMN debito TYPE numeric(14,2), ALTER COLUMN credito TYPE numeric(14,2), ALTER COLUMN cauzioni TYPE numeric(14,2),
    ALTER COLUMN tfr TYPE numeric(14,2), ALTER COLUMN fon_te TYPE numeric(14,2);
ALTER TABLE users ALTER COLUMN created_at DROP DEFAULT;
ALTER TABLE users ALTER COLUMN created_at TYPE timestamptz
    USING (CASE WHEN created_at = '' THEN now() ELSE created_at::timestamp AT TIME ZONE 'UTC' END);
ALTER TABLE users ALTER COLUMN created_at SET DEFAULT now();
"""

M2_VINCOLI = f"""
-- Chiavi esterne: ogni riga personale appartiene a un utente esistente, ed eliminando l'utente spariscono
-- anche tutte le sue righe. Gli id usati senza un utente (vecchi database a utente unico) diventano utenti
-- senza password, che non possono accedere.
INSERT INTO users (id, username, password_hash)
SELECT DISTINCT t.user_id, 'utente-' || t.user_id, ''
FROM ({' UNION '.join(f'SELECT user_id FROM {t}' for t in PERSONAL_TABLES)}) t
WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.id = t.user_id);
SELECT setval(pg_get_serial_sequence('users', 'id'), COALESCE((SELECT MAX(id) FROM users), 0) + 1, false);
{''.join(f'''
ALTER TABLE {t} ADD CONSTRAINT {t}_user_fk FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE;''' for t in PERSONAL_TABLES)}

-- Valori ammessi (gli stessi che l'app controlla già nei moduli).
ALTER TABLE users
    ADD CONSTRAINT users_theme_ck   CHECK (theme IN ('auto', 'light', 'dark')),
    ADD CONSTRAINT users_is_demo_ck CHECK (is_demo IN (0, 1)),
    ADD CONSTRAINT users_data_date_ck CHECK (data_date = '' OR data_date ~ {DATE_RE});
ALTER TABLE expenses
    ADD CONSTRAINT expenses_euro_ck CHECK (euro <> 0),
    ADD CONSTRAINT expenses_type_ck CHECK (type IS NULL OR type IN ('essential', 'extra'));
ALTER TABLE incomes
    ADD CONSTRAINT incomes_euro_ck  CHECK (euro <> 0);
ALTER TABLE category
    ADD CONSTRAINT category_visible_ck CHECK (visible IN (0, 1)),
    ADD CONSTRAINT category_name_ck    CHECK (btrim(category) <> '');
ALTER TABLE budgets
    ADD CONSTRAINT budgets_kind_ck   CHECK (kind IN ('essential', 'extra', 'savings')),
    ADD CONSTRAINT budgets_period_ck CHECK (period IN ('mensile', 'annuale')),
    ADD CONSTRAINT budgets_value_ck  CHECK (value >= 0),
    ADD CONSTRAINT budgets_year_ck   CHECK (year BETWEEN 1990 AND 2100);
ALTER TABLE planned_expenses
    ADD CONSTRAINT planned_euro_ck  CHECK (euro > 0),
    ADD CONSTRAINT planned_month_ck CHECK (month ~ {MONTH_RE}),
    ADD CONSTRAINT planned_due_ck   CHECK (due_date = '' OR due_date ~ {DATE_RE});
ALTER TABLE recurring_expenses
    ADD CONSTRAINT recurring_day_ck    CHECK (day_of_month BETWEEN 1 AND 31),
    ADD CONSTRAINT recurring_euro_ck   CHECK (euro > 0),
    ADD CONSTRAINT recurring_type_ck   CHECK (type IN ('essential', 'extra')),
    ADD CONSTRAINT recurring_flags_ck  CHECK (auto_insert IN (0, 1) AND active IN (0, 1)),
    ADD CONSTRAINT recurring_end_ck    CHECK (end_date = '' OR end_date ~ {DATE_RE});
ALTER TABLE wealth_slots          ADD CONSTRAINT wealth_slots_visible_ck CHECK (visible IN (0, 1));
ALTER TABLE wealth_group_settings ADD CONSTRAINT wealth_groups_counts_ck CHECK (counts IN (0, 1));
ALTER TABLE wealth_values
    ADD CONSTRAINT wealth_values_month_ck CHECK (mese BETWEEN 1 AND 12),
    ADD CONSTRAINT wealth_values_year_ck  CHECK (anno BETWEEN 1990 AND 2100);
ALTER TABLE patrimonio ADD CONSTRAINT patrimonio_month_ck CHECK (mese BETWEEN 1 AND 12);
"""

M3_RLS = ''.join(f"""
-- {t}: ognuno vede e modifica solo le proprie righe, anche se una query dimentica il filtro.
ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
CREATE POLICY {t}_own ON {t} USING (user_id = current_uid()) WITH CHECK (user_id = current_uid());
""" for t in PERSONAL_TABLES)

M4_EMAIL = """
-- Migrazione SQLite 008: email dell'utente (unica senza distinguere le maiuscole) e codici monouso per la verifica
-- dell'email e il recupero della password (solo l'impronta SHA-256). Niente Row-Level Security su auth_tokens:
-- si legge senza utente (chi apre il link non ha ancora fatto l'accesso), come users e login_attempts.
ALTER TABLE users
    ADD COLUMN email text COLLATE nocase NOT NULL DEFAULT '',
    ADD COLUMN email_verified integer NOT NULL DEFAULT 0,
    ADD CONSTRAINT users_email_verified_ck CHECK (email_verified IN (0, 1)),
    -- COLLATE "C": strpos() non si può usare con l'ordinamento che ignora le maiuscole
    ADD CONSTRAINT users_email_ck CHECK (email = '' OR (length(email) <= 254 AND strpos(email COLLATE "C", '@') > 1));
CREATE UNIQUE INDEX idx_users_email ON users (email) WHERE email <> '';
CREATE TABLE auth_tokens (
    id         integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id    integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       text NOT NULL CHECK (kind IN ('verify', 'reset')),
    token_hash text NOT NULL UNIQUE,
    email      text NOT NULL DEFAULT '',
    expires    double precision NOT NULL,
    used       integer NOT NULL DEFAULT 0 CHECK (used IN (0, 1)),
    created    double precision NOT NULL
);
CREATE INDEX idx_auth_tokens_user ON auth_tokens (user_id, kind);
"""

M5_RICORRENTI = f"""
-- Migrazione SQLite 009: registro delle spese ricorrenti già inserite (una riga per regola e mese) e primo mese di cui
-- ogni regola risponde. Le regole esistenti partono dal mese in corso; una spesa di questo mese con lo stesso importo e
-- categoria vale come già inserita, una spesa per una sola regola (la prima con la prima, la seconda con la seconda…).
ALTER TABLE recurring_expenses
    ADD COLUMN start_month text NOT NULL DEFAULT '',
    ADD CONSTRAINT recurring_start_ck CHECK (start_month = '' OR start_month ~ {MONTH_RE});
UPDATE recurring_expenses SET start_month = to_char(CURRENT_DATE, 'YYYY-MM');
CREATE TABLE recurring_runs (
    user_id    integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rule_id    integer NOT NULL REFERENCES recurring_expenses(id) ON DELETE CASCADE,
    month      text NOT NULL CHECK (month ~ {MONTH_RE}),
    expense_id integer,
    PRIMARY KEY (user_id, rule_id, month)
);
INSERT INTO recurring_runs (user_id, rule_id, month, expense_id)
SELECT r.user_id, r.id, r.start_month, e.id
FROM (SELECT *, row_number() OVER (PARTITION BY user_id, round(euro::numeric, 2), lower(category) ORDER BY day_of_month, id) AS n
      FROM recurring_expenses) r
JOIN (SELECT *, row_number() OVER (PARTITION BY user_id, euro, lower(category) ORDER BY date, id) AS n
      FROM expenses WHERE to_char(date, 'YYYY-MM') = to_char(CURRENT_DATE, 'YYYY-MM')) e
  ON e.user_id = r.user_id AND e.euro = round(r.euro::numeric, 2) AND lower(e.category) = lower(r.category) AND e.n = r.n;
ALTER TABLE recurring_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY recurring_runs_own ON recurring_runs USING (user_id = current_uid()) WITH CHECK (user_id = current_uid());
"""

M6_SESSIONI = """
-- Migrazione SQLite 010: sessioni revocabili e inviti (solo impronte SHA-256). Come users e auth_tokens non hanno
-- Row-Level Security: si leggono prima di sapere chi è l'utente.
CREATE TABLE sessions (
    token_hash text PRIMARY KEY,
    user_id    integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created    double precision NOT NULL,
    last_seen  double precision NOT NULL
);
CREATE INDEX idx_sessions_user ON sessions(user_id);
CREATE TABLE invites (
    code_hash text PRIMARY KEY,
    note      text NOT NULL DEFAULT '',
    created   double precision NOT NULL,
    expires   double precision NOT NULL,
    used_by   text NOT NULL DEFAULT ''
);
"""

MIGRATIONS = [
    (1, 'tipi: date e importi', M1_TIPI),
    (2, 'vincoli: chiavi esterne e valori ammessi', M2_VINCOLI),
    (3, 'row-level security sulle tabelle personali', M3_RLS),
    (4, 'email degli utenti e codici monouso', M4_EMAIL),
    (5, 'registro delle spese ricorrenti', M5_RICORRENTI),
    (6, 'sessioni e inviti', M6_SESSIONI),
]
LATEST = MIGRATIONS[-1][0]
SCHEMA_PG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'schema_pg.sql')


def _grant_app_role(raw, role, password, log):
    """Crea (o aggiorna) l'utente dell'app: niente proprietà, niente superpoteri, niente BYPASSRLS; solo lettura
    e scrittura delle righe. Le policy di Row-Level Security valgono per lui."""
    from psycopg import sql
    exists = raw.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', (role,)).fetchone()
    stmt = 'ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}' if exists else \
           'CREATE ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}'
    raw.execute(sql.SQL(stmt).format(sql.Identifier(role), sql.Literal(password)))
    r = sql.Identifier(role)
    for q in ('GRANT USAGE ON SCHEMA public TO {}',
              'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}',
              'REVOKE INSERT, UPDATE, DELETE ON schema_migrations FROM {}',
              'GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {}'):
        raw.execute(sql.SQL(q).format(r))
    if log and not exists:
        log(f'Utente del database «{role}» creato (senza privilegi, soggetto alla Row-Level Security)')


def migrate(owner_url, log=print, app_role=None, app_password=None):
    """Porta lo schema all'ultima versione (crea lo schema di partenza se il database è vuoto). Ritorna la
    versione. Con app_role/app_password crea o aggiorna anche l'utente dell'app e i suoi permessi."""
    import psycopg
    with psycopg.connect(owner_url) as raw:
        raw.execute('SELECT pg_advisory_lock(%s)', (LOCK_ID,))
        try:
            has = lambda t: raw.execute('SELECT to_regclass(%s)', (f'public.{t}',)).fetchone()[0] is not None
            if not has('schema_migrations'):
                if not has('users'):
                    with open(SCHEMA_PG, encoding='utf-8') as f:
                        raw.execute(f.read())
                    if log:
                        log('Schema PostgreSQL di partenza creato')
                raw.execute('DROP TABLE IF EXISTS schema_version')          # prima versione del branch, senza storia
                raw.execute('CREATE TABLE schema_migrations (version integer PRIMARY KEY, name text NOT NULL, '
                            'applied_at timestamptz NOT NULL DEFAULT now())')
                raw.execute("INSERT INTO schema_migrations (version, name) VALUES (0, 'schema di partenza')")
                raw.commit()
            current = raw.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0]
            for version, name, body in MIGRATIONS:
                if version <= current:
                    continue
                with raw.transaction():
                    raw.execute(body)
                    raw.execute('INSERT INTO schema_migrations (version, name) VALUES (%s, %s)', (version, name))
                current = version
                if log:
                    log(f'Migrazione PostgreSQL applicata: {version:03d} {name}')
            if app_role and app_password:
                _grant_app_role(raw, app_role, app_password, log)
            raw.commit()
            return current
        finally:
            raw.execute('SELECT pg_advisory_unlock(%s)', (LOCK_ID,))
            raw.commit()
