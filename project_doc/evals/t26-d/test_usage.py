"""T26-D 用量统计的离线复核。"""
import unittest

from extract import command_count, usage
from summary import check, read


class UsageTests(unittest.TestCase):
    def test_frozen_runs(self):
        rows = check(read("usage.csv"))
        self.assertEqual(len(rows), 75)
        self.assertEqual(sum(r["status"] == "PASS" for r in rows), 72)
        self.assertEqual(sum(r["commands"] for r in rows), 339)
        self.assertEqual(sum(r["total"] for r in rows), 7711448)
        self.assertEqual(sum(r["excluding_cache"] for r in rows), 1236121)
        self.assertEqual(sum(r["total"] for r in rows if r["status"] == "ERROR"), 350072)

    def test_duplicates_and_missing(self):
        rows = read("usage.csv")
        with self.assertRaises(ValueError):
            check(rows[:-1])
        with self.assertRaises(ValueError):
            check([rows[0], *rows[:1], *rows[2:]])

    def test_invalid_cache(self):
        rows = read("usage.csv")
        rows[0]["cached_input_tokens"] = int(rows[0]["input_tokens"]) + 1
        with self.assertRaises(ValueError):
            check(rows)

    def test_partial_snapshot_counted_once(self):
        row = dict(status="ERROR", input_tokens=20, output_tokens=4)
        usage_data = dict(input_tokens=20, output_tokens=4, cached_input_tokens=12, total_tokens=24)
        snapshot = dict(type="event_msg", payload=dict(type="token_count", info=dict(total_token_usage=usage_data)))
        events = [dict(type="turn.failed", error={"message": "usage limit"})]
        self.assertEqual(usage(row, events, [snapshot, snapshot]), [20, 12, 4])
        with self.assertRaises(ValueError):
            usage(dict(row, input_tokens=40), events, [snapshot, snapshot])
        with self.assertRaises(ValueError):
            usage(dict(row, status="PASS"), events, [snapshot])

    def test_partial_commands_must_match(self):
        item = dict(type="command_execution", id="c1", command="pwd")
        start = dict(type="item.started", item=item)
        end = dict(type="item.completed", item=dict(item, exit_code=0))
        self.assertEqual(command_count(b"", [start, end], "ERROR"), 1)
        for events in ([start], [end], [start, start, end], [start, end, end]):
            with self.assertRaises(ValueError):
                command_count(b"", events, "ERROR")


if __name__ == "__main__":
    unittest.main()
