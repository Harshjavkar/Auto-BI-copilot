"""Generate a deterministic sample CSV for Auto-BI Copilot contract/demo.

Writes data/samples/orders.csv (~500 rows) with deliberate quality issues:
- some nulls
- ~5 duplicate rows
- one numeric-as-text column
- inconsistent case in a category column
- one email column (PII)

No secrets. No external network. Deterministic output.
"""
from __future__ import annotations

import csv
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "samples" / "orders.csv"


def main() -> None:
    random.seed(42)
    OUT.parent.mkdir(parents=True, exist_ok=True)

    categories = ["Electronics", "electronics", "ELECTRONICS", "Furniture", "furniture", "Office"]
    regions = ["North", "South", "East", "West"]
    rows: list[dict[str, str]] = []
    for i in range(1, 496):  # 495 base rows + 5 duplicates = 500
        category = categories[(i - 1) % len(categories)]
        region = regions[(i - 1) % len(regions)]
        # numeric-as-text column (amount_text stored as string)
        amount_text = str(round(100 + (i * 7.35) % 5000, 2))
        quantity = "" if i % 37 == 0 else str((i % 9) + 1)  # some nulls
        customer_email = "" if i % 53 == 0 else f"customer{i}@example.com"  # some nulls + PII
        order_date = f"2025-{((i - 1) % 12) + 1:02d}-{((i - 1) % 28) + 1:02d}"
        notes = "" if i % 41 == 0 else (" priority " if i % 20 == 0 else "ok")
        rows.append(
            {
                "order_id": str(i),
                "order_date": order_date,
                "category": category,
                "region": region,
                "amount_text": amount_text,
                "quantity": quantity,
                "customer_email": customer_email,
                "notes": notes,
            }
        )

    # Add exactly 5 duplicate rows (full-row duplicates).
    for dup_idx in [10, 50, 100, 200, 300]:
        rows.append(dict(rows[dup_idx]))

    # Sprinkle a few null regions/amounts for realism (keeps deterministic count).
    for idx in [5, 15, 25]:
        rows[idx]["region"] = ""
        rows[idx]["amount_text"] = ""

    with OUT.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "order_id",
                "order_date",
                "category",
                "region",
                "amount_text",
                "quantity",
                "customer_email",
                "notes",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)

    print(f"Wrote {OUT} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
