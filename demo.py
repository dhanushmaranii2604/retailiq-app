"""Demo mode: a separate sample database so the app can be shown safely without real shop data."""
import contextvars
import datetime as dt
import random
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REAL = ROOT / "data" / "retailiq.db"
DEMO = ROOT / "data" / "demo.db"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
ctx = contextvars.ContextVar("demo", default=False)


def on():
    return ctx.get()


def path():
    return DEMO if ctx.get() else REAL


SCHEMA = """
CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT, category TEXT, price REAL, stock INTEGER, cost_price REAL);
CREATE TABLE sales(id INTEGER PRIMARY KEY, product_id INTEGER, quantity INTEGER, unit_price REAL, sale_date TEXT, bill_id TEXT);
CREATE TABLE credits(id INTEGER PRIMARY KEY AUTOINCREMENT, customer_name TEXT, amount REAL, phone TEXT DEFAULT '', created_at TEXT, status TEXT DEFAULT 'pending');
CREATE TABLE expenses(id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, category TEXT, amount REAL, note TEXT DEFAULT '');
CREATE TABLE sentiment_log(id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, kind TEXT, text TEXT, label TEXT, score REAL, reason TEXT);
CREATE TABLE stock_ledger(id INTEGER PRIMARY KEY, created_at TEXT, product_id INTEGER, delta INTEGER, reason TEXT, ref TEXT);
CREATE TABLE activity_log(id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, action TEXT, detail TEXT);
"""
PRODUCTS = [("Saree", "Ethnic", 1800, 1150, 14, 5), ("Kurta", "Ethnic", 950, 580, 22, 4), ("Dupatta", "Ethnic", 350, 190, 3, 3),
            ("Formal Trousers", "Menswear", 1100, 700, 18, 4), ("Men's Jeans", "Menswear", 1400, 880, 2, 5), ("Casual Shirt", "Menswear", 850, 520, 4, 4),
            ("T-Shirt", "Menswear", 450, 260, 30, 5), ("Leggings", "Womenswear", 399, 210, 40, 3), ("Kids Frock", "Kidswear", 650, 380, 9, 2),
            ("Belt", "Accessories", 300, 150, 25, 2), ("Socks", "Accessories", 120, 60, 0, 3), ("Cap", "Accessories", 250, 120, 16, 1),
            ("Sandals", "Footwear", 700, 420, 12, 3), ("Jacket", "Footwear", 2200, 1500, 6, 1)]
DEAD = {"Jacket", "Cap"}


def build():
    DEMO.parent.mkdir(exist_ok=True)
    if DEMO.exists():
        DEMO.unlink()
    c = sqlite3.connect(str(DEMO))
    c.executescript(SCHEMA)
    rnd = random.Random(7)
    today = dt.datetime.now(IST).date()
    for i, (n, cat, p, k, st, _) in enumerate(PRODUCTS, 1):
        c.execute("INSERT INTO products VALUES (?,?,?,?,?,?)", (i, n, cat, p, st, k))
    ids = list(range(1, len(PRODUCTS) + 1))
    wts = [w for *_, w in PRODUCTS]
    for back in range(75, -1, -1):
        d = today - dt.timedelta(days=back)
        for _ in range(int(rnd.randint(6, 13) * (1.4 if d.weekday() >= 5 else 1.0))):
            bill = "%08x" % rnd.getrandbits(32)
            for pid in set(rnd.choices(ids, wts, k=rnd.randint(1, 3))):
                if PRODUCTS[pid - 1][0] in DEAD and back < 35:
                    continue
                c.execute("INSERT INTO sales (product_id, quantity, unit_price, sale_date, bill_id) VALUES (?,?,?,?,?)",
                          (pid, rnd.choice([1, 1, 1, 2]), PRODUCTS[pid - 1][2], d.isoformat(), bill))
    for n, a, ph, ago, st in [("Ramesh Kumar", 2400, "9845012345", 12, "pending"), ("Lakshmi Devi", 1350, "9900112233", 5, "pending"),
                              ("Suresh Babu", 4200, "", 21, "pending"), ("Anitha", 800, "9731000111", 2, "pending"), ("Mohammed Ali", 1900, "9886000222", 30, "paid")]:
        c.execute("INSERT INTO credits (customer_name, amount, phone, created_at, status) VALUES (?,?,?,?,?)", (n, a, ph, (today - dt.timedelta(days=ago)).isoformat() + " 11:00:00", st))
    m1 = today.replace(day=1)
    for d, cat, a, note in [(m1, "Rent", 15000, "Shop rent"), (m1, "Salary", 24000, "2 staff"), (m1 + dt.timedelta(days=4), "Electricity", 3200, "EB bill"),
                            (today - dt.timedelta(days=3), "Transport", 900, "Stock delivery"), (today - dt.timedelta(days=1), "Supplies", 650, "Bags and tags")]:
        if d <= today:
            c.execute("INSERT INTO expenses (date, category, amount, note) VALUES (?,?,?,?)", (d.isoformat(), cat, a, note))
    for ago, kind, t, lab, sc, why in [(1, "customer", "Very good quality saree, loved it", "positive", .9, "praise for quality"), (2, "customer", "Delivery was late and staff was rude", "negative", -.8, "complaint about service"),
                                       (3, "customer", "Price is okay", "neutral", 0, "no strong feeling"), (4, "customer", "Great collection for the festival", "positive", .8, "positive about range"),
                                       (5, "owner", "Sales are going really well this week", "positive", .7, "optimistic tone"), (6, "customer", "Size was wrong, no exchange given", "negative", -.7, "exchange issue"),
                                       (2, "owner", "Stock is finishing, worried about Saturday", "negative", -.4, "worried tone")]:
        c.execute("INSERT INTO sentiment_log (created_at, kind, text, label, score, reason) VALUES (?,?,?,?,?,?)", ((dt.datetime.now(IST) - dt.timedelta(days=ago)).strftime("%Y-%m-%d %H:%M:%S"), kind, t, lab, sc, why))
    c.commit()
    c.close()


def ensure():
    if not DEMO.exists() or time.time() - DEMO.stat().st_mtime > 6 * 3600 and False:
        build()
