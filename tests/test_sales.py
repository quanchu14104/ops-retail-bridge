import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from bridge.sales import import_sales


def test_paid_lines_are_filtered_atomic_and_replayable(tmp_path):
    journal = tmp_path / "payments.sqlite"
    target = tmp_path / "ops.sqlite"
    mapping = [{"product_id": "fresh", "ops_sku": "F1"}, {"product_id": "fresh2", "ops_sku": "F2"}]
    with sqlite3.connect(journal) as db:
        db.executescript("""
            CREATE TABLE journal(id); INSERT INTO journal VALUES ('stream');
            CREATE TABLE checkout(payment_code, order_id, order_code, kiosk_id, items);
            CREATE TABLE paid(seq, payment_code, paid_at);
        """)
        lines = json.dumps([["fresh", 2, 7000], ["dry", 5, 3000], ["fresh2", 1, 4500]])
        for code, kiosk in [(1, "K"), (2, "K"), (3, "other")]:
            db.execute("INSERT INTO checkout VALUES (?,?,?,?,?)", (code, str(code), f"O{code}", kiosk, lines))
        db.executemany("INSERT INTO paid VALUES (?,?,?)", [(1, 1, "2026-12-01"), (2, 3, "2026-12-01")])
    with sqlite3.connect(target) as db:
        db.executescript("""
            CREATE TABLE app_meta(key PRIMARY KEY, value); INSERT INTO app_meta VALUES ('frn_store', '18');
            CREATE TABLE products(id, sku); INSERT INTO products VALUES (10, 'F1');
            CREATE TABLE retail_sales(order_id, order_code, product_id, quantity, unit_price_vnd, paid_at,
                                      PRIMARY KEY(order_id, product_id));
        """)

    def sync():
        return import_sales(journal, target, "K", mapping, 18)

    with pytest.raises(ValueError, match="F2"):
        sync()
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT count(*) FROM retail_sales").fetchone() == (0,)
        db.execute("INSERT INTO products VALUES (20, 'F2')")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(sync) for _ in range(2)]
        assert sorted(job.result() for job in results) == [0, 2]
    with sqlite3.connect(target) as db:
        rows = db.execute("SELECT order_code, quantity, unit_price_vnd FROM retail_sales ORDER BY product_id")
        assert rows.fetchall() == [("O1", 2, 7000), ("O1", 1, 4500)]
        db.execute("DELETE FROM app_meta WHERE key != 'frn_store'")
    assert sync() == 0
