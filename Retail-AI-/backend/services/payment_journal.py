"""Durable checkout prices and confirmed PayOS payments for the local sales bridge."""
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from backend.services.assisted_orders import AssistedOrderRecord

ROOT = Path(__file__).resolve().parents[2]


def _connect(path: str) -> sqlite3.Connection:
    target = ROOT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS checkout (
            payment_code INTEGER PRIMARY KEY, order_id TEXT NOT NULL, order_code TEXT NOT NULL,
            kiosk_id TEXT NOT NULL, total_vnd INTEGER NOT NULL, items TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS paid (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            payment_code INTEGER NOT NULL UNIQUE REFERENCES checkout(payment_code),
            paid_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS journal (id TEXT PRIMARY KEY);
        INSERT INTO journal SELECT lower(hex(randomblob(16)))
            WHERE NOT EXISTS (SELECT 1 FROM journal);
    """)
    return conn


def save_checkout(path: str, payment_code: int, order: AssistedOrderRecord) -> None:
    if not path:
        return
    items = [(i.product_id, i.quantity, i.unit_price_vnd) for i in order.items]
    with closing(_connect(path)) as conn, conn:
        conn.execute("INSERT INTO checkout VALUES (?, ?, ?, ?, ?, ?)",
                     (payment_code, str(order.order_id), order.order_code, order.kiosk_id,
                      order.total_vnd, json.dumps(items)))


def confirm_payment(path: str, payment_code: int, amount: int, timestamp: str | None) -> None:
    if not path:
        return
    when = datetime.fromisoformat(timestamp) if timestamp else datetime.now(UTC)
    if when.tzinfo is None:  # PayOS returns Vietnamese local time.
        when = when.replace(tzinfo=timezone(timedelta(hours=7)))
    with closing(_connect(path)) as conn, conn:
        conn.execute("""
            INSERT INTO paid(payment_code, paid_at)
            SELECT payment_code, ? FROM checkout WHERE payment_code = ? AND total_vnd <= ?
            ON CONFLICT(payment_code) DO NOTHING
        """, (when.astimezone(UTC).isoformat(), payment_code, amount))
