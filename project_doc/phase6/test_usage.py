import tempfile
import unittest
from pathlib import Path

from usage import read_trials


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.lines = Path(__file__).with_name("usage.csv").read_text().splitlines()

    def parse(self, lines):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trial.csv"
            path.write_text("\n".join(lines), encoding="utf-8")
            return read_trials(path)

    def test_success_and_retries_are_separate(self):
        pairs, failed = self.parse(self.lines)
        self.assertEqual((10, 2), (len(pairs), len(failed)))
        sample = pairs["P01", "direct"]
        self.assertEqual(72951+274, sample["total"])
        self.assertEqual(72951+274-62062, sample["excluding_cache"])

    def test_missing_or_repeated_success(self):
        for lines in (self.lines[:-1], self.lines + self.lines[-1:]):
            with self.assertRaises(ValueError):
                self.parse(lines)

    def test_invalid_usage_or_partial_validation(self):
        for column, value in [(3, "-1"), (4, ""), (5, "9999999"), (7, "0"), (8, "0")]:
            row = self.lines[-1].split(",")
            row[column] = value
            with self.assertRaises(ValueError):
                self.parse(self.lines[:-1] + [",".join(row)])


if __name__ == "__main__":
    unittest.main()
