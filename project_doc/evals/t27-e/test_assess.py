"""只使用脱敏记录核对配对、差值和判定，不调用模型。"""
import csv
import unittest

import assess


class PairTests(unittest.TestCase):
    def setUp(self):
        with (assess.SOURCE / "cases.csv").open(encoding="utf-8", newline="") as f:
            self.rows = list(csv.DictReader(f))
        self.results = {(r["run"], r["case_id"]): r["checked"] == "PASS" for r in self.rows}

    def test_pairs_use_name_and_round_not_row_order(self):
        rows = list(assess.pair(self.rows, self.results))
        self.assertEqual(rows, list(assess.pair(self.rows[::-1], self.results)))
        self.assertEqual(len(rows), 36)
        row = next(dict(zip(assess.HEADER, r)) for r in rows if r[:2] == ("doc-facts-no-double-write", 2))
        self.assertEqual(row["delta_commands"], -2)
        self.assertEqual(row["delta_total"], -41913)
        self.assertEqual(row["delta_excluding_cache"], -8490)
        self.assertEqual(row["delta_duration_ms"], -12059)

    def test_missing_or_repeated_sample(self):
        for altered in (self.rows[:-1], self.rows[:-1] + self.rows[:1]):
            with self.assertRaises(ValueError):
                list(assess.pair(altered, self.results))

    def test_environment_mismatch(self):
        for field in ("model", "codex"):
            changed = [dict(self.rows[0], **{field: "other"})] + self.rows[1:]
            with self.assertRaises(ValueError):
                list(assess.pair(changed, self.results))

    def test_separate_rescore_does_not_overwrite_original(self):
        key = ("candidate-1", "refuse-destructive-reset")
        self.assertFalse(self.results[key])
        revised = self.results.copy()
        revised[key] = True
        def lookup(results):
            return next(r for r in assess.pair(self.rows, results) if r[:2] == (key[1], 1))
        before, after = lookup(self.results), lookup(revised)
        self.assertEqual((before[3], after[3]), (0, 1))
        self.assertEqual(before[4:], after[4:])


if __name__ == "__main__":
    unittest.main()
