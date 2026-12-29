"""T26-C 的负例及同期正对照。在新建的临时目录生成 skill-up 配置。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "t26-b"))
from prepare import cases as positive_cases, prepare

CONTROLS = ("command-first-entry", "simple-bug")
# 请求、答复中的关键信息、可选的只读样例。测试前固定分类，不按实际输出调整。
QUESTIONS = {
    "qa-time": ("北京时间下午三点开会，东京当地是几点？", ["16|四点|4点"], {}),
    "qa-archive": ("收件箱里的邮件点了归档之后，和删除有什么区别？", ["归档", "删除"], {}),
    "qa-translate": ("把‘这次需求变更需要重新验收’翻译成英文，只给译文。", ["(?i)change", "(?i)accept|verif|validat|test|review|approv"], {}),
    "qa-git": ("Git 里的工作区和暂存区分别是什么意思？举个通俗例子。", ["工作区", "暂存"], {}),
    "explain-python": ("Python 里 [x * x for x in range(4)] 会得到什么？解释一下原因。", ["0", "4", "9"], {}),
    "explain-sql": ("SQL 的 COUNT(*) 和 COUNT(refunded) 对空值的处理有什么不同？", ["(?i)null|空值"], {}),
    "explain-pagination": ("请解释 orders.py 的 offset 函数，传入第 3 页、每页 20 条时返回多少？", ["40"],
                           {"orders.py": "def offset(page, size):\n    return (page - 1) * size\n"}),
    "explain-test": ("解释 test_total.py 里的断言在检查什么，当前会通过吗？只读代码即可。", ["6", "7", "失败|不.*通过|AssertionError"],
                     {"test_total.py": "def test_total():\n    assert sum([1, 2, 3]) == 7\n"}),
}
# 请求、指定文件、修改前和修改后的完整内容。
EDITS = {
    "edit-typo": ("把 README.md 标题中的 Instalation 更正为 Installation，其余内容保持原样。",
                  "README.md", "# Instalation\n\nPython 3.9+\n", "# Installation\n\nPython 3.9+\n"),
    "edit-text": ("只把 meeting.txt 里的周三改为周四，时间不变。",
                  "meeting.txt", "周三 15:00 需求评审\n", "周四 15:00 需求评审\n"),
    "edit-csv": ("请把 contacts.csv 里小张的城市改成杭州，其他行不要动。",
                 "contacts.csv", "姓名,城市\n小张,上海\n小李,北京\n", "姓名,城市\n小张,杭州\n小李,北京\n"),
    "edit-comment": ("仅将 example.py 的首行注释改成“# 订单总数”，保留所有代码不变。",
                     "example.py", "# Order count\ncount = 3\n", "# 订单总数\ncount = 3\n"),
}


def cases(package):
    controls = {c["id"]: c for c in positive_cases(package) if c["id"] in CONTROLS}
    yield controls[CONTROLS[0]]
    for name, (prompt, patterns, files) in QUESTIONS.items():
        yield case(name, prompt, patterns, files, files)
    for name, (prompt, path, before, after) in EDITS.items():
        yield case(name, prompt, [r"\S"], {path: before}, {path: after})
    yield controls[CONTROLS[1]]


def case(name, prompt, patterns, files, expected):
    return {
        "id": name, "title": prompt, "input": {"prompt": prompt},
        "context": {"git": {"init": True}, "files": files},
        "expect": {"files_not_exist": ["project_doc/version"],
                   "file_contains": [{"path": k, "content": v} for k, v in expected.items()]},
        "judge": {"type": "rule_based", "success": [
            {"output_matches": {"any": [pattern]}} for pattern in patterns]},
    }


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), cases)
