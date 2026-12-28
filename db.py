import os

import psycopg2
from flask import g

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies  (id SERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS employees  (id SERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS machines   (id SERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS jobs       (id SERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS units      (id SERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS dump_sites (id SERIAL PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS subcontractors (
  id SERIAL PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
  name TEXT NOT NULL, UNIQUE (company_id, name));
CREATE TABLE IF NOT EXISTS records (
  id SERIAL PRIMARY KEY, work_date DATE NOT NULL,
  company_id INTEGER NOT NULL REFERENCES companies(id),
  employee_id INTEGER NOT NULL REFERENCES employees(id),
  machine_id INTEGER NOT NULL REFERENCES machines(id),
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  quantity NUMERIC(12,2) NOT NULL DEFAULT 0, unit_id INTEGER NOT NULL REFERENCES units(id),
  dump_site_id INTEGER REFERENCES dump_sites(id),
  unit_price NUMERIC(14,2) DEFAULT 0, total NUMERIC(14,2) DEFAULT 0,
  subcontractor_id INTEGER REFERENCES subcontractors(id));

-- Yeni sürümün ekledikleri. Eski tablolardaki veriye dokunmaz.
ALTER TABLE records ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE records ADD COLUMN IF NOT EXISTS price_source TEXT;
CREATE INDEX IF NOT EXISTS records_date_idx ON records(work_date);

CREATE TABLE IF NOT EXISTS app_users (
  id SERIAL PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('yonetici','calisan')),
  employee_id INTEGER REFERENCES employees(id), active BOOLEAN NOT NULL DEFAULT TRUE,
  must_change BOOLEAN NOT NULL DEFAULT TRUE, fails INTEGER NOT NULL DEFAULT 0, locked_until TIMESTAMPTZ,
  CHECK (role = 'yonetici' OR employee_id IS NOT NULL));
CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- WhatsApp'taki kişi adı -> çalışan ve genelde kullandığı makine
CREATE TABLE IF NOT EXISTS wa_senders (
  name TEXT PRIMARY KEY, employee_id INTEGER REFERENCES employees(id),
  machine TEXT, ignored BOOLEAN NOT NULL DEFAULT FALSE);
CREATE TABLE IF NOT EXISTS aliases (
  kind TEXT NOT NULL CHECK (kind IN ('sirket','makine')), phrase TEXT NOT NULL, name TEXT NOT NULL,
  PRIMARY KEY (kind, phrase));
-- Görülen her mesajın kimliği: aynı dosya tekrar yüklenince yalnızca yeniler alınır
CREATE TABLE IF NOT EXISTS wa_messages (
  sender TEXT NOT NULL, sent_at TIMESTAMP NOT NULL, ord INTEGER NOT NULL, body TEXT NOT NULL,
  seen_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (sender, sent_at, ord));
CREATE TABLE IF NOT EXISTS slips (
  id SERIAL PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('is','mazot','not')),
  status TEXT NOT NULL DEFAULT 'bekliyor' CHECK (status IN ('bekliyor','onaylandi','reddedildi')),
  source TEXT NOT NULL CHECK (source IN ('whatsapp','site','excel')),
  sender TEXT, sent_at TIMESTAMP, message TEXT NOT NULL, detail TEXT NOT NULL,
  work_date DATE NOT NULL, employee_id INTEGER REFERENCES employees(id),
  company TEXT, subcontractor TEXT, machine TEXT, job TEXT, quantity NUMERIC(12,2), unit TEXT, dump_site TEXT,
  unit_price NUMERIC(14,2), hint TEXT, warnings TEXT NOT NULL DEFAULT '', reject_reason TEXT,
  record_id INTEGER, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  reviewed_by INTEGER REFERENCES app_users(id), reviewed_at TIMESTAMPTZ);
CREATE INDEX IF NOT EXISTS slips_status_idx ON slips(status, kind, work_date);
-- company_id boşsa genel fiyat, doluysa o şirkete özel fiyat
CREATE TABLE IF NOT EXISTS prices (
  id SERIAL PRIMARY KEY, company_id INTEGER REFERENCES companies(id),
  machine_id INTEGER NOT NULL REFERENCES machines(id), unit_id INTEGER NOT NULL REFERENCES units(id),
  price NUMERIC(14,2) NOT NULL CHECK (price > 0));
CREATE UNIQUE INDEX IF NOT EXISTS prices_uq ON prices (COALESCE(company_id, 0), machine_id, unit_id);
"""

# Supabase, public şemadaki tabloları ayrıca bir web API'siyle açar. Satır güvenliği açılınca
# o yoldan hiçbir şey okunamaz; bu site tabloların sahibi olarak bağlandığı için etkilenmez.
TABLES = """companies employees machines jobs units dump_sites subcontractors records app_users app_settings
wa_senders aliases wa_messages slips prices""".split()


def connect():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL tanımlı değil")
    return psycopg2.connect(url, connect_timeout=10)


def init_db():
    conn = connect()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(727201)")
            cur.execute(SCHEMA)
            for t in TABLES:
                cur.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
    finally:
        conn.close()


def conn():
    if "db" not in g:
        g.db = connect()
    return g.db


def close(_=None):
    c = g.pop("db", None)
    if c is not None:
        c.close()  # onaylanmamış işlem varsa geri alınır


def q(sql, args=(), one=False):
    """Sorguyu çalıştırır, satırları sözlük olarak döndürür. Kaydetmek için commit() gerekir."""
    with conn().cursor() as cur:
        cur.execute(sql, args)
        if cur.description is None:
            return cur.rowcount
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    return (rows[0] if rows else None) if one else rows


def commit():
    conn().commit()
