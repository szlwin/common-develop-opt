"""Validate the local project hooks against the running Codex host."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from threading import Thread
import time

from checks._check_skill.manifest import is_transient_file, manifest_diff
from . import installation

ROOT = installation.ROOT
HOOK = ROOT / "hooks/git_guard.py"
EVENTS = ("PreToolUse", "UserPromptSubmit")
# onFailure and the experimental hooks/list fields are host-version specific.
VERIFIED_VERSIONS = {"0.180.0-alpha.5.1"}


def digest(raw):
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def inventory(tree, *, complete=False):
    entries = {}
    for path in tree.rglob("*"):
        relative = path.relative_to(tree)
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"安装目录存在链接或特殊文件 {relative}")
        # A user's .bak or .tmp file must not disappear during rollback.
        if complete and relative.parent.name == "__pycache__" and re.fullmatch(
                r".+\.(?:cpython|pypy)-[0-9]+(?:\.opt-[0-9]+)?\.pyc", relative.name):
            continue
        if complete or not is_transient_file(relative):
            entries["./" + relative.as_posix()] = digest(path.read_bytes())
    return entries


def verify(tree):
    entries = inventory(tree)
    entries.pop("./FILE_MANIFEST.sha256", None)
    manifest = (tree / "FILE_MANIFEST.sha256").read_text(encoding="utf-8")
    if any(manifest_diff(manifest, entries).values()):
        raise ValueError("安装包和清单不一致，请使用完整的已审查版本")
    return entries


def identity(tree, *, complete=True):
    if tree is None or not tree.exists():
        return None
    if not tree.is_dir():
        raise ValueError("安装目标不是目录")
    return digest(json.dumps(inventory(tree, complete=complete), sort_keys=True).encode())


def local(root: Path, relative: str) -> Path:
    """Reject links and Windows junctions, including dangling leaf entries."""
    path = root
    if Path(relative).anchor or ".." in Path(relative).parts:
        raise ValueError("路径必须位于目标目录内")
    for part in Path(relative).parts:
        path /= part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f"拒绝链接或重解析点 {path}")
    return path


# A copied Skill cannot set the host sandbox. Project installation adds a
# conservative default even before either hook has been trusted.
DEFAULT_POLICY = b'sandbox_mode = "read-only"\napproval_policy = "never"\n'


POLICY_PATH = ".codex/config.toml"
RULES_PATH = ".codex/rules/common-develop-opt-git.rules"
RULES = ROOT / "hooks/git-guard.rules"


def project_file(root, name):
    path = local(root, name)
    if not path.exists():
        return None
    if not stat.S_ISREG(path.stat().st_mode) or path.stat().st_nlink != 1:
        raise ValueError(f"{name} 必须是独立普通文件")
    return path.read_bytes()


def check_policy(raw):
    # Accept a narrow, unambiguous top-level prefix on all supported Python
    # versions. Never parse arbitrary TOML with a substring or rewrite it.
    if raw is None:
        raise ValueError("缺少项目 .codex/config.toml，只读默认设置未生效")
    lines = (line.strip() for line in raw.split(b"\n")
             if line.strip() and not line.lstrip().startswith(b"#"))
    if {next(lines, None), next(lines, None)} != set(DEFAULT_POLICY.splitlines()):
        raise ValueError('请核对 .codex/config.toml，开头两行需为 sandbox_mode = "read-only" '
                         '和 approval_policy = "never"。安装器不会改写现有配置。')


def decode(raw: bytes) -> dict:
    def distinct(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("钩子配置含重复键")
            result[key] = value
        return result

    config = json.loads(raw, object_pairs_hook=distinct)
    if not isinstance(config, dict) or not isinstance(config.setdefault("hooks", {}), dict):
        raise ValueError("hooks.json 结构无效")
    for event in EVENTS:
        groups = config["hooks"].get(event, [])
        if not isinstance(groups, list) or any(
            not isinstance(group, dict) or not isinstance(group.get("hooks"), list)
            or any(not isinstance(item, dict) for item in group["hooks"]) for group in groups
        ):
            raise ValueError(f"{event} 配置无效")
    return config


def snapshot(root: Path) -> Path:
    digest = hashlib.sha256(HOOK.read_bytes()).hexdigest()
    return local(root, f".codex/git-guard/{digest[:16]}/hooks/git_guard.py")


def definitions(root: Path) -> dict:
    script = snapshot(root)
    info = script.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o222
            or script.read_bytes() != HOOK.read_bytes()):
        raise ValueError("保护脚本副本已变化或未设为只读")
    if any(c in str(root) + sys.executable for c in "\r\n"):
        raise ValueError("请使用不含换行符的路径")
    if os.name == "nt" and re.search(r'[&|<>^%!()\x60$;]', str(root) + sys.executable):
        raise ValueError("请使用不含 Shell 特殊字符的 Windows 项目和 Python 路径")
    # Generate from the verified package, never from the project snapshot.
    raw = subprocess.check_output([sys.executable, "-I", "-B", str(HOOK), "--print-config"],
                                  cwd=root, timeout=10, stdin=subprocess.DEVNULL)
    expected = decode(raw)["hooks"]

    def quote(path):
        return subprocess.list2cmdline([str(path)]) if os.name == "nt" else shlex.quote(str(path))

    for groups in expected.values():
        handler = groups[0]["hooks"][0]
        handler["command"] = handler["command"].replace(quote(HOOK), quote(script), 1)
    return expected


def host(root: Path) -> str:
    found = shutil.which("codex")
    if not found:
        raise ValueError("找不到 Codex CLI")
    cli = Path(found).resolve(strict=True)
    if os.name == "nt" and cli.suffix.lower() == ".cmd":
        # npm installs a shell shim. Run only an unambiguous native binary.
        npm = cli.parent / "node_modules/@openai"
        choices = list(npm.glob("codex-win32-*/vendor/*/bin/codex.exe"))
        choices += list(npm.glob("codex/node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"))
        if len(choices) == 1:
            cli = choices[0].resolve(strict=True)
    if root in cli.parents or cli.suffix.lower() in {".cmd", ".bat", ".ps1"}:
        raise ValueError("请使用项目外的 Codex 原生可执行文件")
    result = subprocess.check_output([str(cli), "--version"], cwd=root, timeout=8,
                                     stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.decode().strip() not in {"codex-cli " + v for v in VERIFIED_VERSIONS}:
        raise ValueError("Codex 版本尚未验证，当前支持 " + ", ".join(sorted(VERIFIED_VERSIONS)))
    return str(cli)


def read_only_default(config):
    return (isinstance(config, dict) and config.get("sandbox_mode") == "read-only"
            and config.get("approval_policy") == "never"
            and config.get("default_permissions") is None)


def query(cli: str, root: Path) -> tuple[list, bool]:
    """Read a fresh app-server view. Keep stdin open until the asynchronous reply."""
    replies = Queue()
    deadline = time.monotonic() + 12
    with subprocess.Popen([cli, "app-server", "--stdio"], cwd=root, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        def receive():
            try:
                for line in proc.stdout:
                    reply = json.loads(line)
                    if "id" in reply:
                        replies.put(reply)
            except (OSError, ValueError, TypeError):
                pass
            finally:
                replies.put(None)

        def send(**message):
            proc.stdin.write(json.dumps(message).encode() + b"\n")
            proc.stdin.flush()

        def call(number, method, **params):
            send(id=number, method=method, params=params)
            try:
                reply = replies.get(timeout=max(0, deadline - time.monotonic()))
            except Empty:
                raise ValueError("Codex 钩子查询超时") from None
            if not reply or reply.get("id") != number or "result" not in reply:
                raise ValueError("Codex 未确认钩子状态")
            return reply["result"]

        reader = Thread(target=receive, daemon=True)
        reader.start()
        try:
            call(1, "initialize", clientInfo={"name": "wk", "version": "1"},
                 capabilities={"experimentalApi": True})
            send(method="initialized")
            data = call(2, "hooks/list", cwds=[str(root)])["data"]
            if len(data) != 1 or Path(data[0]["cwd"]).resolve() != root or data[0]["errors"] != []:
                raise ValueError("宿主返回了其他项目或配置错误")
            # Never log or persist unrelated user settings from the host.
            config = call(3, "config/read", cwd=str(root), includeLayers=False)["config"]
            return data[0]["hooks"], read_only_default(config)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
            reader.join(timeout=1)


def inspect(project: Path) -> dict:
    result = {"status": "BROKEN", "projectRoot": str(project), "checks": [],
              "rulesFile": "UNCHECKED"}

    def passed(name):
        result["checks"].append(name)

    try:
        root = project.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("项目目录不存在")
        result["projectRoot"] = str(root)
        package = verify(ROOT)
        installed = local(root, ".agents/skills/common-develop-opt")
        if not installed.is_dir():
            result.update(status="UNPROTECTED", message="缺少项目安装副本，已有钩子不能替代项目安装")
            return result
        if installed != ROOT and verify(installed) != package:
            result.update(reason="VERSION_MISMATCH", message="项目包清单有效，版本与当前检查工具不同")
            return result
        passed("manifest")
        config = local(root, ".codex/hooks.json")
        if config.exists() and not config.is_file():
            raise ValueError("hooks.json 必须是普通文件")
        raw = config.read_bytes() if config.exists() else b'{"hooks":{}}'
        groups = decode(raw)["hooks"]
        if not any("git_guard.py" in str(h.get("command", ""))
                   for e in EVENTS for g in groups.get(e, []) for h in g["hooks"]):
            result.update(status="UNPROTECTED", message="未配置项目保护，请运行项目安装")
            return result
        policy = project_file(root, POLICY_PATH)
        check_policy(policy)
        passed("project.readOnlyDefault")
        rules = project_file(root, RULES_PATH)
        result["rulesFile"] = "MISSING" if rules is None else "MISMATCH"
        if rules != RULES.read_bytes():
            raise ValueError(f"{RULES_PATH} 缺失或内容不符，请核对后重新安装")
        # A matching file does not prove an arbitrary client loaded the policy.
        result["rulesFile"] = "MATCHED"
        passed("project.rulesFile")
        expected = definitions(root)
        passed("snapshot")
        for event in EVENTS:
            matches = [g for g in groups.get(event, []) if any(
                "git_guard.py" in str(item.get("command", "")) for item in g["hooks"])]
            if matches != expected[event]:
                raise ValueError(f"{event} 缺失、重复或配置不一致")
            passed(event)
        state = local(root, ".codex/git-guard-state")
        with tempfile.TemporaryDirectory(dir=state if state.exists() else state.parent) as tmp:
            sample = Path(tmp) / "probe"
            sample.write_bytes(b"1")
            with sample.open("r+b") as stream:
                stream.truncate(0)
        passed("state")
        cli = host(root)
        passed("codex")
        hooks, readonly = query(cli, root)
        if readonly:
            passed("codex.readOnlyDefault")
        for event in EVENTS:
            name = event[0].lower() + event[1:]
            handler = expected[event][0]["hooks"][0]
            rows = [h for h in hooks if h.get("eventName") == name and h.get("source") == "project"
                    and h.get("sourcePath") and Path(h["sourcePath"]) == config
                    and h.get("command") == handler["command"]]
            if not rows or (len(rows) == 1 and rows[0].get("trustStatus") != "trusted"):
                result.update(status="UNTRUSTED", message=f"请在新会话核对项目及 /hooks 中的 {event} 信任")
                return result
            if (len(rows) != 1 or rows[0].get("enabled") is not True
                    or rows[0].get("async") is not False or rows[0].get("matcher") is not None
                    or rows[0].get("handlerType") != "command" or rows[0].get("timeoutSec") != 10):
                raise ValueError(f"宿主中的 {event} 已禁用或配置不符")
            passed(name + ".trusted")
        if not readonly:
            raise ValueError("宿主未确认项目默认只读且禁止提权，请核对项目配置和权限配置")
        if (project_file(root, POLICY_PATH) != policy or project_file(root, RULES_PATH) != rules
                or local(root, ".codex/hooks.json").read_bytes() != raw
                or definitions(root) != expected
                or verify(local(root, ".agents/skills/common-develop-opt")) != package):
            raise ValueError("检查期间安装或配置已变化")
        result.update(status="PROTECTED", cli=cli, message="项目默认只读，两项钩子已受信任并启用")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError,
            subprocess.SubprocessError) as error:
        result["message"] = f"保护检查失败，请核对安装及宿主配置。{error}"
    return result


def launch(project: Path, *, write: bool) -> int:
    root = project.resolve(strict=True)
    report = inspect(root)
    if report["status"] != "PROTECTED":
        raise ValueError(report["status"] + " " + report.get("message", "拒绝启动"))
    return subprocess.call([report["cli"], "--cd", str(root), "--sandbox",
                            "workspace-write" if write else "read-only",
                            "--ask-for-approval", "never"], cwd=root)
