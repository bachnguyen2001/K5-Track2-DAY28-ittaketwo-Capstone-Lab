"""Bộ sinh dữ liệu XÁC ĐỊNH (cùng seed -> cùng bytes) cho crm.accounts, erp.orders, erp.credit_requests.

    python data/generator/generate.py --seed 28 --out data/seed/seed.sql
    sha256sum data/seed/seed.sql      # hai lần chạy phải ra cùng checksum

Không dùng thời gian hiện tại, không dùng hash() của Python (ngẫu nhiên theo tiến trình).
TODO(data): làm tên công ty/khu vực phong phú hơn; thêm tùy chọn chèn dòng bất thường để thử contract.
"""

from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

REGIONS = ["Hà Nội", "TP.HCM", "Đà Nẵng", "Hải Phòng", "Cần Thơ", "Bình Dương", "Đồng Nai", "Quảng Ninh"]
SEGMENT_CAP = {"sme": 400_000_000, "mid": 2_000_000_000, "enterprise": 10_000_000_000}
PREFIX = ["Công ty TNHH", "Công ty CP", "Tập đoàn", "Doanh nghiệp tư nhân"]
WORDS = ["Minh Phát", "An Khang", "Hòa Bình", "Thành Đạt", "Việt Tiến", "Phú Gia", "Sao Mai", "Hưng Thịnh",
         "Đại Dương", "Kim Long", "Tân Á", "Bảo Minh", "Nam Việt", "Hoàng Gia", "Trường Sơn", "Thiên Phúc"]
TRADES = ["Thiết bị Văn phòng", "Thương mại", "Giải pháp In ấn", "Nội thất", "Công nghệ", "Logistics"]
BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)
MILLION = 1_000_000


def q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def generate(seed: int, n_accounts: int, n_orders: int, n_requests: int) -> str:
    rng = random.Random(seed)
    lines = ["BEGIN;"]
    accounts = []
    for i in range(n_accounts):
        aid = f"C-{1001 + i}"
        segment = rng.choices(list(SEGMENT_CAP), weights=[6, 3, 1])[0]
        credit = rng.randrange(50, SEGMENT_CAP[segment] // MILLION + 1, 10) * MILLION
        name = f"{rng.choice(PREFIX)} {rng.choice(TRADES)} {rng.choice(WORDS)} {i + 1:03d}"
        ts = BASE_TIME + timedelta(minutes=rng.randrange(0, 60 * 24 * 30))
        accounts.append(aid)
        lines.append(
            "INSERT INTO crm.accounts VALUES "
            f"({q(aid)}, {q(name)}, {q(rng.choice(REGIONS))}, {q(segment)}, "
            f"{q(rng.choices(['active', 'paused', 'pending'], weights=[8, 1, 1])[0])}, {credit}, {q(ts.isoformat())});"
        )
    for i in range(n_orders):
        ts = BASE_TIME + timedelta(minutes=rng.randrange(0, 60 * 24 * 90))
        lines.append(
            "INSERT INTO erp.orders VALUES "
            f"({q(f'O-{100001 + i}')}, {q(rng.choice(accounts))}, {rng.randrange(1, 500) * MILLION}, "
            f"{q(rng.choices(['draft', 'confirmed', 'paid'], weights=[2, 4, 4])[0])}, {q(ts.isoformat())});"
        )
    for i in range(n_requests):
        ts = BASE_TIME + timedelta(minutes=rng.randrange(0, 60 * 24 * 90))
        lines.append(
            "INSERT INTO erp.credit_requests VALUES "
            f"({q(f'R-{500001 + i}')}, {q(rng.choice(accounts))}, {rng.randrange(10, 1000, 10) * MILLION}, "
            f"{q('Mở rộng kinh doanh mùa cao điểm')}, "
            f"{q(rng.choices(['submitted', 'approved', 'rejected'], weights=[3, 5, 2])[0])}, "
            f"{q(f'seed-{seed}-{i:06d}')}, {q(ts.isoformat())});"
        )
    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seed", type=int, default=28)
    p.add_argument("--accounts", type=int, default=200)
    p.add_argument("--orders", type=int, default=2000)
    p.add_argument("--requests", type=int, default=300)
    p.add_argument("--out", type=Path, default=Path("data/seed/seed.sql"))
    a = p.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(generate(a.seed, a.accounts, a.orders, a.requests).encode("utf-8"))
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
