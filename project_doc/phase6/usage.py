"""Summarize the de-identified paired Codex trials and keep failed runs visible."""
import csv
from pathlib import Path
from statistics import mean
import sys

CHECKS = {"P01": 7, "P02": 15, "P03": 15, "P04": 2, "P05": 6}
PATHS = ("expanded", "direct")


def read_trials(path):
    pairs = {}
    failed = []
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            case, route = row["case"], row["path"]
            key = case, route
            if case not in CHECKS or route not in PATHS:
                raise ValueError(f"unknown case or path: {key}")
            ms, tokens, cached, output = (
                int(row[k]) for k in ("ms", "input_tokens", "cached_input_tokens", "output_tokens")
            )
            if min(ms, tokens, output) <= 0 or not 0 <= cached <= tokens:
                raise ValueError(f"invalid duration or usage: {key}")
            total = tokens + output
            if row["status"] == "FAIL":
                failed.append((key, ms, total))
                continue
            if row["status"] != "PASS" or key in pairs:
                raise ValueError(f"invalid or repeated result: {key}")
            regression = int(row["regression_ms"])
            commands = 3 + (3 if route == "expanded" else 0) + (case == "P05")
            if (int(row["commands"]) != commands or int(row["checks"]) != CHECKS[case]
                    or not 0 < regression < ms):
                raise ValueError(f"missing checks or commands: {key}")
            pairs[key] = dict(ms=ms, regression_ms=regression, total=total,
                              cached_input=cached, excluding_cache=total-cached)
    missing = {(case, route) for case in CHECKS for route in PATHS} - pairs.keys()
    if missing:
        raise ValueError(f"incomplete pairs: {sorted(missing)}")
    return pairs, failed


def report(path):
    pairs, failed = read_trials(path)
    print("case expanded_ms direct_ms expanded_tokens direct_tokens")
    for case in CHECKS:
        a, b = (pairs[case, route] for route in PATHS)
        print(case, a["ms"], b["ms"], a["total"], b["total"])
    print("mean expanded direct reduction")
    for key in ("ms", "regression_ms", "total", "cached_input", "excluding_cache"):
        a, b = (mean(pairs[c, route][key] for c in CHECKS) for route in PATHS)
        change = f"{1-b/a:.1%}" if a else "n/a"
        print(key, round(a, 2), round(b, 2), change)
    print("failed runs, summed ms, summed tokens:", len(failed),
          sum(row[1] for row in failed), sum(row[2] for row in failed))


if __name__ == "__main__":
    report(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("usage.csv"))
