"""SQLite storage: schema, connection helper and small query helpers."""
import json
import sqlite3
from contextlib import contextmanager

from .config import settings, ts

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    sku TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '',      -- comma separated, lower case
    category TEXT NOT NULL DEFAULT '',     -- generic word, e.g. 'biscuit'
    unit TEXT NOT NULL,                    -- selling unit label: kg, packet, bottle...
    measure TEXT NOT NULL DEFAULT '',      -- 'kg' or 'l' when the unit has a weight/volume
    measure_qty REAL NOT NULL DEFAULT 0,   -- e.g. 0.5 for a 500 g pack
    loose INTEGER NOT NULL DEFAULT 0,      -- 1 = fractional quantities allowed
    price REAL NOT NULL,                   -- selling price per unit, GST inclusive (MRP style)
    gst_rate REAL NOT NULL,
    hsn TEXT NOT NULL,
    stock REAL NOT NULL DEFAULT 0,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    phone TEXT UNIQUE NOT NULL,
    name TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    items TEXT NOT NULL,                   -- JSON snapshot of lines
    discount_pct REAL NOT NULL DEFAULT 0,
    taxable_total REAL NOT NULL DEFAULT 0,
    tax_total REAL NOT NULL DEFAULT 0,
    total REAL NOT NULL,
    status TEXT NOT NULL,                  -- confirmed | refunded | cancelled
    message_id TEXT,                       -- Twilio MessageSid that created it
    fingerprint TEXT,                      -- normalised item set for near-duplicate checks
    raw_text TEXT,
    source TEXT,                           -- text | voice
    invoice_no TEXT,
    invoice_path TEXT,
    processing_ms INTEGER,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_orders_message ON orders(message_id) WHERE message_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    order_id INTEGER UNIQUE NOT NULL REFERENCES orders(id),
    amount REAL NOT NULL,
    due_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unpaid', -- unpaid | claimed | paid | refunded
    reminders_sent INTEGER NOT NULL DEFAULT 0,
    next_reminder_at TEXT,
    last_reminder_at TEXT,
    paid_at TEXT
);
CREATE TABLE IF NOT EXISTS processed_messages (
    sid TEXT PRIMARY KEY,
    phone TEXT,
    received_at TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    phone TEXT NOT NULL,
    direction TEXT NOT NULL,               -- in | out
    body TEXT,
    media_url TEXT,
    status TEXT,                           -- received | sent | simulated | failed: ...
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,                    -- refund | discount
    customer_phone TEXT,
    order_id INTEGER,
    payload TEXT,                          -- JSON
    status TEXT NOT NULL DEFAULT 'pending',-- pending | approved | rejected
    created_at TEXT,
    decided_at TEXT,
    decided_by TEXT
);
CREATE TABLE IF NOT EXISTS confirmations (
    id INTEGER PRIMARY KEY,
    phone TEXT NOT NULL,
    kind TEXT NOT NULL,                    -- duplicate_order
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',   -- open | accepted | declined | expired
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    phone TEXT,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS summaries (
    date TEXT PRIMARY KEY,
    sent_at TEXT
);
"""


def connect() -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


@contextmanager
def get_conn():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    settings.invoice_dir.mkdir(parents=True, exist_ok=True)
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)


def log_event(kind: str, phone: str | None = None, detail: dict | str | None = None, conn=None) -> None:
    if isinstance(detail, dict):
        detail = json.dumps(detail, ensure_ascii=False)
    sql = "INSERT INTO events(kind, phone, detail, created_at) VALUES (?,?,?,?)"
    if conn is not None:
        conn.execute(sql, (kind, phone, detail, ts()))
    else:
        with get_conn() as c:
            c.execute(sql, (kind, phone, detail, ts()))


def mark_processed(sid: str, phone: str) -> bool:
    """Record a message id. Returns False if it was already processed (duplicate delivery)."""
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO processed_messages(sid, phone, received_at) VALUES (?,?,?)",
            (sid, phone, ts()),
        )
        return cur.rowcount == 1


def get_or_create_customer(phone: str, name: str | None = None, conn=None) -> sqlite3.Row:
    def _run(c):
        row = c.execute("SELECT * FROM customers WHERE phone=?", (phone,)).fetchone()
        if row is None:
            c.execute("INSERT INTO customers(phone, name, created_at) VALUES (?,?,?)", (phone, name, ts()))
            row = c.execute("SELECT * FROM customers WHERE phone=?", (phone,)).fetchone()
        elif name and not row["name"]:
            c.execute("UPDATE customers SET name=? WHERE id=?", (name, row["id"]))
            row = c.execute("SELECT * FROM customers WHERE id=?", (row["id"],)).fetchone()
        return row

    if conn is not None:
        return _run(conn)
    with get_conn() as c:
        return _run(c)


def all_products() -> list[dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM products ORDER BY id")]
