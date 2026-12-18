"""Summarize complete paired observations only. No external dependencies."""
import csv
import math
import statistics
import sys
from pathlib import Path


def summarize(path):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError("empty run")
    records = {}
    for row in rows:
        key = row["release"], row["case"], row["step"], int(row["repeat"])
        if key in records:
            raise ValueError(f"duplicate {key}")
        ms, tokens = float(row["ms"]), int(row["output_tokens"])
        if not math.isfinite(ms) or ms <= 0 or tokens <= 0:
            raise ValueError(f"invalid observation {key}")
        records[key] = row
    def take(*key):
        if key not in records:
            raise ValueError(f"missing {key}")
        return records.pop(key)

    count = max((key[3] for key in records if key[2] == "direct"), default=0)
    if count <= 0 or count % 2:
        raise ValueError("unbalanced order")
    cases = ["P01", "P02", "P03", "P04", "P05"]
    samples = {}
    for ver in ("0.4", "0.5"):
        for case in cases:
            created = take(ver, case, "create", 0)
            if created["status"] != "CREATED" or not created["phase"] or not created["risk"]:
                raise ValueError(f"creation failed: {case}")
            if case == "P05":
                for step, n in [("first", 0), ("resume", 1), ("resume", 2)]:
                    if take(ver, case, step, n)["status"] != "READY":
                        raise ValueError(f"resume failed: {ver}")
            for n in range(1, count + 1):
                a, b = [take(ver, case, step, n) for step in ("expanded", "direct")]
                if a["status"] != "READY" or not a["role"] or a["phase"] != created["phase"] or any(
                    a[k] != b[k] for k in ("status", "phase", "role", "risk")
                ):
                    raise ValueError(f"mismatched result: {case}")
                for group in (case, "all"):
                    samples.setdefault((ver, group), []).append(
                        [float(a["ms"]), float(b["ms"]), int(a["output_tokens"]), int(b["output_tokens"])])
    if records:
        raise ValueError("unexpected observations")
    return {key: (len(items), *map(statistics.mean, zip(*items))) for key, items in samples.items()}


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("samples.csv")
    print("release case pairs expanded_ms direct_ms expanded_tokens direct_tokens")
    for key, values in sorted(summarize(path).items()):
        print(*key, values[0], *(round(x, 2) for x in values[1:]))
