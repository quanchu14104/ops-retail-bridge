"""Import confirmed kiosk sales into the local Ops Chest SQLite database."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path


def import_sales(journal: Path, target: Path, kiosk: str, mapping: list[dict], store_id: int) -> int:
    if not journal.is_file():  # The first checkout creates the journal.
        return 0
    sku_by_product = {r["product_id"]: r["ops_sku"] for r in mapping}
    if len(sku_by_product) != len(mapping) or len(set(sku_by_product.values())) != len(mapping):
        raise ValueError("Ánh xạ SKU tươi bị trùng")
    written = 0
    with closing(sqlite3.connect(journal.resolve().as_uri() + "?mode=ro", uri=True)) as src, \
         closing(sqlite3.connect(target.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        stream_id = src.execute("SELECT id FROM journal").fetchone()[0]
        cursor_key = f"retail_sales:{stream_id}:{kiosk}"
        db.execute("PRAGMA foreign_keys = ON")
        while True:
            with db:
                db.execute("BEGIN IMMEDIATE")
                cursor = db.execute("SELECT value FROM app_meta WHERE key=?", (cursor_key,)).fetchone()
                batch = src.execute("""
                    SELECT p.seq, p.paid_at, c.order_id, c.order_code, c.items
                    FROM paid p JOIN checkout c USING(payment_code)
                    WHERE p.seq > ? AND c.kiosk_id = ? ORDER BY p.seq LIMIT 200
                """, (int(cursor[0]) if cursor else 0, kiosk)).fetchall()
                if not batch:
                    return written
                store = db.execute("SELECT value FROM app_meta WHERE key='frn_store'").fetchone()
                if not store or int(store[0]) != store_id:
                    raise ValueError("Điểm bán Ops Chest khác với điểm bán của bảng ánh xạ")
                products = dict(db.execute("SELECT sku, id FROM products"))
                for _, paid_at, order_id, order_code, raw in batch:
                    for retail_id, qty, price in json.loads(raw):
                        sku = sku_by_product.get(retail_id)
                        if sku is None:
                            continue
                        if sku not in products:
                            raise ValueError(f"SKU {sku} có trong bảng ánh xạ nhưng thiếu ở Ops Chest")
                        row = db.execute("""
                            INSERT INTO retail_sales
                                (order_id, order_code, product_id, quantity, unit_price_vnd, paid_at)
                            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(order_id, product_id) DO NOTHING
                        """, (order_id, order_code, products[sku], qty, price, paid_at))
                        written += row.rowcount
                db.execute("""
                    INSERT INTO app_meta(key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """, (cursor_key, str(batch[-1][0])))
