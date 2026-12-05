
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.getenv("SQLITE_PATH", "rizqi.sqlite3")


@contextmanager
def db_conn():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")

    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db():
    with db_conn() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS shops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL REFERENCES shops(id),
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            price TEXT NOT NULL,
            photo_file_id TEXT,
            stock INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL REFERENCES shops(id),
            product_id INTEGER NOT NULL REFERENCES products(id),
            customer_id INTEGER NOT NULL,
            customer_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            address TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price TEXT NOT NULL,
            total TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'new',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS subscription_codes (
            code TEXT PRIMARY KEY,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            used_by INTEGER,
            used_at TEXT
        );

        CREATE TABLE IF NOT EXISTS merchant_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            code TEXT NOT NULL UNIQUE,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
        );
        """)

        # إضافة مدة الاشتراك إذا لم يكن العمود موجوداً
        columns = {
            row["name"]
            for row in con.execute(
                "PRAGMA table_info(subscription_codes)"
            ).fetchall()
        }

        if "duration_days" not in columns:
            con.execute("""
                ALTER TABLE subscription_codes
                ADD COLUMN duration_days INTEGER NOT NULL DEFAULT 30
            """)

        con.executescript("""
        CREATE INDEX IF NOT EXISTS idx_products_shop
        ON products(shop_id, active);

        CREATE INDEX IF NOT EXISTS idx_orders_shop
        ON orders(shop_id, id);

        CREATE INDEX IF NOT EXISTS idx_subscriptions_owner
        ON merchant_subscriptions(owner_id, status);

        CREATE INDEX IF NOT EXISTS idx_codes_used
        ON subscription_codes(used_by);
        """)
