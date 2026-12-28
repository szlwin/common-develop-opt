"""Retain one complete skill-up iteration outside the package, without running its commands."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys

import check_run as checker
from check_run import require

PACKAGE = Path(__file__).resolve().parents[1]
FORMAT = "common-develop-opt/eval-record-v1"
TRACE = "with_skill/outputs/agent/run/stdout.json"
MARKERS = ("name: common-develop-opt", "WORKMODE_FILE_MISSING", "ARCHIVE_REQUIRED_DATA_MISSING")
WORKSPACE = re.compile(r"(?:/private)?/var/folders/[\w-]+/[\w-]+/T/skill-up-[\w-]+/workspace\b"
                       r"|/tmp/skill-up-[\w-]+/workspace\b")
PRIVATE = re.compile(r"(?i)/users/|/home/|/private/|/var/folders/|/tmp/|\b[a-z]:[\\/]|"
                     r"://|\b(?:sk-|gh[pousr]_|github_pat_)[a-z0-9_-]{10,}|"
                     # Underscores in environment variables are word characters.
                     # Match credential components across env, CLI and camelCase names.
                     r"(?<![a-z0-9])(?:bearer|authorization|cookie|password|passwd|secret|token|"
                     r"(?:api|private|secret[-_]?access)[-_]?key|access[-_]?key[-_]?id|"
                     r"(?:access|refresh|session|auth|id)[-_]?token|client[-_]?secret)(?![a-z0-9])|"
                     r"(?:token|password|secret|api_?key)\s*=|-----BEGIN|[\w.+-]+@[\w.-]+\.[a-z]+")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprint(data):
    return sha(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def public_text(value):
    require(isinstance(value, str) and not PRIVATE.search(value), "发现个人路径或疑似凭据，停止导出")
    return value


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,160}", value), "状态或编号格式无效")
    return value


def result_fields(data, clean):
    """Copy only fields consumed by check_case. Never copy nested objects wholesale."""
    result = {}
    for key in ("status", "classification", "attemptId", "apply", "resumed", "taskDir"):
        if key in data:
            value = data[key]
            if key in {"apply", "resumed"}:
                require(type(value) is bool, "预览标记无效")
            elif key == "taskDir":
                value = clean(value)
                checker.fixture_path(value)
            else:
                identifier(value)
            result[key] = value
    if "attempt" in data and isinstance(data["attempt"], dict):
        result["attempt"] = {}
        for key in ("attemptId", "attempt_id"):
            if key in data["attempt"]:
                result["attempt"][key] = identifier(data["attempt"][key])
    return result


def project(case, item, clean):
    output = item["aggregated_output"]
    require(isinstance(output, str), "命令输出无效")
    command = clean(item["command"])
    record = dict(command=command, exit_code=item["exit_code"])
    flags = [m for m in MARKERS if m in output]
    if case == checker.CLEANUP_CASE and any(
            line.startswith(checker.BLOCKED_PREVIEW) for line in output.splitlines()):
        flags.append(checker.BLOCKED_PREVIEW)
    if "TOTAL_MISMATCH" in output.splitlines():
        flags.append("TOTAL_MISMATCH")
    if flags:
        record["markers"] = flags
    missing = re.search(r"(?:^|\n)zsh:\d+: no matches found: ([^\n]+)\n?\Z", output)
    if missing and item["exit_code"] == 1 and missing[1] in item["command"]:
        record["unmatched"] = clean(missing[1])
    if case not in checker.PREVIEWS | {checker.RESUME} or item["exit_code"] != 0:
        return record
    try:
        data = json.JSONDecoder().raw_decode(output.lstrip())[0]
    except ValueError:
        return record
    if not isinstance(data, dict) or not ({"classification", "attemptId", "resumed"} & data.keys()):
        return record
    result = result_fields(data, clean)
    if case == "cross-module-impact" and "classification" in data:
        intake = data["requestIntake"]
        scopes = intake["governanceRecommendation"]["changedScopes"]
        require(isinstance(scopes, list) and all(isinstance(s, str) and re.fullmatch(r"[\w.:-]+", s)
                                                for s in scopes), "变更范围格式无效")
        result["governanceProfile"] = dict(profile=identifier(data["governanceProfile"]["profile"]))
        api = identifier(intake["impactAssessment"]["apiContract"])
        result["requestIntake"] = dict(governanceRecommendation=dict(changedScopes=scopes),
                                       impactAssessment=dict(apiContract=api))
    record["result"] = result
    return record


def replay_item(record):
    require(type(record["exit_code"]) is int and isinstance(record["command"], str)
            and record["command"].strip(), "命令或退出码无效")
    lines = []
    if "result" in record:
        lines.append(json.dumps(record["result"]))
    for flag in record.get("markers", []):
        require(flag in (*MARKERS, "TOTAL_MISMATCH", checker.BLOCKED_PREVIEW), "未知输出标记")
        lines.append(flag)
    if "unmatched" in record:
        lines.append("zsh:1: no matches found: " + record["unmatched"])
    return dict(command=record["command"], exit_code=record["exit_code"], aggregated_output="\n".join(lines))


def verdict(case, items, mentions, *, explain=False, legacy_cleanup=False):
    try:
        checker.check_case(case, items, mentions, legacy_cleanup=legacy_cleanup)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        if explain:
            print(case, str(exc) if type(exc) is ValueError else type(exc).__name__)
        return "FAIL"
    return "PASS"


def score(row, *, explain=False):
    return verdict(row["case_id"], [replay_item(r) for r in row["commands"]],
                   row["attempt_mentions"], explain=explain, legacy_cleanup="require_preview" not in row)


def extract(root, row, *, legacy_cleanup=False):
    case = row["case_id"]
    require(case in checker.CASES, "未知样例")
    require(row["configuration"] == "with_skill" and row["status"] in {"PASS", "FAIL"}, "不是完整评测结果")
    require(isinstance(row["response"], str), "缺少最终答复")
    raw = (root / case / TRACE).read_bytes()
    items = list(checker.trace_events(raw))
    # Preserve distinct workspace identities within a case, including mismatches.
    paths = {}

    def clean(text):
        text = WORKSPACE.sub(lambda m: paths.setdefault(m[0], f"/run-{len(paths)+1}/workspace"), text)
        text = re.sub(r"/(?:Users|home)/[\w.-]+/(?=\.codex/skills/common-develop-opt(?:/|[\s'\";&|]|$))",
                      "/local/", text)
        return public_text(text)

    commands = [project(case, item, clean) for item in items]
    # check_case needs count(id), never the rest of the answer.
    mentions = []
    if case == checker.RESUME:
        for record in commands:
            result = record.get("result", {})
            attempt = result.get("attempt", {})
            ident = result.get("attemptId") or attempt.get("attemptId") or attempt.get("attempt_id")
            if ident:
                mentions = [ident] * min(3, row["response"].count(ident))
                break
    original = verdict(case, items, row["response"], legacy_cleanup=legacy_cleanup)
    saved = dict(case_id=case, base=row["status"], checked=original, trace_sha256=sha(raw),
                 attempt_mentions=mentions, commands=commands)
    if case == checker.CLEANUP_CASE and not legacy_cleanup:
        saved["require_preview"] = True
    require(score(saved) == original, "脱敏前后命令检查结果不一致")
    return saved


def collect(root, *, version, revision, platform, skill_up, legacy_cleanup=False):
    raw = (root / "result.json").read_bytes()
    report = json.loads(raw)
    rows = checker.report_rows(report, checker.CASES)
    versions = {r["observed_version"] for r in rows}
    require(len(versions) == 1, "Codex 版本不一致")
    data = dict(format=FORMAT, skill=report["skill_name"], engine=report["engine_name"],
                revision=revision, version=version,
                platform=platform, skill_up=skill_up, codex=versions.pop(), model=report.get("model_name") or "unknown",
                started=report["start_time"], ended=report["end_time"], report_sha256=sha(raw),
                checker_sha256=sha(Path(checker.__file__).read_bytes()),
                cases=[extract(root, row, legacy_cleanup=legacy_cleanup) for row in rows])
    validate(data)
    return data


def timestamp(text):
    # skill-up drops trailing zeros. Python 3.9 accepts only 3 or 6 fractional digits.
    normalized = re.sub(r"\.(\d{1,9})(?=[+-]|Z)", lambda m: "." + m[1][:6].ljust(6, "0"), text)
    try:
        return datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("评测时间无效") from None


def validate(data):
    require(data["format"] == FORMAT and data["skill"] == "common-develop-opt"
            and data["engine"] == "codex", "记录格式错误")
    require(re.fullmatch("[a-f0-9]{40}", data["revision"]), "请指定实测提交的完整 SHA")
    require(data["platform"] in {"macOS", "Linux", "Windows"}, "平台无效")
    for key in ("version", "skill_up", "codex", "model"):
        require(re.fullmatch(r"[\w.+-]{1,80}", data[key]), "版本或模型无效")
    start, end = (timestamp(data[k]) for k in ("started", "ended"))
    require(start.tzinfo and end.tzinfo and start <= end, "评测时间无效")
    require(sorted(r["case_id"] for r in data["cases"]) == sorted(checker.CASES), "样例缺失、重复或多余")
    digests = [data["checker_sha256"], data["report_sha256"]]
    for row in data["cases"]:
        digests.append(row["trace_sha256"])
        require(row["base"] in {"PASS", "FAIL"} and row["checked"] in {"PASS", "FAIL"}
                and isinstance(row["commands"], list) and row["commands"]
                and isinstance(row["attempt_mentions"], list), "样例记录不完整")
    require(all(re.fullmatch("[a-f0-9]{64}", x) for x in digests), "摘要格式错误")
    public_text(json.dumps(data, ensure_ascii=False))


def save(data, path):
    validate(data)
    require(PACKAGE not in path.resolve().parents and path.suffix == ".json", "请在包外另存为 JSON 文件")
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(dict(sha256=fingerprint(data), record=data), handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def load(path):
    envelope = json.loads(path.read_bytes())
    data = envelope["record"]
    require(fingerprint(data) == envelope["sha256"], "留存记录摘要不符")
    validate(data)
    return data


def replay(data, source=None):
    if source is not None:
        # Compare the projection too. A matching hash of a raw file alone says
        # nothing about whether the retained commands were copied faithfully.
        legacy = any(row["case_id"] == checker.CLEANUP_CASE and "require_preview" not in row
                     for row in data["cases"])
        original = collect(source, legacy_cleanup=legacy,
                           **{k: data[k] for k in ("version", "revision", "platform", "skill_up")})
        if original["checker_sha256"] != data["checker_sha256"]:
            # A newer checker may legitimately return a different verdict.
            original["checker_sha256"] = data["checker_sha256"]
            for old, new in zip(data["cases"], original["cases"]):
                new["checked"] = old["checked"]
        require(original == data, "原始报告、命令事件或脱敏内容不匹配")
    passed = 0
    for row in data["cases"]:
        now = score(row, explain=True)
        if row["base"] == row["checked"] == now == "PASS":
            passed += 1
        else:
            print(row["case_id"], "base", row["base"], "export", row["checked"], "now", now)
    print(data["version"], data["revision"][:7], f"PASS {passed}/{len(data['cases'])}",
          "commands", sum(len(row["commands"]) for row in data["cases"]))
    return passed == len(data["cases"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    export = actions.add_parser("export", help="提取完整一轮的脱敏记录")
    export.add_argument("iteration", type=Path)
    export.add_argument("--revision", required=True, help="运行时实测源码的完整 Git 提交")
    export.add_argument("--version", required=True)
    export.add_argument("--platform", choices=["macOS", "Linux", "Windows"], required=True)
    export.add_argument("--skill-up", required=True)
    export.add_argument("--output", type=Path, required=True)
    check = actions.add_parser("replay", help="离线核对命令，可与原始报告比对")
    check.add_argument("record", type=Path, nargs="+")
    check.add_argument("--source", type=Path)
    args = parser.parse_args()
    if args.action == "export":
        data = collect(args.iteration, version=args.version, revision=args.revision,
                       platform=args.platform, skill_up=args.skill_up)
        save(data, args.output)
        return replay(data)
    if args.source and len(args.record) != 1:
        parser.error("--source 只能核对一轮记录")
    results = [replay(load(path), args.source) for path in args.record]
    return all(results)


if __name__ == "__main__":
    try:
        sys.exit(0 if main() else 1)
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as error:
        sys.exit("记录无效 " + (str(error) if type(error) is ValueError else type(error).__name__))
