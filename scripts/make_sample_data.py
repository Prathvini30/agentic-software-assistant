"""Create a deterministic sample dataset with KNOWN properties (used to verify profiling).

    python -m scripts.make_sample_data

Planted facts (all verified by tests):
  1020 rows = 1000 distinct orders + 20 exact duplicates of the first 20 rows
  quantity: 30 missing | discount: 50 missing | region: 15 values padded with a space
  order_date: 2024-01-01 .. 2024-12-30 (span 364 days) | unit_price: min 5.0, max 500.0
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

REGIONS = ["North", "South", "East", "West"]
PRODUCTS = ["Widget", "Gadget", "Doohickey"]
STATUSES = ["shipped", "pending", "returned"]
START = date(2024, 1, 1)
HEADER = ["order_id", "order_date", "region", "product", "quantity", "unit_price", "discount", "status"]


def build_rows() -> list[list]:
    rng = random.Random(42)
    rows = []
    for index in range(1000):
        if index == 0:
            day, price = START, 5.0
        elif index == 1:
            day, price = START + timedelta(days=364), 500.0
        else:
            day = START + timedelta(days=rng.randint(0, 364))
            price = round(rng.uniform(5, 500), 2)
        rows.append(
            [
                index + 1,
                day.isoformat(),
                rng.choice(REGIONS),
                rng.choice(PRODUCTS),
                rng.randint(1, 20),
                price,
                round(rng.uniform(0, 0.3), 2),
                rng.choice(STATUSES),
            ]
        )

    later = list(range(20, 1000))  # keep the first 20 rows clean so duplicates stay exact
    for index in rng.sample(later, 30):
        rows[index][4] = ""
    for index in rng.sample(later, 50):
        rows[index][6] = ""
    for index in rng.sample(later, 15):
        rows[index][2] = " North"

    return rows + [list(row) for row in rows[:20]]


def write_sample(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        writer.writerows(build_rows())
    return path


if __name__ == "__main__":
    target = write_sample(Path("data") / "samples" / "sales_sample.csv")
    print(f"Wrote {target}")