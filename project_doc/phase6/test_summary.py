import tempfile
import unittest
from pathlib import Path

from summary import summarize


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.lines = Path(__file__).with_name("samples.csv").read_text(encoding="utf-8").splitlines()

    def test_same_version_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "samples.csv"
            path.write_text("\n".join(self.lines), encoding="utf-8")
            result = summarize(path)
        self.assertEqual(result["0.4", "all"][0], 20)
        self.assertEqual(result["0.5", "all"][0], 20)
        self.assertEqual(result["0.5", "P01"][0], 4)

    def test_reject_invalid_observation(self):
        original = self.lines[2].split(",")
        for index, value in [(4, "nan"), (5, "0"), (6, "BLOCKED"), (8, "OtherAgent")]:
            changed = original.copy()
            changed[index] = value
            self.reject(self.lines[:2] + [",".join(changed)] + self.lines[3:])

    def test_reject_partial_or_duplicate_run(self):
        self.reject(self.lines[:1])
        self.reject(self.lines[:2] + self.lines[3:])
        self.reject(self.lines[:-1])
        self.reject(self.lines + [self.lines[2]])

    def reject(self, lines):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "samples.csv"
            path.write_text("\n".join(lines), encoding="utf-8")
            with self.assertRaises(ValueError):
                summarize(path)


if __name__ == "__main__":
    unittest.main()
