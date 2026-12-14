#!/usr/bin/env python3

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Generate the synthetic city dataset for the ``csv_report`` scenario.

The dataset is fully synthetic: city names are invented from word fragments,
populations follow a heavy-tailed distribution, and coordinates are drawn
inside an approximate bounding box of each US state. Output is deterministic
for a given seed, so the committed CSV can always be regenerated bit-for-bit.

Usage (from 03-benchmarking/):
    python3 fixtures/tier2/gen_cities_csv.py            # (re)write the CSV
    python3 fixtures/tier2/gen_cities_csv.py --answers  # print reference answers

``--answers`` reads the CSV and prints the expected results for every question
in agent_scenarios/tier2/csv_report.md, for manual review of the agent's
report. It is kept out of the workspace template so the agent never sees it.
"""

from __future__ import annotations

import argparse
import csv
import random
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CSV = HERE / "csv_report" / "cities.csv"
SEED = 20260401
ROWS = 1000
MIN_POP = 36_000
MAX_POP = 8_500_000

# name, lat_min, lat_max, lon_min, lon_max, relative share of rows
STATES = [
    ("Alabama", 30.2, 35.0, -88.5, -84.9, 12),
    ("Alaska", 55.0, 64.8, -150.0, -131.0, 3),
    ("Arizona", 31.3, 37.0, -114.8, -109.0, 25),
    ("Arkansas", 33.0, 36.5, -94.6, -89.6, 8),
    ("California", 32.5, 42.0, -124.4, -114.1, 200),
    ("Colorado", 37.0, 41.0, -109.0, -102.0, 25),
    ("Connecticut", 41.0, 42.0, -73.7, -71.8, 10),
    ("Delaware", 38.5, 39.8, -75.8, -75.0, 2),
    ("Florida", 24.5, 31.0, -87.6, -80.0, 75),
    ("Georgia", 30.4, 35.0, -85.6, -80.8, 18),
    ("Hawaii", 18.9, 22.2, -160.2, -154.8, 2),
    ("Idaho", 42.0, 49.0, -117.2, -111.0, 7),
    ("Illinois", 37.0, 42.5, -91.5, -87.5, 35),
    ("Indiana", 37.8, 41.8, -88.1, -84.8, 15),
    ("Iowa", 40.4, 43.5, -96.6, -90.1, 10),
    ("Kansas", 37.0, 40.0, -102.1, -94.6, 10),
    ("Kentucky", 36.5, 39.1, -89.6, -81.9, 5),
    ("Louisiana", 29.0, 33.0, -94.0, -89.0, 10),
    ("Maine", 43.0, 47.5, -71.1, -66.9, 2),
    ("Maryland", 37.9, 39.7, -79.5, -75.0, 6),
    ("Massachusetts", 41.2, 42.9, -73.5, -69.9, 30),
    ("Michigan", 41.7, 48.3, -90.4, -82.4, 30),
    ("Minnesota", 43.5, 49.4, -97.2, -89.5, 22),
    ("Mississippi", 30.2, 35.0, -91.7, -88.1, 5),
    ("Missouri", 36.0, 40.6, -95.8, -89.1, 13),
    ("Montana", 44.4, 49.0, -116.0, -104.0, 4),
    ("Nebraska", 40.0, 43.0, -104.1, -95.3, 3),
    ("Nevada", 35.0, 42.0, -120.0, -114.0, 9),
    ("New Hampshire", 42.7, 45.3, -72.6, -70.6, 3),
    ("New Jersey", 38.9, 41.4, -75.6, -73.9, 25),
    ("New Mexico", 31.3, 37.0, -109.0, -103.0, 6),
    ("New York", 40.5, 45.0, -79.8, -71.8, 13),
    ("North Carolina", 33.8, 36.6, -84.3, -75.5, 22),
    ("North Dakota", 45.9, 49.0, -104.0, -96.6, 3),
    ("Ohio", 38.4, 42.0, -84.8, -80.5, 22),
    ("Oklahoma", 33.6, 37.0, -103.0, -94.4, 10),
    ("Oregon", 42.0, 46.3, -124.6, -116.5, 15),
    ("Pennsylvania", 39.7, 42.3, -80.5, -74.7, 12),
    ("Rhode Island", 41.1, 42.0, -71.9, -71.1, 4),
    ("South Carolina", 32.0, 35.2, -83.4, -78.5, 9),
    ("South Dakota", 42.5, 45.9, -104.1, -96.4, 2),
    ("Tennessee", 35.0, 36.7, -90.3, -81.6, 16),
    ("Texas", 25.8, 36.5, -106.6, -93.5, 110),
    ("Utah", 37.0, 42.0, -114.1, -109.0, 20),
    ("Vermont", 42.7, 45.0, -73.4, -71.5, 1),
    ("Virginia", 36.5, 39.5, -83.7, -75.2, 15),
    ("Washington", 45.5, 49.0, -124.8, -116.9, 30),
    ("West Virginia", 37.2, 40.6, -82.6, -77.7, 2),
    ("Wisconsin", 42.5, 47.1, -92.9, -86.8, 15),
    ("Wyoming", 41.0, 45.0, -111.1, -104.1, 2),
]

PREFIXES = [
    "Alder", "Amber", "Ash", "Aspen", "Bay", "Birch", "Bramble", "Briar",
    "Brook", "Cedar", "Clover", "Cobalt", "Copper", "Crane", "Crest", "Cypress",
    "Drift", "Dune", "Eagle", "Elm", "Ember", "Falcon", "Fern", "Fox", "Gale",
    "Glen", "Granite", "Harbor", "Hazel", "Heron", "Hickory", "Iron", "Ivy",
    "Juniper", "Kestrel", "Lantern", "Lark", "Laurel", "Linden", "Maple",
    "Marsh", "Mesa", "Mill", "Moss", "Nettle", "Oak", "Orchard", "Osprey",
    "Pebble", "Pine", "Quail", "Quarry", "Raven", "Reed", "Ridge", "Rook",
    "Rowan", "Sage", "Sable", "Silver", "Sparrow", "Spruce", "Stone", "Summit",
    "Thistle", "Thorn", "Tide", "Timber", "Upland", "Vale", "Willow", "Wren",
    "Yarrow",
]

SUFFIXES = [
    "ton", "ville", "field", "ford", "port", "wood", "dale", "burg", "mont",
    "haven", "bury", "stead", " Falls", " Springs", " Heights", " Crossing",
    " Harbor", " Point", " City", " Grove", " Junction", " Park", " Bluff",
    " Landing",
]


def _population(rng: random.Random) -> int:
    u = 1.0 - rng.random()  # (0, 1]
    return min(MAX_POP, int(MIN_POP / u ** (1 / 1.15)))


def generate(seed: int = SEED, rows: int = ROWS) -> list[dict]:
    rng = random.Random(seed)  # nosec B311 # deterministic synthetic benchmark data, not security
    names = [p + s for p in PREFIXES for s in SUFFIXES]
    rng.shuffle(names)

    total_share = sum(s[-1] for s in STATES)
    counts = [max(1, round(rows * s[-1] / total_share)) for s in STATES]
    # Absorb rounding drift in the largest state so the row count is exact.
    counts[counts.index(max(counts))] += rows - sum(counts)

    records = []
    name_iter = iter(names)
    for (state, lat0, lat1, lon0, lon1, _), n in zip(STATES, counts):
        for _ in range(n):
            records.append({
                "City": next(name_iter),
                "State": state,
                "Population": _population(rng),
                "lat": round(rng.uniform(lat0, lat1), 6),
                "lon": round(rng.uniform(lon0, lon1), 6),
            })
    rng.shuffle(records)
    return records


def write_csv(records: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["City", "State", "Population", "lat", "lon"],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(records)


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [
            {**r, "Population": int(r["Population"]),
             "lat": float(r["lat"]), "lon": float(r["lon"])}
            for r in csv.DictReader(fh)
        ]


def _by_pop(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (-r["Population"], r["City"]))


def _fmt(r: dict) -> str:
    return f"{r['City']}, {r['State']} — {r['Population']:,}"


def print_answers(rows: list[dict]) -> None:
    out = []

    tx = _by_pop([r for r in rows if r["State"] == "Texas"
                  and r["Population"] >= 250_000])
    out.append("1. Texas cities with population >= 250,000 (descending)")
    out += [f"   {_fmt(r)}" for r in tx]
    out.append(f"   count={len(tx)} total={sum(r['Population'] for r in tx):,}")

    north = _by_pop([r for r in rows if r["lat"] > 45.0
                     and r["Population"] >= 150_000])
    out.append("\n2. Cities with lat > 45.0 and population >= 150,000")
    out += [f"   {_fmt(r)} (lat {r['lat']})" for r in north]
    out.append(f"   count={len(north)}")

    out.append("\n3. Florida vs. Ohio")
    for state in ("Florida", "Ohio"):
        sub = _by_pop([r for r in rows if r["State"] == state])
        pops = [r["Population"] for r in sub]
        out.append(
            f"   {state}: count={len(sub)} total={sum(pops):,} "
            f"mean={round(statistics.mean(pops)):,} "
            f"median={statistics.median(pops):,}"
        )
        out += [f"      {_fmt(r)}" for r in sub[:3]]

    band = sorted(
        (r for r in rows if 50_000 <= r["Population"] <= 90_000),
        key=lambda r: (r["City"], r["State"]),
    )
    out.append("\n4. Population between 50,000 and 90,000 inclusive")
    out.append(f"   count={len(band)}; first 8 alphabetically:")
    out += [f"   {_fmt(r)}" for r in band[:8]]

    mountain = _by_pop([r for r in rows if r["State"] in
                        ("Arizona", "Colorado", "Nevada", "Utah")])
    out.append("\n5. Arizona + Colorado + Nevada + Utah")
    out.append(f"   count={len(mountain)} "
               f"total={sum(r['Population'] for r in mountain):,}")
    out += [f"   {_fmt(r)}" for r in mountain[:5]]

    print("\n".join(out))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_CSV,
                        help=f"CSV path (default: {DEFAULT_CSV})")
    parser.add_argument("--answers", action="store_true",
                        help="print reference answers for the CSV instead of writing it")
    args = parser.parse_args()

    if args.answers:
        if not args.out.is_file():
            print(f"CSV not found: {args.out}", file=sys.stderr)
            return 2
        print_answers(read_csv(args.out))
        return 0

    write_csv(generate(), args.out)
    print(f"wrote {ROWS} rows to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
