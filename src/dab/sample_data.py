"""Deterministic synthetic e-commerce database used for demos, tests and evals.

A known anomaly is planted so the agent has something real to discover:
  From 2025-07-01 the West region almost stops buying Hardware, which pulls Q3 2025
  revenue below Q2 2025 even though the rest of the business keeps growing.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

import numpy as np

REGIONS = ["North", "South", "East", "West"]
SEGMENTS = ["Consumer", "SMB", "Enterprise"]
PRODUCTS = [
    # name, category, unit_price
    ("Pro Laptop 15", "Hardware", 1450.0),
    ("Workstation Tower", "Hardware", 2100.0),
    ("4K Monitor", "Hardware", 520.0),
    ("Edge Router", "Hardware", 340.0),
    ("Analytics Suite", "Software", 480.0),
    ("Security Shield", "Software", 260.0),
    ("Design Studio", "Software", 310.0),
    ("Onboarding Package", "Services", 900.0),
    ("Premium Support", "Services", 650.0),
    ("Wireless Mouse", "Accessories", 45.0),
    ("Mechanical Keyboard", "Accessories", 120.0),
    ("USB-C Dock", "Accessories", 180.0),
]
_CATEGORY_WEIGHT = {"Hardware": 0.30, "Software": 0.25, "Services": 0.15, "Accessories": 0.30}
ANOMALY_START = date(2025, 7, 1)
YEAR_START = date(2025, 1, 1)
YEAR_END = date(2025, 12, 31)

SCHEMA_SQL = """
CREATE TABLE customers (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL,
    region TEXT NOT NULL, segment TEXT NOT NULL, signup_date TEXT NOT NULL
);
CREATE TABLE products (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, unit_price REAL NOT NULL
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
    order_date TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE order_items (
    id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL, discount REAL NOT NULL
);
CREATE INDEX idx_orders_date ON orders(order_date);
CREATE INDEX idx_items_order ON order_items(order_id);
"""


def build_sample_db(path: Path | str, seed: int = 7, n_customers: int = 400, force: bool = False) -> Path:
    path = Path(path)
    if path.exists() and not force:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    rng = np.random.RandomState(seed)

    con = sqlite3.connect(path)
    con.executescript(SCHEMA_SQL)

    customers = []
    for cid in range(1, n_customers + 1):
        region = REGIONS[rng.choice(len(REGIONS), p=[0.25, 0.22, 0.23, 0.30])]
        segment = SEGMENTS[rng.choice(len(SEGMENTS), p=[0.45, 0.35, 0.20])]
        signup = date(2024, 1, 1) + timedelta(days=int(rng.randint(0, 700)))
        customers.append((cid, f"Customer {cid:04d}", f"customer{cid:04d}@example.com", region, segment, signup.isoformat()))
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", customers)
    con.executemany(
        "INSERT INTO products VALUES (?,?,?,?)",
        [(i + 1, n, c, p) for i, (n, c, p) in enumerate(PRODUCTS)],
    )

    cust_region = {c[0]: c[3] for c in customers}
    cat_of = {i + 1: p[1] for i, p in enumerate(PRODUCTS)}
    pids = list(cat_of)

    def product_probs(west_anomaly: bool) -> np.ndarray:
        w = []
        for pid in pids:
            cat = cat_of[pid]
            weight = _CATEGORY_WEIGHT[cat] / sum(1 for x in pids if cat_of[x] == cat)
            if west_anomaly and cat == "Hardware":
                weight *= 0.08
            w.append(weight)
        w = np.array(w)
        return w / w.sum()

    normal_p, anomaly_p = product_probs(False), product_probs(True)

    orders, items = [], []
    oid = iid = 0
    day = YEAR_START
    while day <= YEAR_END:
        growth = 1.0 + 0.025 * (day.month - 1)  # steady business growth through the year
        n_orders = max(1, int(rng.poisson(24 * growth)))
        for _ in range(n_orders):
            oid += 1
            cid = int(rng.randint(1, n_customers + 1))
            status = rng.choice(["completed", "cancelled", "refunded"], p=[0.92, 0.05, 0.03])
            orders.append((oid, cid, day.isoformat(), str(status)))
            west_anomaly = cust_region[cid] == "West" and day >= ANOMALY_START
            probs = anomaly_p if west_anomaly else normal_p
            for _ in range(int(rng.randint(1, 4))):
                iid += 1
                pid = int(rng.choice(pids, p=probs))
                qty = int(rng.randint(1, 4))
                disc = float(rng.choice([0.0, 0.05, 0.10, 0.15], p=[0.55, 0.2, 0.15, 0.1]))
                items.append((iid, oid, pid, qty, disc))
        day += timedelta(days=1)

    con.executemany("INSERT INTO orders VALUES (?,?,?,?)", orders)
    con.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", items)
    con.commit()
    con.close()
    return path
