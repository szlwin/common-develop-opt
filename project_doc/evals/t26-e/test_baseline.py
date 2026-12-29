"""离线核对基线中的分组、分母和跨表关联。"""
import unittest
from unittest.mock import patch

import baseline


class BaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.values = {(group, key): (n, d) for group, key, n, d, _ in baseline.metrics()}

    def test_original_and_rescore_are_distinct(self):
        self.assertEqual(self.values["A124", "original_passed"], (34, 36))
        self.assertEqual(self.values["A124", "rescore_passed"], (36, 36))
        self.assertEqual(self.values["A124", "original_all_rounds"], (11, 12))

    def test_retry_does_not_replace_interruption(self):
        self.assertEqual(self.values["C-negative", "entry_read"], (0, 12))
        self.assertEqual(self.values["C-control", "completed_and_passed"], (1, 2))
        self.assertEqual(self.values["C-retry", "completed_and_passed"], (1, 1))
        self.assertEqual(self.values["all", "interrupted"], (3, 75))

    def test_comparable_costs_use_complete_rounds(self):
        self.assertEqual(self.values["A124", "mean_commands"], (190, 36))
        self.assertEqual(self.values["A124", "mean_excluding_cache"], (652063, 36))
        self.assertEqual(self.values["all", "sum_commands"], (339, 1))

    def test_missing_or_mismatched_trace(self):
        usage = {(r["run"], r["case_id"]): r for r in baseline.summary.check(baseline.summary.read("usage.csv"))}
        rows = baseline.read(baseline.EVALS / "t26-b/observed.csv")
        for changed in (rows[:-1], [dict(rows[0], trace_sha256=rows[1]["trace_sha256"]), *rows[1:]]):
            with patch.object(baseline, "read", return_value=changed), self.assertRaises(ValueError):
                baseline.observations("B", "t26-b/observed.csv", usage)


if __name__ == "__main__":
    unittest.main()
