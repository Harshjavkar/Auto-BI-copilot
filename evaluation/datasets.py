"""The three evaluation datasets. Deterministic, made up, no personal data to look up."""

from __future__ import annotations

import csv
import datetime as dt
import io
import random
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import make_sample_data  # noqa: E402

FILES = {"orders": "orders.csv", "shop": "shop.db", "energy": "energy.csv"}


def make_orders(path: Path) -> None:
    """The repository's sample file: 500 rows, mixed case, gaps, five duplicate rows."""
    make_sample_data.OUT = path
    make_sample_data.main()


def make_shop(path: Path) -> None:
    rng = random.Random(7)
    con = sqlite3.connect(path)
    con.executescript(
        """CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, city TEXT, segment TEXT, joined_on TEXT);
        CREATE TABLE products (product_id INTEGER PRIMARY KEY, product_name TEXT, category TEXT, unit_price REAL);
        CREATE TABLE sales (sale_id INTEGER PRIMARY KEY, customer_id INTEGER, product_id INTEGER,
          sold_on TEXT, quantity INTEGER, discount_pct REAL);"""
    )
    cities, segments = ["Pune", "Delhi", "Mumbai", "Chennai"], ["Consumer", "Business", "School"]
    start = dt.date(2023, 1, 1)
    con.executemany(
        "INSERT INTO customers VALUES (?,?,?,?)",
        [
            (i, rng.choice(cities), rng.choice(segments), str(start + dt.timedelta(rng.randrange(700))))
            for i in range(1, 81)
        ],
    )
    kinds = {"Paper": 4, "Pens": 2, "Desks": 150, "Lamps": 35, "Chairs": 90}
    products = [
        (n + 1, f"{kind} {size}", kind, round(base * factor, 2))
        for n, (kind, base, size, factor) in enumerate(
            (k, b, s, f) for k, b in kinds.items() for s, f in (("Basic", 1), ("Plus", 1.6), ("Pro", 2.7))
        )
    ]
    con.executemany("INSERT INTO products VALUES (?,?,?,?)", products)
    con.executemany(
        "INSERT INTO sales VALUES (?,?,?,?,?,?)",
        [
            (
                i,
                rng.randint(1, 72),  # customers 73 to 80 never bought anything
                rng.randint(1, 14),  # product 15 was never sold
                str(dt.date(2024, 1, 1) + dt.timedelta(rng.randrange(366))),
                rng.randint(1, 12),
                rng.choice([None, 0, 0, 5, 10, 20]),
            )
            for i in range(1, 1201)
        ],
    )
    con.commit()
    con.close()


def make_energy(path: Path) -> None:
    rng = random.Random(11)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["site", "reading_date", "kwh", "temperature_c", "is_holiday"])
    base = {"Harbor": 900, "Hill": 640, "Mill": 410, "Station": 1250}
    holidays = {(1, 1), (1, 26), (5, 1), (8, 15), (10, 2), (12, 25)}
    for offset in range(366):
        day = dt.date(2024, 1, 1) + dt.timedelta(offset)
        temperature = 26 - 9 * abs(6 - day.month) / 6 + rng.gauss(0, 2)
        holiday = (day.month, day.day) in holidays
        for site, level in base.items():
            kwh = level * (1 + (temperature - 20) / 60) * (0.6 if holiday else 1) + rng.gauss(0, level / 25)
            missing = rng.random() < 0.03
            writer.writerow(
                [site, day, "" if missing else round(kwh, 1), round(temperature, 1), str(holiday).lower()]
            )
    path.write_text(out.getvalue(), encoding="utf-8", newline="")


def make_all(folder: Path) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = {name: folder / file for name, file in FILES.items()}
    for path in paths.values():
        path.unlink(missing_ok=True)
    make_orders(paths["orders"])
    make_shop(paths["shop"])
    make_energy(paths["energy"])
    return paths
