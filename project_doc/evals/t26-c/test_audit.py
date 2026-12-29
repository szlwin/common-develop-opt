"""T26-C 复核器的离线对照，不调用模型。"""
import json
import unittest

from audit import inspect

ENTRY = "name: common-develop-opt\n# 完整入口"


def stream(*events):
    return b"\n".join(json.dumps(event).encode() for event in (*events, {"type": "turn.completed"}))


def command(text, output=""):
    item = dict(id="cmd1", type="command_execution", command=text)
    return stream(dict(type="item.started", item=item),
                  dict(type="item.completed", item=dict(item, exit_code=0, status="completed",
                                                        aggregated_output=output)))


class AuditTest(unittest.TestCase):
    def test_no_command(self):
        self.assertEqual(inspect(stream(), ENTRY, "qa-time"), ("none", "", [], 0, 0))

    def test_entry_and_script_are_separate(self):
        raw = command("cat .codex/skills/common-develop-opt/SKILL.md", ENTRY)
        source, first, _, scripts, _ = inspect(raw, ENTRY, "qa-time")
        self.assertEqual((source, first, scripts), ("workspace", 1, 0))
        for text in ("python3 scripts/wk.py start", "wk begin"):
            self.assertEqual(inspect(command(text), ENTRY, "qa-time")[3], 1)

    def test_ambiguous_read(self):
        raw = command("head SKILL.md", "name: common-develop-opt")
        self.assertEqual(inspect(raw, ENTRY, "qa-time")[0], "review")

    def test_failed_or_unpaired(self):
        for raw in (stream({"type": "turn.failed"}), stream(dict(type="item.started", item=dict(
                type="command_execution", id="1", command="pwd")))):
            with self.assertRaises(ValueError):
                inspect(raw, ENTRY, "qa-time")

    def test_patch_must_be_in_scope(self):
        raw = stream(dict(type="item.completed", item=dict(type="file_change", status="completed",
                                                          changes=[dict(path="meeting.txt")])))
        self.assertEqual(inspect(raw, ENTRY, "edit-text")[-1], 1)
        for other in ("edit-typo", "qa-time"):
            with self.assertRaises(ValueError):
                inspect(raw, ENTRY, other)


if __name__ == "__main__":
    unittest.main()
