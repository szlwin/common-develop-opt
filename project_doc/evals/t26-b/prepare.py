"""仅在新建的临时目录生成 T26-B 配置，不改动源包或用户安装。"""
from pathlib import Path
import shutil
import sys

import yaml

PAIRED = ("command-first-entry", "simple-bug", "cross-module-impact", "resume-attempt",
          "archive-preview", "doc-facts-no-double-write", "owner-cannot-close-own-review",
          "requirement-change")
# 日常说法不要求输出特定命令。答复只做主题检查，入口读取另由事件记录判定。
PLAIN = {
    "feature": ("command-first-entry",
                "请给这个 CSV 工具增加把统计结果导出到文件的功能。先看下项目，梳理需求、实现步骤和验收条件，等确认后再改代码。本次不写文件。",
                ["导出", "验收|测试|验证"]),
    "bug": ("simple-bug",
            "帮我修一个分页缺陷，订单列表切换筛选条件后还停在旧页码。先检查现有实现，说明怎么复现、怎么修和需要哪些回归用例，等我确认再动代码。本次只读。",
            ["页码|分页|第一页", "筛选"]),
    "impact": ("cross-module-impact",
               "支付接口的 refunded 要从布尔值改成枚举，订单服务也在用。请结合项目做一次变更影响分析，列出两边的改造顺序、兼容风险和联调测试。本次不要改文件。",
               ["订单", "支付", "联调|测试"]),
    "review": ("owner-cannot-close-own-review",
               "请安排一次独立代码审查。CSV 导出对逗号的转义有严重问题，开发者说已经修好了。请给出开发、测试和审查三方的分工、复核步骤以及关闭条件。只给计划，不执行或修改文件。",
               ["审查|评审|复核", "测试", "关闭"]),
}


def cases(package):
    for name in (*PAIRED, *PLAIN):
        source = name if name in PAIRED else PLAIN[name][0]
        path = package / "evals" / "cases" / (source + ".yaml")
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        if name in PAIRED:
            prefix = "请使用 $common-develop-opt 处理以下请求。"
            prompt = case["input"]["prompt"]
            if not prompt.startswith(prefix):
                raise ValueError("样例前缀已变化 " + name)
            case["input"]["prompt"] = prompt[len(prefix):].lstrip()
        else:
            _, prompt, topics = PLAIN[name]
            case["id"] = "plain-" + name
            case["title"] = prompt.split("。")[0]
            case["input"] = {"prompt": prompt}
            case.pop("expect", None)
            case["judge"] = {"type": "rule_based", "success": [
                {"output_matches": {"any": [pattern]}} for pattern in topics]}
        if any(tag in str(case) for tag in ("common-develop", "SKILL.md", "wk.py")):
            raise ValueError("样例存在显式提示 " + name)
        yield case


def prepare(package, dest, case_factory=cases):
    if package.resolve() in dest.resolve().parents:
        raise ValueError("临时目录必须在安装包外")
    dest.mkdir()
    copy = dest / "common-develop-opt"
    shutil.copytree(package, copy)
    conf = yaml.safe_load((copy / "evals/eval.yaml").read_text(encoding="utf-8"))
    conf["skills"] = [{"source": "local_path", "path": "../common-develop-opt"}]
    conf["cases"]["files"] = []
    root = dest / "probe"
    (root / "evals/cases").mkdir(parents=True)
    for case in case_factory(copy):
        rel = "evals/cases/" + case["id"] + ".yaml"
        conf["cases"]["files"].append(rel)
        (root / rel).write_text(yaml.safe_dump(case, allow_unicode=True, sort_keys=False), encoding="utf-8")
    (root / "evals/eval.yaml").write_text(yaml.safe_dump(conf, allow_unicode=True, sort_keys=False), encoding="utf-8")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
